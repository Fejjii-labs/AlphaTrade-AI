"""Supervised paper worker. Hosts Watcher and Telegram; real trading stays disabled.

One process supervises the two runtimes. Each has its own thread, health
record, and failure counter. A cycle runs outside the other component's lock.
Settings given to each runtime are a copy, so a Watcher failure cannot change
Telegram authority and a Telegram failure cannot rewrite Watcher state.

PostgreSQL scan leases and the Telegram runtime lease stay inside the existing
runtimes. This module does not scan twice and does not deliver twice. It does
not start the API and it does not start the Slice 59 worker entrypoint.

Disarmed boot does not open PostgreSQL, Redis, or provider clients. Armed boot
keeps the existing dependency and secret validation.
"""

from __future__ import annotations

import contextlib
import os
import selectors
import signal
import socket
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import FrameType
from typing import Protocol

import structlog
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.observability.memory_watchdog import (
    MEMORY_WATCHDOG_EXIT_CODE,
    MemoryWatchdog,
    RuntimeStatusWatchdogStore,
)
from app.observability.process_memory import read_process_memory, release_allocator_memory
from app.observability.worker_memory import CycleMemorySampler, WorkerMemoryDiagnostics
from app.workers.watcher_paper import (
    WatcherPaperCycleReport,
    WatcherPaperRuntime,
    paper_runtime_enabled,
)

logger = structlog.get_logger("workers.paper_worker")

# Total time the supervisor waits for its threads after SIGTERM. Render kills
# the worker maxShutdownDelaySeconds (60 s) after SIGTERM; keep a margin for
# the stop hook (lease release, client close) and the final health log.
SHUTDOWN_BUDGET_SECONDS = 45.0

_AUTHORITY_FIELDS = (
    "enable_real_trading",
    "real_trading_enabled",
    "execution_mode",
    "exchange_mode",
    "blofin_demo_enabled",
    "governed_blofin_demo_enabled",
    "governed_blofin_demo_organization_id",
    "governed_blofin_demo_user_id",
    "governed_blofin_demo_account_id",
    "watcher_orchestration_enabled",
    "watcher_paper_staging_activation",
    "market_watcher_enabled",
    "market_watcher_bridge_enabled",
    "market_watcher_bridge_auto_tick",
    "telegram_alerts_enabled",
    "telegram_interaction_enabled",
    "automatic_telegram_delivery_enabled",
    "telegram_paper_activation_armed",
    "telegram_inbound_mode",
    "telegram_network_permitted",
)

# Transient database errors retry the cycle in place before it is marked failed.
# A retry is the next cycle sooner: every gate is evaluated again.
_DB_RETRY_BACKOFF_SECONDS = (0.5, 2.0)

# Components whose whole cycle was audited as safe to re-run at once after a
# transient DB error (docs/plans/2026-11-03-worker-resilience.md, audit table):
# activity writes keyed native facts and its cursor in one commit and only reads
# BloFin; indexing claims jobs under a lease and upserts vectors by point id.
# Neither submits orders, reserves notional, writes journal or trade rows,
# touches the kill switch or sends messages. Every other component, and any
# name not listed here, fails as before and waits for its next scheduled cycle.
_DB_RETRY_COMPONENTS: frozenset[str] = frozenset({"activity", "indexing"})

AuthorityProbe = Callable[[], tuple[object, ...]]
AuthorityRestore = Callable[[], None]


class AuthorityDriftError(RuntimeError):
    """A component changed a paper-authority flag during its cycle."""

    def __init__(self, component: str) -> None:
        super().__init__(f"authority_drift:{component}")
        self.component = component


@dataclass(frozen=True, slots=True)
class CycleOutcome:
    """One supervised cycle. Exceptions are failures. Outcome errors are not."""

    status: str
    error: str = ""
    record_scan: bool = False
    delivered: int = 0
    kill_switch_active: bool = False


@dataclass(frozen=True, slots=True)
class ComponentHealth:
    """Observed state of one supervised runtime."""

    component: str
    status: str
    last_heartbeat_at: datetime | None
    last_scan_at: datetime | None
    last_delivery_at: datetime | None
    last_error: str
    # Total failed cycles since boot. The name is historical: nothing restarts
    # the component; the next cycle simply runs (Fable audit I4).
    restart_count: int
    cycles_completed: int
    kill_switch_active: bool
    # Failed cycles in a row; reset by the next successful cycle (I7).
    consecutive_failures: int = 0


@dataclass(frozen=True, slots=True)
class PaperWorkerHealth:
    """Watcher and Telegram health. Neither field is the other's state."""

    watcher: ComponentHealth
    telegram: ComponentHealth
    stopping: bool
    authority_intact: bool
    indexing: ComponentHealth | None = None
    activity: ComponentHealth | None = None
    demo_snapshot: ComponentHealth | None = None
    exit_monitor: ComponentHealth | None = None
    # Independently supervised helpers (retention, demo reconciliation).
    auxiliary: tuple[ComponentHealth, ...] = ()


@dataclass(frozen=True, slots=True)
class _AuthorityGuard:
    probe: AuthorityProbe
    restore: AuthorityRestore
    baseline: tuple[object, ...]

    def drifted(self) -> bool:
        return self.probe() != self.baseline

    def revert(self) -> None:
        self.restore()


class _Component:
    """Private health for one runtime. The other runtime never receives this."""

    def __init__(
        self,
        name: str,
        cycle: Callable[[], CycleOutcome],
        guard: _AuthorityGuard | None,
        poll_seconds: float | None = None,
        idle_wait: Callable[[float, threading.Event], bool] | None = None,
    ) -> None:
        self.name = name
        self.cycle = cycle
        self.guard = guard
        self.poll_seconds = poll_seconds
        # Optional inter-cycle wait (returns True when stopped). The watcher uses
        # it to re-publish the market monitor snapshot between scan cycles.
        self.idle_wait = idle_wait
        self.lock = threading.Lock()
        self.status = "idle"
        # Watcher cycles in a row that ran but did not scan (refused or degraded).
        # They are not failures, so they never reached the M-9 page (27 Nov 2026).
        self.not_scanning_in_row = 0
        self.last_heartbeat_at: datetime | None = None
        self.last_scan_at: datetime | None = None
        self.last_delivery_at: datetime | None = None
        self.last_error = ""
        self.restart_count = 0
        self.consecutive_failures = 0
        # Clock time of the first failure in the current streak; None while healthy.
        self.failing_since: datetime | None = None
        self.outage_paged = False
        # A failure page went out for this run of failures: send "back to normal" when it ends.
        self.failure_paged = False
        self.cycles_completed = 0
        self.kill_switch_active = False
        self.thread: threading.Thread | None = None

    def health(self) -> ComponentHealth:
        with self.lock:
            return ComponentHealth(
                component=self.name,
                status=self.status,
                last_heartbeat_at=self.last_heartbeat_at,
                last_scan_at=self.last_scan_at,
                last_delivery_at=self.last_delivery_at,
                last_error=self.last_error,
                restart_count=self.restart_count,
                cycles_completed=self.cycles_completed,
                kill_switch_active=self.kill_switch_active,
                consecutive_failures=self.consecutive_failures,
            )


class PaperWorkerSupervisor:
    """Run Watcher and Telegram until asked to stop. Failures stay local."""

    def __init__(
        self,
        *,
        watcher_cycle: Callable[[], CycleOutcome],
        telegram_cycle: Callable[[], CycleOutcome],
        poll_seconds: float = 15.0,
        join_timeout_seconds: float = 30.0,
        shutdown_budget_seconds: float = SHUTDOWN_BUDGET_SECONDS,
        clock: Callable[[], datetime] | None = None,
        watcher_authority: tuple[AuthorityProbe, AuthorityRestore] | None = None,
        telegram_authority: tuple[AuthorityProbe, AuthorityRestore] | None = None,
        on_stop: Callable[[], None] | None = None,
        memory_diagnostics_enabled: bool = False,
        health_log_interval_seconds: float = 60.0,
        monotonic: Callable[[], float] | None = None,
        watcher_idle_wait: Callable[[float, threading.Event], bool] | None = None,
        on_failing: Callable[[str, int, str], object] | None = None,
        telegram_page_after_seconds: float = 600.0,
        on_recovered: Callable[[str, timedelta], object] | None = None,
        database_page_after_seconds: float = 300.0,
    ) -> None:
        # Telegram intake polls a remote API, so blips are normal: it pages after
        # failing this long, not after 5 cycles. Components that protect trades
        # keep the cycle-count page.
        self._telegram_page_after = timedelta(seconds=telegram_page_after_seconds)
        # Called (component, consecutive failures, safe error) at each escalation
        # streak, so a worker that is alive but failing pages someone (audit M-9).
        self._on_failing = on_failing
        self._on_recovered = on_recovered
        self._database_page_after = timedelta(seconds=database_page_after_seconds)
        self._poll_seconds = poll_seconds
        self._health_log_interval_seconds = health_log_interval_seconds
        self._monotonic = monotonic if monotonic is not None else time.monotonic
        self._next_health_log_at: float | None = None
        self._worker_id = _new_worker_id()
        self._render_instance_id = os.environ.get("RENDER_INSTANCE_ID", "")[:120]
        self._join_timeout_seconds = join_timeout_seconds
        self._shutdown_budget_seconds = shutdown_budget_seconds
        # Called once when SIGTERM/SIGINT arrives, before joining (run marker).
        self.on_shutdown_signal: Callable[[], None] | None = None
        self._clock = clock if clock is not None else _utc_now
        self._on_stop = on_stop
        self._stop = threading.Event()
        self._signaled = False
        self._start_lock = threading.Lock()
        self._closed = False
        self._authority_intact = True
        self._watcher = _Component(
            "watcher", watcher_cycle, _guard(watcher_authority), idle_wait=watcher_idle_wait
        )
        self._telegram = _Component("telegram", telegram_cycle, _guard(telegram_authority))
        self._indexing: _Component | None = None
        self._indexing_stop: Callable[[], None] | None = None
        self._activity: _Component | None = None
        self._activity_stop: Callable[[], None] | None = None
        self._demo_snapshot: _Component | None = None
        self._demo_snapshot_stop: Callable[[], None] | None = None
        self._exit_monitor: _Component | None = None
        self._exit_monitor_stop: Callable[[], None] | None = None
        self._auxiliary: list[_Component] = []
        self._auxiliary_stops: list[Callable[[], None]] = []
        self._memory_diagnostics: WorkerMemoryDiagnostics | None = None
        self._memory_watchdog: MemoryWatchdog | None = None
        if memory_diagnostics_enabled:
            try:
                self._memory_diagnostics = WorkerMemoryDiagnostics()
            except Exception as exc:
                # Diagnostics are opt-in observability. Boot continues without them.
                logger.error("paper_worker_memory_diagnostics_disabled", error=_safe_error(exc))

    def attach_indexing(
        self,
        cycle: Callable[[], CycleOutcome],
        *,
        close: Callable[[], None],
        request_stop: Callable[[], None] | None = None,
    ) -> None:
        """Attach an independently supervised knowledge loop before process start."""
        self._indexing = _Component("indexing", cycle, None)
        self._indexing_stop = request_stop
        previous = self._on_stop

        def stop() -> None:
            try:
                if previous:
                    previous()
            finally:
                close()

        self._on_stop = stop

    def attach_stop_hook(self, hook: Callable[[], None]) -> None:
        """Run ``hook`` after the existing stop hook, on clean stop or SIGTERM."""
        previous = self._on_stop

        def stop() -> None:
            try:
                if previous:
                    previous()
            finally:
                hook()

        self._on_stop = stop

    def attach_activity(
        self,
        cycle: Callable[[], CycleOutcome],
        *,
        poll_seconds: float,
        request_stop: Callable[[], None],
    ) -> None:
        """One bounded read-only component in this worker; no separate service."""
        self._activity = _Component("activity", cycle, None, poll_seconds=poll_seconds)
        self._activity_stop = request_stop

    def attach_demo_snapshot(
        self,
        cycle: Callable[[], CycleOutcome],
        *,
        poll_seconds: float,
        request_stop: Callable[[], None],
    ) -> None:
        """Read-only demo snapshot loop. It does not place orders."""
        self._demo_snapshot = _Component("demo_snapshot", cycle, None, poll_seconds=poll_seconds)
        self._demo_snapshot_stop = request_stop

    def attach_exit_monitor(
        self,
        cycle: Callable[[], CycleOutcome],
        *,
        poll_seconds: float,
        request_stop: Callable[[], None],
    ) -> None:
        """Automatic internal-paper SL/TP exits. Absent unless the flag is on."""

        self._exit_monitor = _Component("exit_monitor", cycle, None, poll_seconds=poll_seconds)
        self._exit_monitor_stop = request_stop

    def attach_auxiliary(
        self,
        name: str,
        cycle: Callable[[], CycleOutcome],
        *,
        poll_seconds: float,
        request_stop: Callable[[], None],
    ) -> None:
        """One more independently supervised loop (own thread, own health)."""

        self._auxiliary.append(_Component(name, cycle, None, poll_seconds=poll_seconds))
        self._auxiliary_stops.append(request_stop)

    def attach_request_stop(self, request_stop: Callable[[], None]) -> None:
        """Run ``request_stop`` as soon as a stop is requested, not after the join.

        The watcher runtime's own stop flag is what ends its scan loop between
        scopes and refuses new entries; it used to be set only after the join.
        """

        self._auxiliary_stops.append(request_stop)

    def _components(self) -> tuple[_Component, ...]:
        return (
            (self._watcher, self._telegram)
            + ((self._indexing,) if self._indexing else ())
            + ((self._activity,) if self._activity else ())
            + ((self._demo_snapshot,) if self._demo_snapshot else ())
            + ((self._exit_monitor,) if self._exit_monitor else ())
            + tuple(self._auxiliary)
        )

    def attach_memory_watchdog(self, watchdog: MemoryWatchdog) -> None:
        """Checked on the serving thread; a trip stops like SIGTERM, then exits nonzero."""

        self._memory_watchdog = watchdog

    @property
    def memory_watchdog(self) -> MemoryWatchdog | None:
        return self._memory_watchdog

    @property
    def memory_watchdog_tripped(self) -> bool:
        watchdog = self._memory_watchdog
        return watchdog is not None and watchdog.tripped

    def snapshot(self) -> PaperWorkerHealth:
        """Copy both health records. Callers cannot mutate the supervisor."""

        return PaperWorkerHealth(
            watcher=self._watcher.health(),
            telegram=self._telegram.health(),
            stopping=self._stop.is_set(),
            authority_intact=self._authority_intact,
            indexing=self._indexing.health() if self._indexing else None,
            activity=self._activity.health() if self._activity else None,
            demo_snapshot=self._demo_snapshot.health() if self._demo_snapshot else None,
            exit_monitor=self._exit_monitor.health() if self._exit_monitor else None,
            auxiliary=tuple(component.health() for component in self._auxiliary),
        )

    def run_round(self) -> PaperWorkerHealth:
        """Run each component once, on this thread, Watcher then Telegram."""

        for component in self._components():
            self._step(component)
        self._log_health(phase="round")
        return self.snapshot()

    def start(self) -> None:
        """Start one thread per component. A second call does not add threads."""

        with self._start_lock:
            for component in self._components():
                self._ensure_thread(component)

    def request_stop(self) -> None:
        """Ask both loops to finish the current cycle and not start another."""

        self._stop.set()
        if self._indexing_stop:
            self._indexing_stop()
        if self._activity_stop:
            self._activity_stop()
        if self._demo_snapshot_stop:
            self._demo_snapshot_stop()
        if self._exit_monitor_stop:
            self._exit_monitor_stop()
        for stop in self._auxiliary_stops:
            stop()

    def join(self) -> None:
        """Join every thread within one shared budget (M8).

        Render sends SIGKILL ``maxShutdownDelaySeconds`` (60 s) after SIGTERM,
        so no component may wait unbounded. A thread still running at the end
        of the budget is logged; ``close`` then leaves its resources alone.
        """

        deadline = self._monotonic() + self._shutdown_budget_seconds
        for component in self._components():
            thread = component.thread
            if thread is None:
                continue
            remaining = max(deadline - self._monotonic(), 0.0)
            thread.join(min(self._join_timeout_seconds, remaining))
        alive = self.alive_components()
        if alive:
            logger.error(
                "paper_worker_join_timeout",
                components=alive,
                budget_seconds=self._shutdown_budget_seconds,
            )

    def alive_components(self) -> list[str]:
        return [
            component.name
            for component in self._components()
            if component.thread is not None and component.thread.is_alive()
        ]

    def close(self) -> None:
        """Release runtime resources once. Safe to call more than once."""

        if self._closed:
            return
        if (
            self._activity is not None
            or self._demo_snapshot is not None
            or self._exit_monitor is not None
            or self._auxiliary
        ):
            self.request_stop()
            self.join()
        self._closed = True
        hook = self._on_stop
        if hook is None:
            return
        alive = self.alive_components()
        if alive:
            # Releasing leases or closing HTTP clients under a cycle that is
            # still running corrupts it. Leave them; leases expire by TTL and
            # the process exits (M8).
            logger.error("paper_worker_stop_hook_skipped", components=alive)
            return
        try:
            hook()
        except Exception:
            logger.warning("paper_worker_stop_hook_failed")

    def serve_until_signal(self, *, ready: Callable[[], None] | None = None) -> None:
        """Block on the main thread until SIGINT or SIGTERM, then join.

        ``ready`` runs after the signal handlers are installed, so a caller
        can observe that SIGTERM will stop the process instead of killing it.
        """

        def _handle(_signum: int, _frame: FrameType | None) -> None:
            # A flag only. Event.set from a handler can deadlock with wait.
            self._signaled = True

        read_fd, write_fd = os.pipe()
        os.set_blocking(read_fd, False)
        os.set_blocking(write_fd, False)
        previous_wakeup = signal.set_wakeup_fd(write_fd)
        signal.signal(signal.SIGINT, _handle)
        signal.signal(signal.SIGTERM, _handle)
        selector = selectors.DefaultSelector()
        selector.register(read_fd, selectors.EVENT_READ)
        try:
            self.start()
            if ready is not None:
                ready()
            logger.warning(
                "paper_worker_serving",
                paper_only=True,
                real_trading_enabled=False,
                worker_id=self._worker_id,
                render_instance_id=self._render_instance_id,
            )
            self._log_health(phase="startup")
            self._next_health_log_at = self._monotonic() + self._health_log_interval_seconds
            while not self._signaled:
                if self._memory_watchdog_tripped_now():
                    break
                selector.select(timeout=self._select_timeout())
                _drain_wakeup(read_fd)
                if not self._signaled:
                    self.log_health_if_due()
        finally:
            selector.close()
            signal.set_wakeup_fd(previous_wakeup)
            os.close(read_fd)
            os.close(write_fd)
        if self._signaled and self.on_shutdown_signal is not None:
            try:
                self.on_shutdown_signal()
            except Exception:
                logger.warning("paper_worker_shutdown_signal_hook_failed", exc_info=True)
        self.request_stop()
        self.join()
        for component in self._components():
            self._mark_stopped(component)
        self.close()
        self._log_health(phase="shutdown")

    @property
    def worker_id(self) -> str:
        return self._worker_id

    def _memory_watchdog_tripped_now(self) -> bool:
        watchdog = self._memory_watchdog
        if watchdog is None:
            return False
        try:
            return watchdog.check()
        except Exception:
            # The watchdog is a safety net; it must never stop the worker by failing.
            with contextlib.suppress(Exception):
                logger.warning("paper_worker_memory_watchdog_failed")
            return False

    def _select_timeout(self) -> float:
        timeout = self._poll_seconds if self._poll_seconds > 0 else 0.05
        if self._memory_watchdog is not None:
            timeout = min(timeout, max(self._memory_watchdog.seconds_until_check(), 0.01))
        if self._next_health_log_at is not None:
            remaining = self._next_health_log_at - self._monotonic()
            timeout = min(timeout, max(remaining, 0.01))
        return timeout

    def log_health_if_due(self) -> bool:
        """Emit a periodic ``paper_worker_health`` line while serving.

        Without this, the only line a deploy leaves behind is the old
        instance's shutdown snapshot (status ``stopped``).
        """

        if self._next_health_log_at is None or self._stop.is_set():
            return False
        now = self._monotonic()
        if now < self._next_health_log_at:
            return False
        self._next_health_log_at = now + self._health_log_interval_seconds
        try:
            self._log_health(phase="running")
        except Exception:
            # A logging failure must never stop the worker loop.
            with contextlib.suppress(Exception):
                logger.warning("paper_worker_health_log_failed", phase="running")
            return False
        return True

    def _ensure_thread(self, component: _Component) -> None:
        if component.thread is not None and component.thread.is_alive():
            return
        component.thread = threading.Thread(
            target=self._loop,
            args=(component,),
            name=f"paper-worker-{component.name}",
            daemon=False,
        )
        component.thread.start()

    def _loop(self, component: _Component) -> None:
        while not self._stop.is_set():
            try:
                self._step(component)
            except Exception as exc:
                # ``_step`` catches cycle errors; this is a bug in the bookkeeping around
                # them. It used to end the thread silently while the process kept serving.
                with contextlib.suppress(Exception):
                    logger.error(
                        "paper_worker_loop_error",
                        component=component.name,
                        error_type=type(exc).__name__,
                        paper_only=True,
                    )
            interval = (
                component.poll_seconds if component.poll_seconds is not None else self._poll_seconds
            )
            interval = failure_backoff_interval(interval, component.consecutive_failures)
            if self._idle(component, interval if interval > 0 else 0.05):
                break
        self._mark_stopped(component)

    def _idle(self, component: _Component, interval: float) -> bool:
        """Inter-cycle sleep. A failing idle hook falls back to a plain wait."""

        if component.idle_wait is not None:
            try:
                return bool(component.idle_wait(interval, self._stop)) or self._stop.is_set()
            except Exception:
                with contextlib.suppress(Exception):
                    logger.warning("paper_worker_idle_wait_failed", component=component.name)
        return self._stop.wait(interval)

    def _step(self, component: _Component) -> None:
        # Sampler startup reads process memory before the cycle. A failure there
        # is diagnostics, same as finish/sample/cleanup, and must not kill the loop.
        sampler: CycleMemorySampler | None = None
        if self._memory_diagnostics is not None:
            try:
                sampler = CycleMemorySampler()
            except Exception as exc:
                self._warn_memory_diagnostics(component, exc)
        try:
            if self._stop.is_set():
                self._mark_stopped(component)
                return
            try:
                outcome = self._cycle_with_db_retry(component)
            except Exception as exc:
                self._revert(component)
                self._fail(component, exc)
                return
            if component.guard is not None and component.guard.drifted():
                self._revert(component)
                self._fail(component, AuthorityDriftError(component.name))
                return
            self._succeed(component, outcome)
        finally:
            self._finish_memory_cycle(component, sampler)

    def _cycle_with_db_retry(self, component: _Component) -> CycleOutcome:
        """Run one cycle; retry a transient database error only for allowlisted components.

        Only names in ``_DB_RETRY_COMPONENTS`` retry (default: no retry). The
        watcher, Telegram, exit monitor and demo snapshot can submit orders,
        claim notional, write journal or trade rows, raise the kill switch or
        send messages before the error, so they fail as before and the next
        scheduled cycle runs normally. Allowlisted runtimes open their sessions
        per cycle and close them on exit, so a failed attempt has already
        rolled back and returned its connection. Authority is reverted before
        each retry, and a stop request during the backoff ends the retries.
        """

        if component.name not in _DB_RETRY_COMPONENTS:
            return component.cycle()
        for attempt, backoff in enumerate((*_DB_RETRY_BACKOFF_SECONDS, None)):
            try:
                return component.cycle()
            except Exception as exc:
                if backoff is None or not is_transient_db_error(exc):
                    raise
                self._revert(component)
                logger.warning(
                    "paper_worker_cycle_db_retry",
                    component=component.name,
                    attempt=attempt + 1,
                    error=_safe_error(exc),
                )
                if self._stop.wait(backoff):
                    raise
        raise AssertionError("unreachable")

    def _finish_memory_cycle(
        self, component: _Component, sampler: CycleMemorySampler | None
    ) -> None:
        """Cleanup and diagnostics fail safe: they must never kill a component thread."""
        try:
            if sampler is not None:
                sampler.stop()
            after = release_allocator_memory()
            if sampler is not None and self._memory_diagnostics is not None:
                self._memory_diagnostics.finish(component.name, sampler, after)
        except Exception as exc:
            self._warn_memory_diagnostics(component, exc)

    def _warn_memory_diagnostics(self, component: _Component, exc: BaseException) -> None:
        logger.warning(
            "paper_worker_memory_diagnostics_failed",
            component=component.name,
            error=_safe_error(exc),
        )

    def _revert(self, component: _Component) -> None:
        guard = component.guard
        if guard is None:
            return
        try:
            guard.revert()
        except Exception:
            logger.warning("paper_worker_authority_restore_failed", component=component.name)

    def _fail(self, component: _Component, exc: BaseException) -> None:
        message = _safe_error(exc)
        if "authority_drift" in message:
            self._authority_intact = False
        now = self._clock()
        with component.lock:
            component.status = "failed"
            component.last_heartbeat_at = now
            component.last_error = message
            component.restart_count += 1
            component.consecutive_failures += 1
            streak = component.consecutive_failures
            if component.failing_since is None:
                component.failing_since = now
            failing_for = now - component.failing_since
            # The database being unreachable (a provider restart or maintenance) is paged
            # by how long it lasts, not by cycles: a 2-3 minute blip pages nobody.
            database_down = is_database_unavailable(exc)
            duration_paged = component.name == "telegram" or database_down
            page_after = (
                self._telegram_page_after
                if component.name == "telegram"
                else (self._database_page_after)
            )
            page_now = duration_paged and not component.outage_paged and failing_for >= page_after
            if page_now:
                component.outage_paged = True
        logger.error(
            "paper_worker_component_failed",
            component=component.name,
            error=message,
            restart_count=component.restart_count,
            consecutive_failures=streak,
            paper_only=True,
        )
        if page_now or (
            not duration_paged
            and (
                streak in _FAILURE_ESCALATION_STREAKS
                or (
                    streak > _FAILURE_ESCALATION_STREAKS[-1]
                    and streak % _FAILURE_ESCALATION_STREAKS[-1] == 0
                )
            )
        ):
            # Circuit-breaker signal (I7): a component failing every cycle is
            # not a blip. The loop also slows down (failure_backoff_interval).
            logger.critical(
                "paper_worker_component_failing_repeatedly",
                component=component.name,
                consecutive_failures=streak,
                error=message,
                next_interval_multiplier=failure_backoff_multiplier(streak),
                paper_only=True,
            )
            if self._on_failing is not None:
                try:
                    if self._on_failing(component.name, streak, message) is not False:
                        with component.lock:
                            component.failure_paged = True
                except Exception:
                    logger.warning("paper_worker_failing_alert_failed", component=component.name)

    def _succeed(self, component: _Component, outcome: CycleOutcome) -> None:
        now = self._clock()
        not_scanning = 0
        if component.name == "watcher":
            with component.lock:
                if outcome.status in {"refused", "degraded"} and not outcome.record_scan:
                    component.not_scanning_in_row += 1
                else:
                    component.not_scanning_in_row = 0
                not_scanning = component.not_scanning_in_row
        if not_scanning in _NOT_SCANNING_ALERT_STREAKS or (
            not_scanning > _NOT_SCANNING_ALERT_STREAKS[-1]
            and not_scanning % _NOT_SCANNING_ALERT_STREAKS[-1] == 0
        ):
            reason = outcome.error[:80] or outcome.status
            logger.critical(
                "paper_worker_watcher_not_scanning",
                cycles=not_scanning,
                reason=reason,
                paper_only=True,
            )
            if self._on_failing is not None:
                try:
                    self._on_failing(component.name, not_scanning, f"scans refused ({reason})")
                except Exception:
                    logger.warning("paper_worker_failing_alert_failed", component=component.name)
        with component.lock:
            recovered_after = (
                now - component.failing_since
                if component.failure_paged and component.failing_since is not None
                else None
            )
            component.status = outcome.status
            component.last_heartbeat_at = now
            component.last_error = outcome.error[:120]
            component.consecutive_failures = 0
            component.failing_since = None
            component.outage_paged = False
            component.failure_paged = False
            component.kill_switch_active = outcome.kill_switch_active
            component.cycles_completed += 1
            if outcome.record_scan:
                component.last_scan_at = now
            if outcome.delivered > 0:
                component.last_delivery_at = now
        if recovered_after is not None and self._on_recovered is not None:
            logger.info(
                "paper_worker_component_recovered",
                component=component.name,
                failed_seconds=int(recovered_after.total_seconds()),
            )
            try:
                self._on_recovered(component.name, recovered_after)
            except Exception:
                logger.warning("paper_worker_recovered_alert_failed", component=component.name)

    def _mark_stopped(self, component: _Component) -> None:
        with component.lock:
            if component.status != "stopped":
                component.status = "stopped"
                component.last_heartbeat_at = self._clock()

    def _log_health(self, *, phase: str) -> None:
        health = self.snapshot()
        memory = read_process_memory()
        logger.info(
            "paper_worker_health",
            phase=phase,
            worker_id=self._worker_id,
            render_instance_id=self._render_instance_id,
            rss_bytes=memory.rss_bytes,
            rss_peak_bytes=memory.peak_rss_bytes,
            watcher_status=health.watcher.status,
            watcher_error=health.watcher.last_error,
            watcher_heartbeat=_iso(health.watcher.last_heartbeat_at),
            watcher_last_scan=_iso(health.watcher.last_scan_at),
            watcher_consecutive_failures=health.watcher.consecutive_failures,
            telegram_status=health.telegram.status,
            telegram_error=health.telegram.last_error,
            telegram_heartbeat=_iso(health.telegram.last_heartbeat_at),
            telegram_last_delivery=_iso(health.telegram.last_delivery_at),
            indexing_status=health.indexing.status if health.indexing else "disabled",
            indexing_error=health.indexing.last_error if health.indexing else "",
            activity_status=health.activity.status if health.activity else "disabled",
            activity_error=health.activity.last_error if health.activity else "",
            demo_snapshot_status=(
                health.demo_snapshot.status if health.demo_snapshot else "disabled"
            ),
            demo_snapshot_error=health.demo_snapshot.last_error if health.demo_snapshot else "",
            exit_monitor_status=(health.exit_monitor.status if health.exit_monitor else "disabled"),
            exit_monitor_error=health.exit_monitor.last_error if health.exit_monitor else "",
            auxiliary={
                component.component: component.last_error or component.status
                for component in health.auxiliary
            },
            stopping=health.stopping,
            authority_intact=health.authority_intact,
            paper_only=True,
            real_trading_enabled=False,
        )


def isolate_runtime_settings(settings: Settings) -> tuple[Settings, Settings]:
    """Return independent Watcher and Telegram copies of ``settings``."""

    return settings.model_copy(deep=True), settings.model_copy(deep=True)


def authority_binding(settings: Settings) -> tuple[AuthorityProbe, AuthorityRestore]:
    """Probe and restore the paper-authority fields of one settings object."""

    baseline = {name: getattr(settings, name) for name in _AUTHORITY_FIELDS}

    def probe() -> tuple[object, ...]:
        return tuple(getattr(settings, name) for name in _AUTHORITY_FIELDS)

    def restore() -> None:
        for name, value in baseline.items():
            if getattr(settings, name) != value:
                setattr(settings, name, value)

    return probe, restore


def outcome_from_watcher_report(report: WatcherPaperCycleReport) -> CycleOutcome:
    """Map a Watcher cycle onto supervisor health. Does not deliver Telegram."""

    error = ""
    record_scan = False
    for scan in report.scans:
        record_scan = True
        if scan.status == "failed" and scan.reason_code:
            error = scan.reason_code
    if report.kill_switch_active:
        status = "monitoring"
    elif report.enabled and error:
        status = "degraded"
    elif report.enabled:
        status = "running"
    elif report.reason_code == "watcher_disabled":
        status = "disarmed"
    else:
        status = "refused"
        error = error or report.reason_code
    return CycleOutcome(
        status=status,
        error=error,
        record_scan=record_scan,
        kill_switch_active=report.kill_switch_active,
    )


def outcome_from_telegram_cycle(cycle: object) -> CycleOutcome:
    """Map a Telegram cycle. A missed lease is reported, not restarted here."""

    posture = str(getattr(cycle, "posture", "disarmed"))
    delivered = int(getattr(cycle, "delivered", 0))
    killed = bool(getattr(cycle, "kill_switch_active", False))
    held = bool(getattr(cycle, "lease_held", False))
    error = str(getattr(cycle, "last_error_code", ""))
    if killed:
        status = "monitoring"
    elif not held:
        status = "refused"
    elif posture == "disarmed":
        status = "disarmed"
    elif error:
        status = "degraded"
    else:
        status = "running"
    return CycleOutcome(
        status=status,
        error=error,
        delivered=delivered,
        kill_switch_active=killed,
    )


def build_paper_worker_supervisor(settings: Settings) -> PaperWorkerSupervisor:
    """Wire both runtimes, or idle both when the process is disarmed."""

    from app.core.disarmed_worker_boot import settings_are_disarmed_paper_worker

    watcher_settings, telegram_settings = isolate_runtime_settings(settings)
    if settings_are_disarmed_paper_worker(settings):
        supervisor = PaperWorkerSupervisor(
            watcher_cycle=_with_worker_heartbeat(settings, _static_cycle("disarmed")),
            telegram_cycle=_static_cycle("disarmed"),
            poll_seconds=float(settings.watcher_paper_poll_interval_seconds),
            watcher_authority=authority_binding(watcher_settings),
            telegram_authority=authority_binding(telegram_settings),
            memory_diagnostics_enabled=settings.paper_worker_memory_diagnostics_enabled,
            health_log_interval_seconds=float(settings.paper_worker_health_log_seconds),
        )
    else:
        # Before any runtime is built, so the first Binance read already sees a
        # shared ban deadline and the startup lease (2026-11-04 deploy overlap).
        from app.workers.binance_gate_coordination import start_binance_gate_coordination

        coordinator = start_binance_gate_coordination(settings)
        try:
            supervisor = _build_armed_supervisor(watcher_settings, telegram_settings)
        except BaseException:
            if coordinator is not None:
                coordinator.stop()
            raise
        if coordinator is not None:
            supervisor.attach_stop_hook(coordinator.stop)
    if settings.knowledge_indexing_enabled:
        from app.workers.knowledge_indexing import KnowledgeIndexingCycle

        cycle = KnowledgeIndexingCycle(settings.model_copy(deep=True))
        supervisor.attach_indexing(cycle, close=cycle.close, request_stop=cycle.request_stop)
    from app.services.blofin_activity_config import get_activity_settings

    activity_config = get_activity_settings()
    if activity_config.enabled:
        from app.workers.blofin_activity import BloFinActivityCycle

        activity = BloFinActivityCycle(settings.model_copy(deep=True), activity_config)
        supervisor.attach_activity(
            activity, poll_seconds=activity_config.poll_seconds, request_stop=activity.request_stop
        )
    if settings.blofin_demo_snapshot_sync_enabled and not settings_are_disarmed_paper_worker(
        settings
    ):
        from app.services.outside_monitoring import (
            BLOFIN_DEMO_OK_COMPONENT,
            WORKER_BLOFIN_INCIDENT,
            BloFinDemoReachability,
            LoopFailureStreak,
            SuccessStamp,
        )
        from app.workers.blofin_demo_snapshot import BloFinDemoSnapshotCycle

        snapshot = BloFinDemoSnapshotCycle(settings.model_copy(deep=True))
        supervisor.attach_demo_snapshot(
            BloFinDemoReachability(
                snapshot,
                streak=LoopFailureStreak(
                    settings,
                    key=WORKER_BLOFIN_INCIDENT,
                    threshold=settings.paper_worker_blofin_failure_alert_loops,
                ),
                stamp=SuccessStamp(BLOFIN_DEMO_OK_COMPONENT),
            ),
            poll_seconds=float(settings.blofin_demo_snapshot_sync_seconds),
            request_stop=snapshot.request_stop,
        )
    if settings.blofin_live_journal_enabled and not settings_are_disarmed_paper_worker(settings):
        # Read-only mirror of hand trades on the live account. GET only; its
        # own gates and key check run inside the cycle and default closed.
        from app.workers.blofin_live_journal import BloFinLiveJournalCycle

        live_journal = BloFinLiveJournalCycle(settings.model_copy(deep=True))
        supervisor.attach_auxiliary(
            "blofin_live_journal",
            live_journal,
            poll_seconds=float(settings.blofin_live_journal_interval_seconds),
            request_stop=live_journal.request_stop,
        )
    # Attached only after the disarmed check. A disarmed worker does not open
    # PostgreSQL or public candles when PAPER_EXIT_MONITOR_ENABLED is true.
    if settings.paper_exit_monitor_enabled and not settings_are_disarmed_paper_worker(settings):
        from app.services.arming_gates import paper_arming_refusal

        refusal = paper_arming_refusal(settings)
        if refusal is not None:
            logger.warning("paper_exit_monitor_arming_refused", reason=refusal)
        else:
            from app.persistence.paper_exit_degradation import PostgresDegradationStreakStore
            from app.workers.paper_exit_monitor import PaperExitMonitorCycle

            exit_monitor = PaperExitMonitorCycle(
                settings.model_copy(deep=True),
                streak_store=PostgresDegradationStreakStore(),
            )
            supervisor.attach_exit_monitor(
                exit_monitor,
                poll_seconds=float(settings.watcher_paper_poll_interval_seconds),
                request_stop=exit_monitor.request_stop,
            )
    if settings.retention_enabled and not settings_are_disarmed_paper_worker(settings):
        from app.workers.db_retention import DbRetentionCycle

        retention = DbRetentionCycle(settings.model_copy(deep=True))
        supervisor.attach_auxiliary(
            "db_retention",
            retention,
            poll_seconds=60.0,
            request_stop=retention.request_stop,
        )
    if settings.guest_demo_enabled and not settings_are_disarmed_paper_worker(settings):
        from app.workers.guest_demo_cleanup import GuestDemoCleanupCycle

        guest_cleanup = GuestDemoCleanupCycle(settings.model_copy(deep=True))
        supervisor.attach_auxiliary(
            "guest_demo_cleanup",
            guest_cleanup,
            poll_seconds=600.0,
            request_stop=guest_cleanup.request_stop,
        )
    if settings.database_disk_limit_mb and not settings_are_disarmed_paper_worker(settings):
        from app.workers.db_storage_check import DbStorageCheck

        storage = DbStorageCheck(settings.model_copy(deep=True))
        supervisor.attach_auxiliary(
            "db_storage_check",
            storage,
            poll_seconds=600.0,
            request_stop=storage.request_stop,
        )
    if settings.paper_worker_memory_watchdog_enabled:
        supervisor.attach_memory_watchdog(
            MemoryWatchdog(
                limit_bytes=settings.paper_worker_memory_watchdog_limit_mb * 1024 * 1024,
                check_seconds=settings.paper_worker_memory_watchdog_check_seconds,
                startup_grace_seconds=settings.paper_worker_memory_watchdog_startup_grace_seconds,
                backoff_max_seconds=settings.paper_worker_memory_watchdog_backoff_max_seconds,
                early_trip_window_seconds=(
                    settings.paper_worker_memory_watchdog_early_trip_window_seconds
                ),
                state_path=settings.paper_worker_memory_watchdog_state_path or None,
                ceiling_bytes=settings.paper_worker_memory_watchdog_ceiling_mb * 1024 * 1024,
                ceiling_check_seconds=settings.paper_worker_memory_watchdog_ceiling_check_seconds,
                # A disarmed worker never opens PostgreSQL: file state only.
                state_store=(
                    None
                    if settings_are_disarmed_paper_worker(settings)
                    else RuntimeStatusWatchdogStore()
                ),
            )
        )
    if not settings_are_disarmed_paper_worker(settings):
        _clear_unused_success_stamps(settings, supervisor)
        from app.services.arming_visibility import publish_boot_arming_posture

        publish_boot_arming_posture(
            settings,
            exit_monitor_attached=supervisor.snapshot().exit_monitor is not None,
        )
    return supervisor


def _clear_unused_success_stamps(settings: Settings, supervisor: PaperWorkerSupervisor) -> None:
    """Drop last-success stamps of parts this worker does not run (``/health/deep``)."""

    from app.core.config import TelegramInboundMode
    from app.db.session import get_session_factory
    from app.services.outside_monitoring import (
        BLOFIN_DEMO_OK_COMPONENT,
        TELEGRAM_POLL_OK_COMPONENT,
        clear_unused_success_stamps,
    )

    running = set()
    if supervisor.snapshot().demo_snapshot is not None:
        running.add(BLOFIN_DEMO_OK_COMPONENT)
    if settings.telegram_inbound_mode is TelegramInboundMode.POLLING:
        running.add(TELEGRAM_POLL_OK_COMPONENT)
    try:
        clear_unused_success_stamps(get_session_factory(), running=running)
    except Exception as exc:
        logger.warning("paper_worker_success_stamps_not_cleared", error_type=type(exc).__name__)


def run_paper_worker_process(*, once: bool = False) -> str:
    """Start the supervised paper worker, or idle once when disarmed.

    Disarmed startup constructs Settings and returns ``disarmed`` without
    opening Redis or provider clients. It opens PostgreSQL only to delete
    leftover ``paper_arming`` and ``paper_exit_monitor`` rows, to publish
    the staging config report, and to retry an unsent kill-switch page, at
    most once per 60 seconds per version.
    A failure of that open is logged and the
    process still returns ``disarmed``. The demo snapshot cycle is not
    attached while its flag is off or the worker is disarmed. The paper
    exit monitor is not attached while its flag is off or the worker is
    disarmed, including when ``PAPER_EXIT_MONITOR_ENABLED`` is true.
    Armed startup does not bind the disarmed role, so missing operational
    dependencies fail closed.
    """

    from app.core.disarmed_worker_boot import (
        WorkerBootRole,
        load_worker_process_settings,
        settings_are_disarmed_paper_worker,
    )
    from app.core.logging import configure_logging
    from app.core.paper_safety import assert_execution_capable_composition_root

    settings = load_worker_process_settings(WorkerBootRole.PAPER_WORKER)
    configure_logging(log_level=settings.log_level, json_logs=settings.log_json)
    from app.observability.tracing import configure_tracing

    configure_tracing(settings)
    assert_execution_capable_composition_root(settings)
    disarmed = settings_are_disarmed_paper_worker(settings)
    from app.observability.run_marker import claim_run_marker, clear_run_marker
    from app.services.worker_restart_alerts import (
        alert_memory_watchdog_repeat,
        alert_unclean_previous_exit,
    )

    marker_path = settings.paper_worker_run_marker_path or None
    alert_unclean_previous_exit(settings, claim_run_marker(marker_path, now=time.time()))
    supervisor = build_paper_worker_supervisor(settings)
    from app.observability.run_marker import mark_run_stopping

    supervisor.on_shutdown_signal = lambda: mark_run_stopping(marker_path, now=time.time())
    if disarmed:
        from app.services.arming_visibility import clear_disarmed_boot_rows

        clear_disarmed_boot_rows()
    from app.services.worker_config_report import publish_worker_config_report

    # Never raises: a degraded or disarmed staging boot is reported, not fatal.
    publish_worker_config_report(settings)
    from app.services.risk.kill_switch import retry_unsent_kill_switch_alert

    retry_unsent_kill_switch_alert(settings)
    if not disarmed and settings.global_kill_switch_active:
        from app.services.safety_alerts import notify_kill_switch_activation

        try:
            notify_kill_switch_activation(
                settings,
                source="global_setting",
                organization_id="system",
            )
        except Exception:
            logger.error("kill_switch_alert_failed", source="global_setting")
    logger.warning(
        "paper_worker_boot",
        posture="disarmed" if disarmed else "armed",
        paper_only=True,
        enable_real_trading=settings.enable_real_trading,
        real_trading_enabled=settings.real_trading_enabled,
    )
    try:
        if once:
            supervisor.run_round()
        else:
            supervisor.serve_until_signal()
    finally:
        supervisor.close()
    # Reached only after a clean stop; an exception leaves the marker behind.
    clear_run_marker(marker_path)
    alert_memory_watchdog_repeat(settings, supervisor.memory_watchdog)
    exit_if_memory_watchdog_tripped(supervisor)
    return "disarmed" if disarmed else "armed"


def exit_if_memory_watchdog_tripped(supervisor: PaperWorkerSupervisor) -> None:
    """After a clean stop, exit nonzero so the platform restarts the worker."""

    if not supervisor.memory_watchdog_tripped:
        return
    stuck = supervisor.alive_components()
    if stuck:
        # A thread that outlived the join budget is non-daemon: a normal exit
        # would wait for it forever with everything else stopped (audit M-4).
        # Open trades keep their BloFin stops; leases expire by TTL.
        logger.error("paper_worker_forced_exit", components=stuck)
        _force_exit(MEMORY_WATCHDOG_EXIT_CODE)
    raise SystemExit(MEMORY_WATCHDOG_EXIT_CODE)


def _force_exit(code: int) -> None:
    """End the process now, after flushing output. Replaced in tests."""

    with contextlib.suppress(Exception):
        sys.stdout.flush()
        sys.stderr.flush()
    os._exit(code)


def main() -> None:
    run_paper_worker_process(once=False)


def _build_armed_supervisor(
    watcher_settings: Settings,
    telegram_settings: Settings,
) -> PaperWorkerSupervisor:
    from app.db.session import get_session_factory
    from app.signal_fusion.memory import UtcClock
    from app.telegram_activation.errors import TelegramActivationError
    from app.telegram_activation.runtime import build_telegram_runtime
    from app.workers.watcher_activation import (
        activation_config_from_settings,
        open_staging_watcher_session,
        run_staging_activation,
    )
    from app.workers.watcher_paper import (
        build_watcher_paper_runtime,
        new_worker_instance_id,
    )

    factory = get_session_factory()
    closers: list[Callable[[], None]] = []
    stops: list[Callable[[], None]] = []
    releases: list[Callable[[], int]] = []
    watcher_idle_wait: Callable[[float, threading.Event], bool] | None = None
    clock = UtcClock()
    instance_id = new_worker_instance_id(watcher_settings.watcher_paper_worker_id)

    watcher_cycle: Callable[[], CycleOutcome]
    if watcher_settings.paper_runtime_environment:
        decision = run_staging_activation(
            watcher_settings,
            start=lambda: None,
            worker_instance_id=instance_id,
        )
        if not decision.allowed and activation_refusal_is_retryable(decision.reason_codes):
            # A provider outage (Binance lease standby, shared ban) or a database
            # / migration refusal at boot is temporary: keep heartbeating and
            # re-run the same preflight with capped backoff (H2, H3).
            recovering = _RecoveringWatcherCycle(
                watcher_settings,
                factory,
                worker_id=instance_id,
                reason=decision.primary_reason,
                clock=clock,
                preflight=lambda: run_staging_activation(
                    watcher_settings, start=lambda: None, worker_instance_id=instance_id
                ),
                open_session=lambda: open_staging_watcher_session(
                    watcher_settings,
                    activation_config_from_settings(watcher_settings),
                    instance_id,
                    factory,
                ),
                closers=closers,
                stops=stops,
                releases=releases,
            )
            watcher_cycle = recovering
            watcher_idle_wait = recovering.idle_wait
        elif not decision.allowed:
            watcher_cycle = _idle_watcher_cycle(
                watcher_settings,
                factory,
                worker_id=instance_id,
                reason=decision.primary_reason,
                clock=clock,
            )
        else:
            config = activation_config_from_settings(watcher_settings)
            try:
                session = open_staging_watcher_session(
                    watcher_settings,
                    config,
                    instance_id,
                    factory,
                )
            except TelegramActivationError as exc:
                watcher_cycle = _refused_watcher_cycle(exc.reason)
            else:
                closers.append(session.close)
                stops.append(session.runtime.stop)
                _append_release(releases, session.runtime)
                watcher_cycle = _scanning_watcher_cycle(session.runtime)
                watcher_idle_wait = getattr(session.runtime, "wait_publishing_monitor", None)
    elif paper_runtime_enabled(watcher_settings):
        runtime = build_watcher_paper_runtime(
            watcher_settings,
            factory,
            worker_id=instance_id,
        )
        stops.append(runtime.stop)
        _append_release(releases, runtime)
        watcher_cycle = _scanning_watcher_cycle(runtime)
        watcher_idle_wait = getattr(runtime, "wait_publishing_monitor", None)
    else:
        watcher_cycle = _static_cycle("disarmed", error="watcher_disabled")

    telegram_runtime = build_telegram_runtime(telegram_settings, factory)
    stops.append(telegram_runtime.stop)

    from app.services.outside_monitoring import TELEGRAM_POLL_OK_COMPONENT, SuccessStamp

    # Stamped by the runtime right at each getUpdates that answered (inbound lane
    # thread included), not after the cycle: a cycle failing after its poll, or a
    # lane poll between cycles, must still count. The stamp swallows its own errors.
    telegram_runtime.on_poll_ok = SuccessStamp(TELEGRAM_POLL_OK_COMPONENT, factory=factory).mark

    def telegram_cycle() -> CycleOutcome:
        return outcome_from_telegram_cycle(telegram_runtime.run_cycle())

    existing_watcher_cycle = watcher_cycle

    def research_watcher_cycle() -> CycleOutcome:
        outcome = existing_watcher_cycle()
        # Reuse this component, its opt-in, and its authority guard. Domain start
        # never arms execution; this tick acquires bounded research receipts only.
        if (
            outcome.status in {"running", "degraded"}
            and watcher_settings.trendpulse_screening_enabled
        ):
            from app.experiments.scheduling import tick_existing_worker

            with factory() as research_session:
                tick_existing_worker(research_session, watcher_settings)
                research_session.commit()
        return outcome

    on_stop = compose_watcher_on_stop(stops, releases, closers)
    from app.services.market_ban_visibility import MarketBanPublisher
    from app.services.price_source_status import PriceSourcePublisher

    ban_publisher = MarketBanPublisher(watcher_settings, factory)
    price_source = PriceSourcePublisher(watcher_settings, factory)

    def published_watcher_cycle() -> CycleOutcome:
        try:
            return research_watcher_cycle()
        finally:
            ban_publisher.observe()
            price_source.observe()

    supervisor = PaperWorkerSupervisor(
        watcher_cycle=_with_worker_heartbeat(watcher_settings, published_watcher_cycle),
        watcher_idle_wait=watcher_idle_wait,
        telegram_cycle=telegram_cycle,
        poll_seconds=float(watcher_settings.watcher_paper_poll_interval_seconds),
        watcher_authority=authority_binding(watcher_settings),
        telegram_authority=authority_binding(telegram_settings),
        on_stop=on_stop,
        memory_diagnostics_enabled=watcher_settings.paper_worker_memory_diagnostics_enabled,
        health_log_interval_seconds=float(watcher_settings.paper_worker_health_log_seconds),
        on_failing=lambda name, streak, error: page_component_failing(
            watcher_settings, name, streak, error
        ),
        telegram_page_after_seconds=(
            watcher_settings.paper_worker_telegram_failure_page_minutes * 60.0
        ),
        on_recovered=lambda name, failed_for: page_component_recovered(
            watcher_settings, name, failed_for
        ),
    )

    # Audit M-4: the scan loop must see the stop on SIGTERM. ``stops`` also grows
    # when a recovering watcher opens its session later, so read it at call time.
    def request_watcher_stops() -> None:
        for stop in tuple(stops):
            stop()

    supervisor.attach_request_stop(request_watcher_stops)
    return supervisor


WORKER_COMPONENT_FAILING = "worker_component_failing"
WORKER_COMPONENT_RECOVERED = "worker_component_recovered"
_COMPONENT_WORDS = {"watcher": "scanning and trade management", "telegram": "Telegram handling"}


def is_database_unavailable(exc: BaseException) -> bool:
    """The database could not be reached or refused work (provider restart, maintenance,
    a dropped connection): SQLAlchemy / psycopg operational errors, not bugs in our queries."""

    from psycopg import OperationalError as PGOperationalError
    from sqlalchemy.exc import OperationalError as SAOperationalError

    return isinstance(exc, (SAOperationalError, PGOperationalError))


def page_component_recovered(settings: Settings, component: str, failed_for: timedelta) -> bool:
    """One Telegram line when a part that was paged as failing works again."""

    from app.services.paper_exit_monitor import ExitMonitorAlert
    from app.services.safety_alerts import deliver_safety_alert

    what = _COMPONENT_WORDS.get(component, component)
    minutes = max(1, round(failed_for.total_seconds() / 60))
    return deliver_safety_alert(
        settings,
        ExitMonitorAlert(
            code=WORKER_COMPONENT_RECOVERED,
            severity="info",
            message=(
                f"\u2705 Back to normal: the bot's {what} works again "
                f"(it was failing for about {minutes} min)."
            ),
            fields={"dedup_key": f"{WORKER_COMPONENT_RECOVERED}:{component}"},
            telegram_verbatim=True,
        ),
    )


def page_component_failing(settings: Settings, component: str, streak: int, error: str) -> bool:
    """Telegram page for a worker part that keeps failing while the worker is alive (M-9)."""

    from app.services.paper_exit_monitor import ExitMonitorAlert
    from app.services.safety_alerts import deliver_safety_alert

    what = _COMPONENT_WORDS.get(component, component)
    if error.startswith("OperationalError"):
        headline = (
            f"\u26a0\ufe0f The bot can't reach its database: its {what} has failed for "
            f"over 5 minutes ({streak} cycles in a row)."
        )
    elif component == "telegram":
        minutes = settings.paper_worker_telegram_failure_page_minutes
        headline = (
            f"\u26a0\ufe0f The bot's {what} has been failing for at least {minutes:g} minutes "
            f"({streak} cycles in a row)."
        )
    else:
        headline = f"\u26a0\ufe0f The bot's {what} has failed {streak} cycles in a row."
    message = "\n".join(
        [
            headline,
            f"Last error: {error[:120]}",
            "The worker is still running and retries with a longer wait. "
            "Open positions keep their BloFin stops.",
        ]
    )
    return deliver_safety_alert(
        settings,
        ExitMonitorAlert(
            code=WORKER_COMPONENT_FAILING,
            severity="critical",
            message=message,
            fields={"dedup_key": f"{WORKER_COMPONENT_FAILING}:{component}"},
            telegram_verbatim=True,
        ),
    )


class _NowClock(Protocol):
    def now(self) -> datetime: ...


def _with_worker_heartbeat(
    settings: Settings,
    cycle: Callable[[], CycleOutcome],
) -> Callable[[], CycleOutcome]:
    """Publish the external heartbeat around one watcher cycle."""

    from app.services.outside_monitoring import WORKER_DATABASE_INCIDENT, LoopFailureStreak
    from app.services.worker_heartbeat import watch_cycle_with_heartbeat

    streak = LoopFailureStreak(
        settings,
        key=WORKER_DATABASE_INCIDENT,
        threshold=settings.paper_worker_db_failure_alert_loops,
    )
    return watch_cycle_with_heartbeat(settings, cycle, database_streak=streak)


def compose_watcher_on_stop(
    stops: list[Callable[[], None]],
    releases: list[Callable[[], int]],
    closers: list[Callable[[], None]],
) -> Callable[[], None]:
    """Stop runtimes, then hand watcher leases over, then close resources.

    Releases and closers run even when a stop raises; a failing release is
    logged and leaves the lease to TTL expiry. The stop error still surfaces.
    """

    def on_stop() -> None:
        try:
            try:
                for stop in stops:
                    stop()
            finally:
                for release in releases:
                    try:
                        release()
                    except Exception:
                        logger.warning("paper_worker_lease_release_failed", exc_info=True)
        finally:
            for close in closers:
                close()

    return on_stop


def _append_release(releases: list[Callable[[], int]], runtime: object) -> None:
    release = getattr(runtime, "release_held_leases", None)
    if callable(release):
        releases.append(release)


def _static_cycle(status: str, *, error: str = "") -> Callable[[], CycleOutcome]:
    def cycle() -> CycleOutcome:
        return CycleOutcome(status=status, error=error)

    return cycle


def _refused_watcher_cycle(reason: str) -> Callable[[], CycleOutcome]:
    def cycle() -> CycleOutcome:
        return CycleOutcome(status="refused", error=reason)

    return cycle


def _scanning_watcher_cycle(runtime: WatcherPaperRuntime) -> Callable[[], CycleOutcome]:
    def cycle() -> CycleOutcome:
        return outcome_from_watcher_report(runtime.run_cycle())

    return cycle


def _idle_watcher_cycle(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    worker_id: str,
    reason: str,
    clock: _NowClock,
) -> Callable[[], CycleOutcome]:
    from app.workers.watcher_paper import publish_idle_watcher_status

    def cycle() -> CycleOutcome:
        publish_idle_watcher_status(
            settings,
            session_factory,
            worker_id=worker_id,
            reason=reason,
            now=clock.now(),
        )
        _reconcile_demo_while_idle(settings, session_factory, clock)
        state = "disarmed" if reason == "activation_disarmed" else "refused"
        return CycleOutcome(status=state, error=reason)

    return cycle


def _reconcile_demo_while_idle(
    settings: Settings, session_factory: sessionmaker[Session], clock: _NowClock
) -> None:
    """Keep governed demo lifecycle rows current while the Watcher cannot scan (M7)."""

    if not settings.governed_blofin_demo_enabled:
        return
    from app.workers.watcher_paper import reconcile_governed_demo_once

    try:
        reconcile_governed_demo_once(settings, session_factory, clock)
    except Exception as exc:
        logger.error("governed_demo_idle_reconciliation_failed", error=_safe_error(exc))


# Consecutive failed cycles at which a component escalates to a critical log
# line; after the last one, every further multiple of it escalates again (I7).
_FAILURE_ESCALATION_STREAKS = (5, 20, 80)
# Refused watcher cycles come every ~30 s: 40 is about 20 minutes without a scan.
_NOT_SCANNING_ALERT_STREAKS = (40, 160)
# From this many consecutive failures the inter-cycle wait doubles, capped at
# 8x the poll interval (2 min at 15 s, well inside one 15 m bar).
_FAILURE_BACKOFF_AFTER = 5
_FAILURE_BACKOFF_MAX_MULTIPLIER = 8


def failure_backoff_multiplier(consecutive_failures: int) -> int:
    if consecutive_failures < _FAILURE_BACKOFF_AFTER:
        return 1
    exponent = min(consecutive_failures - _FAILURE_BACKOFF_AFTER + 1, 3)
    return int(min(2**exponent, _FAILURE_BACKOFF_MAX_MULTIPLIER))


def failure_backoff_interval(interval: float, consecutive_failures: int) -> float:
    """Slow a component that fails every cycle, instead of hammering at full cadence."""

    return interval * failure_backoff_multiplier(consecutive_failures)


# Refusals that clear on their own: the market provider at that moment, or the
# database at boot (a Postgres blip, or the worker starting before the API's
# pre-deploy `alembic upgrade head` finishes: H2). The preflight is read-only,
# so it is retried forever with capped backoff instead of idling until a human
# restarts the worker (H3). Config, lineage-only and authority refusals still
# need a restart to re-evaluate.
_PROVIDER_ACTIVATION_REASONS = frozenset({"provider_unavailable", "freshness_fail_closed"})
_DATABASE_ACTIVATION_REASONS = frozenset(
    {"activation_probe_failed", "migration_unhealthy", "strategy_lineage_invalid"}
)
_RETRYABLE_ACTIVATION_REASONS = _PROVIDER_ACTIVATION_REASONS | _DATABASE_ACTIVATION_REASONS
ACTIVATION_RETRY_SECONDS = 60.0
# Backoff doubles from ACTIVATION_RETRY_SECONDS up to this cap; there is no
# attempt limit.
ACTIVATION_RETRY_MAX_SECONDS = 900.0
# From this failed attempt on (about 30 min of backoff: 60+120+240+480+900 s)
# each further failure logs at error so a prolonged refusal pages.
ACTIVATION_RETRY_ESCALATE_AFTER = 5


def activation_refusal_is_retryable(reason_codes: tuple[str, ...]) -> bool:
    """True when every reason can clear without a restart.

    ``strategy_lineage_invalid`` alone is a configuration problem; it is only
    retryable next to a failed database probe or an unhealthy migration, which
    make the lineage read meaningless.
    """

    codes = set(reason_codes)
    if not codes or not codes <= _RETRYABLE_ACTIVATION_REASONS:
        return False
    return codes != {"strategy_lineage_invalid"}


class _RecoveringWatcherCycle:
    """Idle Watcher that re-runs preflight after a refusal that can clear.

    Heartbeats like the idle cycle. It runs the full preflight again after
    ``retry_seconds``, doubling the wait up to ``max_retry_seconds``; once the
    preflight clears it opens the staging session and scans. A non-retryable
    refusal on a later attempt stops the retries; the worker then stays idle
    until a restart. ``max_attempts`` is None (retry forever) outside tests.
    """

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        *,
        worker_id: str,
        reason: str,
        clock: _NowClock,
        preflight: Callable[[], object],
        open_session: Callable[[], object],
        closers: list[Callable[[], None]],
        stops: list[Callable[[], None]],
        releases: list[Callable[[], int]],
        retry_seconds: float | None = None,
        max_retry_seconds: float | None = None,
        max_attempts: int | None = None,
        escalate_after: int | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._factory = session_factory
        self._worker_id = worker_id
        self._reason = reason
        self._clock = clock
        self._preflight = preflight
        self._open_session = open_session
        self._closers = closers
        self._stops = stops
        self._releases = releases
        self._retry_seconds = ACTIVATION_RETRY_SECONDS if retry_seconds is None else retry_seconds
        self._max_retry_seconds = max(
            self._retry_seconds,
            ACTIVATION_RETRY_MAX_SECONDS if max_retry_seconds is None else max_retry_seconds,
        )
        self._max_attempts = max_attempts
        self._escalate_after = (
            ACTIVATION_RETRY_ESCALATE_AFTER if escalate_after is None else escalate_after
        )
        self._monotonic = monotonic
        self._next_attempt_at: float | None = monotonic() + self._retry_seconds
        self.attempts = 0
        self.runtime: WatcherPaperRuntime | None = None

    def __call__(self) -> CycleOutcome:
        due = self._next_attempt_at
        if self.runtime is None and due is not None and self._monotonic() >= due:
            self._attempt()
        if self.runtime is not None:
            return outcome_from_watcher_report(self.runtime.run_cycle())
        from app.workers.watcher_paper import publish_idle_watcher_status

        publish_idle_watcher_status(
            self._settings,
            self._factory,
            worker_id=self._worker_id,
            reason=self._reason,
            now=self._clock.now(),
        )
        _reconcile_demo_while_idle(self._settings, self._factory, self._clock)
        return CycleOutcome(status="refused", error=self._reason)

    def idle_wait(self, interval: float, stop: threading.Event) -> bool:
        waiter = getattr(self.runtime, "wait_publishing_monitor", None)
        if callable(waiter):
            return bool(waiter(interval, stop))
        return stop.wait(interval)

    def retry_delay(self, attempts: int) -> float:
        """Seconds before the attempt after ``attempts`` failures (capped doubling)."""

        exponent = min(max(attempts - 1, 0), 16)
        return float(min(self._retry_seconds * (2**exponent), self._max_retry_seconds))

    def _attempt(self) -> None:
        from app.telegram_activation.errors import TelegramActivationError

        self.attempts += 1
        delay = self.retry_delay(self.attempts)
        self._next_attempt_at = self._monotonic() + delay
        decision = self._preflight()
        if not decision.allowed:  # type: ignore[attr-defined]
            self._reason = decision.primary_reason  # type: ignore[attr-defined]
            if not activation_refusal_is_retryable(decision.reason_codes):  # type: ignore[attr-defined]
                self._next_attempt_at = None
                logger.warning(
                    "watcher_paper_activation_retry_stopped",
                    attempts=self.attempts,
                    reason=self._reason,
                    worker_id=self._worker_id,
                )
            elif self._max_attempts is not None and self.attempts >= self._max_attempts:
                self._next_attempt_at = None
                logger.error(
                    "watcher_paper_activation_retry_exhausted",
                    attempts=self.attempts,
                    max_attempts=self._max_attempts,
                    reason=self._reason,
                    worker_id=self._worker_id,
                    action="restart the worker once the refusal clears",
                )
            else:
                log = logger.error if self.attempts >= self._escalate_after else logger.warning
                log(
                    "watcher_paper_activation_retry_failed",
                    attempt=self.attempts,
                    max_attempts=self._max_attempts,
                    retry_in_seconds=delay,
                    reason=self._reason,
                    worker_id=self._worker_id,
                )
            return
        try:
            session = self._open_session()
        except TelegramActivationError as exc:
            self._reason = exc.reason
            self._next_attempt_at = None
            return
        self._closers.append(session.close)  # type: ignore[attr-defined]
        self._stops.append(session.runtime.stop)  # type: ignore[attr-defined]
        _append_release(self._releases, session.runtime)  # type: ignore[attr-defined]
        self.runtime = session.runtime  # type: ignore[attr-defined]
        self._next_attempt_at = None
        logger.warning(
            "watcher_paper_activation_recovered",
            attempts=self.attempts,
            worker_id=self._worker_id,
            paper_only=True,
        )


def _guard(
    binding: tuple[AuthorityProbe, AuthorityRestore] | None,
) -> _AuthorityGuard | None:
    if binding is None:
        return None
    probe, restore = binding
    return _AuthorityGuard(probe=probe, restore=restore, baseline=probe())


def _drain_wakeup(read_fd: int) -> None:
    while True:
        try:
            chunk = os.read(read_fd, 1024)
        except BlockingIOError:
            return
        if not chunk:
            return


def _new_worker_id() -> str:
    """Per-process id: host, pid and a short random suffix. Not a secret."""

    return f"{socket.gethostname()[:60]}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _iso(moment: datetime | None) -> str:
    if moment is None:
        return ""
    return moment.astimezone(UTC).isoformat()


def is_transient_db_error(exc: BaseException) -> bool:
    """Lost connection or aborted transaction, including one wrapped by a runtime."""

    from sqlalchemy.exc import DBAPIError, OperationalError, PendingRollbackError

    seen: BaseException | None = exc
    for _ in range(3):
        if seen is None:
            return False
        if isinstance(seen, PendingRollbackError | OperationalError):
            return True
        if isinstance(seen, DBAPIError) and seen.connection_invalidated:
            return True
        seen = seen.__cause__
    return False


def _safe_error(exc: BaseException) -> str:
    text = f"{type(exc).__name__}: {exc}"
    return text[:120]


if __name__ == "__main__":
    main()

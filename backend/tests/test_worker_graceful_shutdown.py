"""Graceful worker shutdown (audit M-4).

After SIGTERM the worker must stop between scopes and before any new order, end
its market-read sleeps, release its leases inside the join budget, and on the
memory-watchdog path exit even when a thread is stuck. Nothing that protects or
closes an open trade is interrupted: the reconcile step and every non-scan sleep
keep running.
"""

# ruff: noqa: F811  (the session_factory fixture is imported from the watcher runtime tests)
from __future__ import annotations

import threading
import time
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.core import shutdown
from app.core.shutdown import ShutdownRequestedError, interruptible_reads
from app.market_contracts.adapters.request_budget import SlidingWeightBudget
from app.workers import paper_worker
from app.workers.paper_worker import CycleOutcome, PaperWorkerSupervisor
from tests.test_watcher_paper_runtime import (  # noqa: F401
    _publish_scan,
    _runtime,
    session_factory,
)

# The interruptible sleep.


def test_outside_a_scope_sleep_is_plain_time_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    slept: list[float] = []
    monkeypatch.setattr(shutdown.time, "sleep", slept.append)
    shutdown.sleep(7.0)
    assert slept == [7.0]


def test_inside_a_scope_a_set_event_ends_the_sleep_at_once() -> None:
    stop = threading.Event()
    stop.set()
    started = time.monotonic()
    with interruptible_reads(stop), pytest.raises(ShutdownRequestedError):
        shutdown.sleep(30.0)
    assert time.monotonic() - started < 1.0


def test_inside_a_scope_an_unset_event_sleeps_the_full_time() -> None:
    with interruptible_reads(threading.Event()):
        started = time.monotonic()
        shutdown.sleep(0.05)
    assert time.monotonic() - started >= 0.04


def test_the_scope_is_per_thread_and_restored(monkeypatch: pytest.MonkeyPatch) -> None:
    stop = threading.Event()
    stop.set()
    slept: list[float] = []
    monkeypatch.setattr(shutdown.time, "sleep", slept.append)
    with interruptible_reads(stop):
        # A closing or protecting thread has no scope: it is never cut short.
        worker = threading.Thread(target=lambda: shutdown.sleep(3.0))
        worker.start()
        worker.join(timeout=2)
    assert slept == [3.0]
    shutdown.sleep(1.0)  # scope ended: plain sleep again
    assert slept == [3.0, 1.0]


def test_a_budget_wait_is_cut_short_instead_of_running_to_its_limit() -> None:
    budget = SlidingWeightBudget(limit=1, max_wait_seconds=60.0)
    budget.acquire(1, sleeper=lambda _s: None)
    stop = threading.Event()
    stop.set()
    started = time.monotonic()
    with interruptible_reads(stop), pytest.raises(ShutdownRequestedError):
        budget.acquire(1, sleeper=shutdown.sleep)
    assert time.monotonic() - started < 1.0


# The watcher scan loop.


def _runtime_with_scopes(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch, count: int
) -> tuple[Any, list[str]]:
    runtime, _clock, _probe, _store = _runtime(session_factory)
    targets = tuple(
        SimpleNamespace(symbol=f"COIN{index}USDT", scan_scope=f"s{index}") for index in range(count)
    )
    scanned: list[str] = []

    def scan_one(_session: object, target: Any) -> Any:
        scanned.append(target.scan_scope)
        return replace(_publish_scan(target.symbol, scope=target.scan_scope), lease_owner=None)

    monkeypatch.setattr(runtime, "_load_targets", lambda _session: targets)
    monkeypatch.setattr(runtime, "_scan_one", scan_one)
    return runtime, scanned


def test_all_scopes_are_scanned_when_not_stopping(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, scanned = _runtime_with_scopes(session_factory, monkeypatch, 3)
    runtime.run_cycle()
    assert scanned == ["s0", "s1", "s2"]


def test_the_cycle_stops_between_scopes_after_a_stop(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, scanned = _runtime_with_scopes(session_factory, monkeypatch, 3)
    first = runtime._scan_one

    def stop_after_first(session: object, target: Any) -> Any:
        scan = first(session, target)
        runtime.stop()  # SIGTERM arrives while the first scope is scanned
        return scan

    monkeypatch.setattr(runtime, "_scan_one", stop_after_first)
    report = runtime.run_cycle()
    assert scanned == ["s0"]
    assert len(report.scans) == 1


def test_a_stop_before_the_cycle_scans_nothing_but_still_reconciles(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, scanned = _runtime_with_scopes(session_factory, monkeypatch, 2)
    reconciled: list[bool] = []
    monkeypatch.setattr(
        runtime, "_reconcile_governed_demo_effects", lambda: reconciled.append(True)
    )
    runtime.stop()
    runtime.run_cycle()
    assert scanned == []
    assert reconciled == [True]  # protecting and closing open trades is not gated


def test_no_new_order_is_started_after_a_stop(
    session_factory: sessionmaker[Session],
) -> None:
    runtime, _clock, probe, _store = _runtime(session_factory)
    target = SimpleNamespace(market_projection=False)
    report = _publish_scan("BTCUSDT")
    runtime.stop()
    stopped = runtime._continue_paper_loop(None, target, report, None)  # type: ignore[arg-type]
    assert (stopped.paper_loop_stage, stopped.paper_loop_reason) == ("blocked", "shutting_down")
    assert probe.execution == [] and probe.unused is True


def test_a_scan_interrupted_in_a_read_is_a_quiet_blocked_report(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, _clock, _probe, _store = _runtime(session_factory)
    target = SimpleNamespace(
        organization_id=_publish_scan("BTCUSDT").organization_id,
        scan_scope="s",
        symbol="BTCUSDT",
        user_id=None,
        fusion_policy_version="v",
        configuration_revision=None,
        assignment_id=None,
    )

    def interrupted(_session: object, _target: object) -> Any:
        raise ShutdownRequestedError("worker is stopping")

    monkeypatch.setattr(runtime, "_scan_target", interrupted)
    report = runtime._scan_one_isolated(None, target)  # type: ignore[arg-type]
    assert (report.status, report.reason_code) == ("blocked", "shutting_down")


def test_an_interrupted_retry_wait_keeps_the_first_result_and_its_lease_token(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, _clock, _probe, _store = _runtime(session_factory)
    first_result = SimpleNamespace(fencing_token=7)
    orchestrator = SimpleNamespace(run_worker=lambda *_a, **_k: first_result)
    monkeypatch.setattr(runtime, "_should_retry_after_forming_candle", lambda _r: True)

    def interrupted(_symbol: str) -> bool:
        raise ShutdownRequestedError("worker is stopping")

    monkeypatch.setattr(runtime, "_wait_for_closed_bar", interrupted)
    target = SimpleNamespace(scan_scope="s", symbol="BTCUSDT")
    monkeypatch.setattr(runtime, "_idempotency_key", lambda _t: "k")
    result = runtime._run_worker_with_forming_retry(
        orchestrator,  # type: ignore[arg-type]
        request=SimpleNamespace(),  # type: ignore[arg-type]
        target=target,  # type: ignore[arg-type]
    )
    assert result is first_result


# The supervisor: leases released inside the budget, forced exit on the watchdog path.


def test_request_stop_reaches_the_watcher_before_any_join() -> None:
    order: list[str] = []
    supervisor = PaperWorkerSupervisor(
        watcher_cycle=lambda: CycleOutcome(status="running"),
        telegram_cycle=lambda: CycleOutcome(status="running"),
        poll_seconds=0.01,
    )
    supervisor.attach_request_stop(lambda: order.append("watcher_stop"))
    supervisor.request_stop()
    assert order == ["watcher_stop"]


def test_a_cycle_in_a_read_ends_on_sigterm_and_the_leases_are_released() -> None:
    stop = threading.Event()
    in_read = threading.Event()
    released: list[bool] = []

    def watcher_cycle() -> CycleOutcome:
        in_read.set()
        with interruptible_reads(stop):
            try:
                shutdown.sleep(60.0)  # a rate-limit wait that used to outlast the budget
            except ShutdownRequestedError:
                return CycleOutcome(status="running")
        return CycleOutcome(status="running")

    supervisor = PaperWorkerSupervisor(
        watcher_cycle=watcher_cycle,
        telegram_cycle=lambda: CycleOutcome(status="running"),
        poll_seconds=0.01,
        on_stop=lambda: released.append(True),
        shutdown_budget_seconds=5.0,
        join_timeout_seconds=5.0,
    )
    supervisor.attach_request_stop(stop.set)
    supervisor.start()
    assert in_read.wait(timeout=2)
    started = time.monotonic()
    supervisor.request_stop()
    supervisor.join()
    supervisor.close()
    assert time.monotonic() - started < 3.0
    assert supervisor.alive_components() == []
    assert released == [True]  # the stop hook (lease release) ran


class _Forced(BaseException):
    pass


def _tripped(*, alive: list[str]) -> Any:
    return SimpleNamespace(memory_watchdog_tripped=True, alive_components=lambda: alive)


def test_watchdog_exit_is_forced_when_a_thread_outlived_the_join_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    forced: list[int] = []

    def force_exit(code: int) -> None:
        forced.append(code)
        raise _Forced  # os._exit never returns

    monkeypatch.setattr(paper_worker, "_force_exit", force_exit)
    with pytest.raises(_Forced):
        paper_worker.exit_if_memory_watchdog_tripped(_tripped(alive=["watcher"]))
    assert forced == [paper_worker.MEMORY_WATCHDOG_EXIT_CODE]


def test_watchdog_exit_is_a_normal_exit_after_a_clean_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    forced: list[int] = []
    monkeypatch.setattr(paper_worker, "_force_exit", forced.append)
    with pytest.raises(SystemExit) as raised:
        paper_worker.exit_if_memory_watchdog_tripped(_tripped(alive=[]))
    assert raised.value.code == paper_worker.MEMORY_WATCHDOG_EXIT_CODE and forced == []


def test_no_exit_when_the_watchdog_did_not_trip(monkeypatch: pytest.MonkeyPatch) -> None:
    forced: list[int] = []
    monkeypatch.setattr(paper_worker, "_force_exit", forced.append)
    supervisor = SimpleNamespace(memory_watchdog_tripped=False, alive_components=lambda: ["x"])
    paper_worker.exit_if_memory_watchdog_tripped(supervisor)  # type: ignore[arg-type]
    assert forced == []

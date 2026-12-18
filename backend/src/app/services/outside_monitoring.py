"""Outside monitoring: last-success stamps, ``GET /health/deep`` checks, incident alerts.

The paper worker already writes its ``paper_worker`` heartbeat row each loop.
It also stamps the last successful BloFin demo read (``blofin_demo_ok``) and
the last successful Telegram poll (``telegram_poll_ok``) in the same
``controlled_runtime_status`` table, so no migration is needed.

``GET /health/deep`` reads those rows: 200 when the database answers and every
checked row is fresh, 503 with a short list of failing checks otherwise. A free
external uptime checker polls it (``docs/outside_monitoring.md``).

Alerts go to the existing safety-alert Telegram chat only (``deliver_safety_alert``):
one message when an incident opens and one when it recovers. An incident opens only
after ``OUTAGE_ALERT_MIN_SECONDS`` (default 30 min) of continuous failure measured on
the wall clock from the first failure; until then it is ``pending`` and a recovery
sends nothing (Sofien, 18 Dec 2026). The API tracks heartbeat incidents in
``incident:<key>`` rows so several API processes (and ``GET /health/paper-worker``)
share one incident; the worker tracks its own database and BloFin streaks in memory,
because a database it cannot reach cannot hold its ledger either.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol

import structlog
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Environment, Settings, TelegramInboundMode
from app.db.runtime_status import ControlledRuntimeStatusRow
from app.persistence.runtime_status import (
    PAPER_EXIT_MONITOR_COMPONENT,
    PAPER_WORKER_COMPONENT,
    RuntimeStatusWrite,
    load_runtime_rows,
    publish_runtime_status,
)
from app.services.paper_exit_monitor import ExitMonitorAlert

logger = structlog.get_logger(__name__)

BLOFIN_DEMO_OK_COMPONENT = "blofin_demo_ok"
TELEGRAM_POLL_OK_COMPONENT = "telegram_poll_ok"
SUCCESS_STAMP_COMPONENTS = (BLOFIN_DEMO_OK_COMPONENT, TELEGRAM_POLL_OK_COMPONENT)
INCIDENT_COMPONENT_PREFIX = "incident:"

WORKER_HEARTBEAT_INCIDENT = "worker_heartbeat"
WORKER_DATABASE_INCIDENT = "worker_database"
WORKER_BLOFIN_INCIDENT = "worker_blofin_demo"
EXIT_MONITOR_HEARTBEAT_INCIDENT = "exit_monitor_heartbeat"

Freshness = Literal["ok", "stale", "missing"]
IncidentResult = Literal["alerted", "recovered"] | None
SendAlert = Callable[..., bool]


@dataclass(frozen=True, slots=True)
class IncidentText:
    alert_code: str
    alert_message: str
    recovered_code: str
    recovered_what: str


INCIDENT_TEXTS: dict[str, IncidentText] = {
    WORKER_HEARTBEAT_INCIDENT: IncidentText(
        alert_code="worker_heartbeat_incident",
        alert_message=(
            "⚠️ The paper worker has stopped reporting for 30 minutes or more: its "
            "heartbeat is stale or missing. It may be down or hung. Open positions keep "
            "their BloFin stops."
        ),
        recovered_code="worker_heartbeat_recovered",
        recovered_what="the paper worker is reporting again",
    ),
    WORKER_DATABASE_INCIDENT: IncidentText(
        alert_code="worker_database_unreachable",
        alert_message=(
            "⚠️ The paper worker can't reach its database: every heartbeat write has "
            "failed for 30 minutes or more. It keeps retrying."
        ),
        recovered_code="worker_database_recovered",
        recovered_what="the paper worker reaches its database again",
    ),
    WORKER_BLOFIN_INCIDENT: IncidentText(
        alert_code="worker_blofin_demo_unreachable",
        alert_message=(
            "⚠️ The paper worker can't read the BloFin demo account: every sync has "
            "failed for 30 minutes or more. It keeps retrying with a longer wait."
        ),
        recovered_code="worker_blofin_demo_recovered",
        recovered_what="the paper worker reads the BloFin demo account again",
    ),
    EXIT_MONITOR_HEARTBEAT_INCIDENT: IncidentText(
        alert_code="exit_monitor_heartbeat_incident",
        alert_message=(
            "⚠️ The paper exit monitor has stopped reporting: its heartbeat is stale "
            "or missing. Open positions keep their BloFin stops."
        ),
        recovered_code="exit_monitor_heartbeat_recovered",
        recovered_what="the paper exit monitor is reporting again",
    ),
}


# --------------------------------------------------------------------------- staleness


def _utc(moment: datetime) -> datetime:
    """SQLite returns naive datetimes; every stored time is UTC."""

    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def freshness(last: datetime | None, *, now: datetime, max_age_seconds: int) -> Freshness:
    if last is None:
        return "missing"
    age = (_utc(now) - _utc(last)).total_seconds()
    return "ok" if age <= max_age_seconds else "stale"


def _row_time(rows: Mapping[str, object], component: str) -> datetime | None:
    value = getattr(rows.get(component), "heartbeat_at", None)
    return value if isinstance(value, datetime) else None


@dataclass(frozen=True, slots=True)
class DeepHealth:
    checks: dict[str, str]
    failing: tuple[str, ...]

    @property
    def healthy(self) -> bool:
        return not self.failing


def evaluate_deep_health(
    settings: Settings,
    *,
    now: datetime,
    rows: Mapping[str, object] | None,
) -> DeepHealth:
    """``rows`` is None when the database could not be read.

    BloFin and Telegram are checked when this process has them enabled or the
    worker has stamped a success (the worker removes stamps of parts it does
    not run at boot), so an API whose env lacks the worker's flags still checks them.
    """

    names = ("worker_heartbeat", "blofin_demo", "telegram_poll")
    if rows is None:
        return DeepHealth(
            checks={"database": "down", **dict.fromkeys(names, "unknown")},
            failing=("database_down",),
        )
    plan: tuple[tuple[str, str, int, bool], ...] = (
        (
            "worker_heartbeat",
            PAPER_WORKER_COMPONENT,
            settings.deep_health_worker_max_age_seconds,
            True,
        ),
        (
            "blofin_demo",
            BLOFIN_DEMO_OK_COMPONENT,
            settings.deep_health_blofin_max_age_seconds,
            settings.blofin_demo_snapshot_sync_enabled,
        ),
        (
            "telegram_poll",
            TELEGRAM_POLL_OK_COMPONENT,
            settings.deep_health_telegram_max_age_seconds,
            settings.telegram_inbound_mode is TelegramInboundMode.POLLING,
        ),
    )
    checks: dict[str, str] = {"database": "ok"}
    failing: list[str] = []
    for name, component, max_age, enabled in plan:
        if not enabled and component not in rows:
            checks[name] = "disabled"
            continue
        state = freshness(_row_time(rows, component), now=now, max_age_seconds=max_age)
        checks[name] = state
        if state != "ok":
            failing.append(f"{name}_{state}")
    return DeepHealth(checks=checks, failing=tuple(failing))


def _session_factory() -> sessionmaker[Session]:
    from app.db.session import get_session_factory

    return get_session_factory()


def read_runtime_rows(
    factory: sessionmaker[Session] | None = None,
) -> dict[str, ControlledRuntimeStatusRow] | None:
    """All runtime rows, or None when the database cannot be read (logged by type only)."""

    try:
        with (factory or _session_factory())() as session:
            return dict(load_runtime_rows(session))
    except Exception as exc:
        # Never log exception text: database errors can carry connection details.
        logger.warning("outside_monitoring_database_unreadable", error_type=type(exc).__name__)
        return None


# --------------------------------------------------------------------------- incidents


IncidentPhase = Literal["closed", "pending", "open"]


@dataclass(frozen=True, slots=True)
class IncidentState:
    """``pending``: failing, not paged yet. ``open``: paged. ``since``: first failure
    (``closed``: when it closed)."""

    phase: IncidentPhase
    since: datetime

    @property
    def open(self) -> bool:
        return self.phase == "open"


def next_incident_state(
    previous: IncidentState,
    *,
    failing: bool,
    now: datetime,
    min_seconds: float,
    failing_since: datetime | None = None,
) -> IncidentState | None:
    """The next state, or None when nothing changes.

    ``failing_since`` is the first failure when the caller knows it (a heartbeat's
    last write); otherwise the first check that saw the failure starts the clock.
    """

    if not failing:
        return None if previous.phase == "closed" else IncidentState("closed", now)
    if previous.phase == "open":
        return None
    candidates = [_utc(failing_since or now)]
    if previous.phase == "pending":
        candidates.append(_utc(previous.since))
    since = min(candidates)
    if (_utc(now) - since).total_seconds() >= min_seconds:
        return IncidentState("open", since)
    if previous.phase == "pending" and _utc(previous.since) == since:
        return None
    return IncidentState("pending", since)


Decide = Callable[[IncidentState], IncidentState | None]


class IncidentLedger(Protocol):
    def advance(
        self, key: str, decide: Decide, *, now: datetime
    ) -> tuple[IncidentState, IncidentState] | None:
        """Apply ``decide`` atomically. Return (previous, new), or None when unchanged."""

    def put(self, key: str, state: IncidentState) -> None:
        """Restore a state after a send failed, so the next check retries."""


class MemoryIncidentLedger:
    """Process-local incident state (the worker, or tests)."""

    def __init__(self) -> None:
        self._states: dict[str, IncidentState] = {}
        self._lock = threading.Lock()

    def advance(
        self, key: str, decide: Decide, *, now: datetime
    ) -> tuple[IncidentState, IncidentState] | None:
        with self._lock:
            previous = self._states.get(key, IncidentState("closed", now))
            new = decide(previous)
            if new is None:
                return None
            self._states[key] = new
            return previous, new

    def put(self, key: str, state: IncidentState) -> None:
        with self._lock:
            self._states[key] = state


def _row_phase(row: ControlledRuntimeStatusRow) -> IncidentPhase:
    state = row.activation_state
    return state if state in ("pending", "open") else "closed"  # type: ignore[return-value]


class RuntimeStatusIncidentLedger:
    """Incident state in ``controlled_runtime_status`` (``incident:<key>``), row-locked."""

    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def advance(
        self, key: str, decide: Decide, *, now: datetime
    ) -> tuple[IncidentState, IncidentState] | None:
        component = (INCIDENT_COMPONENT_PREFIX + key)[:64]
        with self._factory() as session, session.begin():
            row = session.get(ControlledRuntimeStatusRow, component, with_for_update=True)
            if row is None:
                previous = IncidentState("closed", now)
            else:
                previous = IncidentState(_row_phase(row), _utc(row.heartbeat_at))
            new = decide(previous)
            if new is None:
                return None
            if row is None:
                session.add(_incident_row(component, new))
            else:
                row.activation_state = new.phase
                row.heartbeat_at = new.since
            return previous, new

    def put(self, key: str, state: IncidentState) -> None:
        component = (INCIDENT_COMPONENT_PREFIX + key)[:64]
        with self._factory() as session, session.begin():
            row = session.get(ControlledRuntimeStatusRow, component, with_for_update=True)
            if row is None:
                session.add(_incident_row(component, state))
                return
            row.activation_state = state.phase
            row.heartbeat_at = state.since


def _incident_row(component: str, state: IncidentState) -> ControlledRuntimeStatusRow:
    return ControlledRuntimeStatusRow(
        component=component,
        worker_id="outside-monitoring",
        heartbeat_at=state.since,
        activation_state=state.phase,
        market_source="incident",
    )


def _default_send(settings: Settings, alert: ExitMonitorAlert, **kwargs: object) -> bool:
    from app.services.safety_alerts import deliver_safety_alert

    return deliver_safety_alert(settings, alert, now=kwargs.get("now"))  # type: ignore[arg-type]


def track_incident(
    settings: Settings,
    *,
    key: str,
    failing: bool,
    now: datetime,
    ledger: IncidentLedger,
    send: SendAlert | None = None,
    failing_since: datetime | None = None,
) -> IncidentResult:
    """One Telegram message when an incident opens, one when it closes.

    An incident opens only after ``settings.outage_alert_min_seconds`` of continuous
    failure (from ``failing_since``, or from the first failing check). A recovery
    before that sends nothing. A send that fails while Telegram is configured
    restores the previous state, so the next check retries. Without a bot token or
    chat id nothing can be sent; the state still moves so the log is not repeated.
    """

    from app.services.safety_alerts import telegram_safety_configured

    min_seconds = float(settings.outage_alert_min_seconds)
    moved = ledger.advance(
        key,
        lambda state: next_incident_state(
            state,
            failing=failing,
            now=now,
            min_seconds=min_seconds,
            failing_since=failing_since,
        ),
        now=now,
    )
    if moved is None:
        return None
    previous, new = moved
    if new.phase == "pending" or (new.phase == "closed" and previous.phase != "open"):
        # Not paged: pending, or a blip that ended inside the window.
        logger.info("outside_monitoring_incident", incident=key, state=new.phase)
        return None
    text = INCIDENT_TEXTS[key]
    if failing:
        alert = ExitMonitorAlert(
            code=text.alert_code,
            severity="critical",
            message=text.alert_message,
            fields={"dedup_key": f"{text.alert_code}:{now.isoformat()}"},
            telegram_verbatim=True,
        )
    else:
        minutes = max(1, round((_utc(now) - previous.since).total_seconds() / 60))
        alert = ExitMonitorAlert(
            code=text.recovered_code,
            severity="info",
            message=(
                f"✅ Back to normal: {text.recovered_what} "
                f"(it was failing for about {minutes} min)."
            ),
            fields={"dedup_key": f"{text.recovered_code}:{now.isoformat()}"},
            telegram_verbatim=True,
        )
    log = logger.error if failing else logger.info
    log("outside_monitoring_incident", incident=key, state="open" if failing else "recovered")
    if not telegram_safety_configured(settings):
        logger.warning("safety_alert_telegram_unconfigured", code=alert.code)
        return None
    try:
        sent = (send or _default_send)(settings, alert, now=now)
    except Exception as exc:
        logger.warning(
            "outside_monitoring_alert_failed", code=alert.code, error_type=type(exc).__name__
        )
        sent = False
    if not sent:
        with contextlib.suppress(Exception):
            ledger.put(key, previous)
        return None
    return "alerted" if failing else "recovered"


# --------------------------------------------------------------------------- worker side


@dataclass
class LoopFailureStreak:
    """Open an incident once loops have failed continuously for the outage window.

    Measured on the wall clock from the first failed loop, not by counting loops:
    failed BloFin reads back off, so a count is not a time. Closed on a success.
    """

    settings: Settings
    key: str
    send: SendAlert | None = None
    ledger: IncidentLedger = field(default_factory=MemoryIncidentLedger)

    def observe(self, ok: bool, now: datetime) -> IncidentResult:
        return track_incident(
            self.settings,
            key=self.key,
            failing=not ok,
            now=now,
            ledger=self.ledger,
            send=self.send,
        )


class SuccessStamp:
    """Write ``component``'s last-success time, at most once per ``min_interval_seconds``.

    Thread-safe: the Telegram inbound lane marks from its own thread.
    """

    def __init__(
        self,
        component: str,
        *,
        factory: sessionmaker[Session] | None = None,
        min_interval_seconds: float = 30.0,
    ) -> None:
        self._component = component
        self._factory = factory
        self._min_interval = timedelta(seconds=min_interval_seconds)
        self._written: datetime | None = None
        self._lock = threading.Lock()

    def mark(self, at: datetime | None) -> bool:
        if at is None:
            return False
        with self._lock:
            if self._written is not None and at - self._written < self._min_interval:
                return False
            try:
                publish_runtime_status(
                    self._factory or _session_factory(),
                    RuntimeStatusWrite(
                        component=self._component,
                        worker_id="paper-worker",
                        heartbeat_at=at,
                        activation_state="ok",
                        market_source="success_stamp",
                    ),
                )
            except Exception as exc:
                logger.warning(
                    "outside_monitoring_stamp_unpublished",
                    component=self._component,
                    error_type=type(exc).__name__,
                )
                return False
            self._written = at
            return True


# Demo snapshot outcomes: the BloFin read failed, or it answered (possibly with partial data).
_BLOFIN_FAILED = frozenset({"snapshot_sync_failed", "snapshot_unavailable"})


class BloFinDemoReachability[OutcomeT]:
    """Wrap the demo snapshot cycle: stamp each success, count failed syncs in a row.

    Skipped and backing-off cycles made no BloFin call, so they change nothing.
    """

    def __init__(
        self,
        cycle: Callable[[], OutcomeT],
        *,
        streak: LoopFailureStreak,
        stamp: SuccessStamp,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._cycle = cycle
        self._streak = streak
        self._stamp = stamp
        self._clock = clock or (lambda: datetime.now(UTC))

    def __call__(self) -> OutcomeT:
        try:
            outcome = self._cycle()
        except Exception:
            self._observe(False)
            raise
        status = str(getattr(outcome, "status", ""))
        error = str(getattr(outcome, "error", ""))
        if status == "ok" or error == "snapshot_degraded":
            now = self._clock()
            self._stamp.mark(now)
            self._observe(True, now)
        elif error in _BLOFIN_FAILED:
            self._observe(False)
        return outcome

    def _observe(self, ok: bool, now: datetime | None = None) -> None:
        try:
            self._streak.observe(ok, now or self._clock())
        except Exception as exc:
            logger.warning("outside_monitoring_streak_failed", error_type=type(exc).__name__)


def clear_unused_success_stamps(
    factory: sessionmaker[Session], *, running: Collection[str]
) -> None:
    """At boot: drop stamps of parts this worker does not run, so they are not checked."""

    with factory() as session, session.begin():
        for component in SUCCESS_STAMP_COMPONENTS:
            if component in running:
                continue
            row = session.get(ControlledRuntimeStatusRow, component)
            if row is not None:
                session.delete(row)


# --------------------------------------------------------------------------- API side


def watch_worker_heartbeat_once(
    settings: Settings,
    *,
    now: datetime,
    factory: sessionmaker[Session] | None = None,
    send: SendAlert | None = None,
) -> IncidentResult:
    """One API-side check. Does nothing while the API's own database is unreachable."""

    sessions = factory or _session_factory()
    rows = read_runtime_rows(sessions)
    if rows is None:
        return None
    last = _row_time(rows, PAPER_WORKER_COMPONENT)
    state = freshness(last, now=now, max_age_seconds=settings.deep_health_worker_max_age_seconds)
    return track_incident(
        settings,
        key=WORKER_HEARTBEAT_INCIDENT,
        failing=state != "ok",
        now=now,
        ledger=RuntimeStatusIncidentLedger(sessions),
        send=send,
        failing_since=last,
    )


@dataclass(frozen=True, slots=True)
class RouteHeartbeatPages:
    worker: IncidentResult = None
    exit_monitor: IncidentResult = None


def page_route_heartbeats(
    settings: Settings,
    *,
    now: datetime,
    rows: Mapping[str, object],
    factory: sessionmaker[Session],
    exit_monitor_expected: bool,
    stale_after_seconds: int,
    send: SendAlert | None = None,
) -> RouteHeartbeatPages:
    """``GET /health/paper-worker`` paging of the worker and exit-monitor heartbeats.

    The route reports stale after ``stale_after_seconds`` (90 s), but pages through the
    same incidents as the API watch: once, only after the heartbeat has been silent for
    ``OUTAGE_ALERT_MIN_SECONDS``, and once more when it is fresh again. The worker
    incident is shared with ``watch_worker_heartbeat_once``, so it is never paged twice.
    A disabled exit monitor is not judged. Never raises: a ledger error is logged.
    """

    ledger = RuntimeStatusIncidentLedger(factory)
    plan = [("worker", WORKER_HEARTBEAT_INCIDENT, PAPER_WORKER_COMPONENT)]
    if exit_monitor_expected:
        plan.append(("exit_monitor", EXIT_MONITOR_HEARTBEAT_INCIDENT, PAPER_EXIT_MONITOR_COMPONENT))
    results: dict[str, IncidentResult] = {}
    for name, key, component in plan:
        last = _row_time(rows, component)
        state = freshness(last, now=now, max_age_seconds=stale_after_seconds)
        try:
            results[name] = track_incident(
                settings,
                key=key,
                failing=state != "ok",
                now=now,
                ledger=ledger,
                send=send,
                failing_since=last,
            )
        except Exception as exc:
            logger.warning(
                "outside_monitoring_route_page_failed", incident=key, error_type=type(exc).__name__
            )
    return RouteHeartbeatPages(**results)


async def heartbeat_watch_loop(settings: Settings, interval_seconds: float) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await asyncio.to_thread(watch_worker_heartbeat_once, settings, now=datetime.now(UTC))
        except Exception as exc:
            logger.warning("outside_monitoring_watch_failed", error_type=type(exc).__name__)


def start_heartbeat_watch(settings: Settings) -> asyncio.Task[None] | None:
    """Deployed APIs only: a local API (or a test app) usually runs without a worker."""

    interval = settings.deep_health_alert_interval_seconds
    if interval <= 0 or settings.environment is Environment.LOCAL:
        return None
    return asyncio.create_task(
        heartbeat_watch_loop(settings, float(interval)), name="worker_heartbeat_watch"
    )


async def stop_heartbeat_watch(task: asyncio.Task[None] | None) -> None:
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task

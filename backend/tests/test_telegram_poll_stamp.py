"""``telegram_poll_ok`` on the production path: the armed paper worker running Telegram polling.

The worker is built by ``build_paper_worker_supervisor`` and drives a real
``TelegramPaperRuntime`` (projection posture, with and without the long-poll inbound
lane). Only the activation controller is faked: its ``poll_once`` stands in for one
getUpdates call. SQLite in memory stands in for Postgres. No network.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.telegram_activation.contracts import PollResult
from app.telegram_activation.errors import TelegramActivationError
from app.telegram_activation.runtime import TelegramPaperRuntime
from app.telegram_security.clock import SystemClock
from app.services import outside_monitoring as om
from app.workers.paper_worker import PaperWorkerSupervisor, build_paper_worker_supervisor
from app.workers.watcher_activation import ActivationDecision
from tests.test_disarmed_render_worker_boot import _ARMED_TELEGRAM, _CONTRACT, _PRESENT_SECRETS
from tests.test_outside_monitoring import _beat, _factory

LANE = {"telegram_trade_instructions_enabled": True, "telegram_long_poll_seconds": 1}


class _Controller:
    """Projection controller stand-in. ``poll_once`` is one getUpdates call."""

    def __init__(self, *, poll_fails: bool = False, later_step_fails: bool = False) -> None:
        self.recipient_organization_id = uuid4()
        self.polls = 0
        self._poll_fails = poll_fails
        self._later_step_fails = later_step_fails

    def poll_once(self, *, limit: int = 20, gate: object = None) -> PollResult:
        del limit, gate
        self.polls += 1
        if self._poll_fails:
            raise TelegramActivationError("getUpdates failed.", reason="transport_failure")
        time.sleep(0.01)  # a real (empty) long poll holds the connection
        return PollResult()  # nothing new: an empty poll that answered

    def deliver(self, *, limit: int = 10) -> list[object]:
        del limit
        return []

    def sweep_trade_instructions(self) -> None:
        return None

    def preflight(self) -> object:
        # Read by the runtime's status publish, after the poll of this cycle.
        if self._later_step_fails:
            raise RuntimeError("outbox read failed")

        class _Report:
            outbox = None

        return _Report()


class _Session:
    class runtime:  # noqa: N801 - a watcher runtime stand-in, never scanned here
        @staticmethod
        def run_cycle() -> object:
            raise AssertionError("the watcher is not exercised")

        @staticmethod
        def stop() -> None:
            return None

    def close(self) -> None:
        return None


@pytest.fixture
def factory() -> sessionmaker[Session]:
    return _factory()


def _settings(**extra: object) -> Settings:
    return Settings(
        **{  # type: ignore[arg-type]
            **_CONTRACT,
            **_PRESENT_SECRETS,
            **_ARMED_TELEGRAM,
            "telegram_bot_token": "123456:test-token",
            **extra,
        }
    )


@pytest.fixture
def worker(
    monkeypatch: pytest.MonkeyPatch, factory: sessionmaker[Session]
) -> Iterator[Any]:
    built: list[tuple[PaperWorkerSupervisor, TelegramPaperRuntime]] = []

    def build(settings: Settings, controller: _Controller) -> PaperWorkerSupervisor:
        def runtime(telegram_settings: Settings, session_factory: Any, **_: object) -> Any:
            made = TelegramPaperRuntime(
                settings=telegram_settings,
                session_factory=session_factory,
                clock=SystemClock(),
                worker_id=f"telegram-paper:{uuid4().hex[:16]}",
                posture="projection",
                controller=controller,  # type: ignore[arg-type]
            )
            runtimes.append(made)
            return made

        runtimes: list[TelegramPaperRuntime] = []
        monkeypatch.setattr("app.db.session.get_session_factory", lambda: factory)
        monkeypatch.setattr(
            "app.workers.watcher_activation.run_staging_activation",
            lambda *_a, **_k: ActivationDecision(
                allowed=True, reason_codes=("cleared",), primary_reason="cleared", phase="preflight"
            ),
        )
        monkeypatch.setattr(
            "app.workers.watcher_activation.open_staging_watcher_session",
            lambda *_a, **_k: _Session(),
        )
        monkeypatch.setattr("app.telegram_activation.runtime.build_telegram_runtime", runtime)
        supervisor = build_paper_worker_supervisor(settings)
        built.append((supervisor, runtimes[0]))
        return supervisor

    yield build
    for supervisor, runtime in built:
        runtime.stop()
        supervisor.close()


def _telegram_cycle(supervisor: PaperWorkerSupervisor) -> None:
    """One Telegram cycle as the supervisor runs it (errors are the supervisor's to count)."""

    try:
        supervisor._telegram.cycle()
    except Exception:  # noqa: BLE001 - the supervisor records it as a failed cycle
        pass


def _stamp(factory: sessionmaker[Session]) -> datetime | None:
    rows = om.read_runtime_rows(factory)
    assert rows is not None
    row = rows.get(om.TELEGRAM_POLL_OK_COMPONENT)
    return None if row is None else row.heartbeat_at


def _wait_for_polls(controller: _Controller, count: int) -> None:
    deadline = time.monotonic() + 5.0
    while controller.polls < count and time.monotonic() < deadline:
        time.sleep(0.01)
    assert controller.polls >= count


@pytest.mark.parametrize("extra", [LANE, {}], ids=["inbound_lane", "cycle_poll"])
def test_an_empty_poll_that_answered_is_stamped_even_if_the_cycle_then_fails(
    worker: Any, factory: sessionmaker[Session], extra: dict[str, object]
) -> None:
    """Production, 17 Dec: the ``telegram`` row's heartbeat is fresh (the lease is renewed
    at the start of every cycle) but no ``telegram_poll_ok`` row was ever written. The
    stamp was written only after ``run_cycle`` returned, so any later step of the cycle
    failing dropped it, and an inbound-lane poll was only seen by the next cycle."""

    controller = _Controller(later_step_fails=True)
    supervisor = worker(_settings(**extra), controller)
    before = datetime.now(UTC)
    _telegram_cycle(supervisor)
    _wait_for_polls(controller, 1)
    deadline = time.monotonic() + 5.0
    while _stamp(factory) is None and time.monotonic() < deadline:
        time.sleep(0.01)
    stamped = _stamp(factory)
    assert stamped is not None
    assert stamped.replace(tzinfo=UTC) >= before


@pytest.mark.parametrize("poll_fails", [False, True], ids=["poll_ok", "poll_fails"])
@pytest.mark.parametrize("extra", [LANE, {}], ids=["inbound_lane", "cycle_poll"])
def test_a_successful_empty_poll_stamps_and_a_failing_poll_does_not(
    worker: Any, factory: sessionmaker[Session], extra: dict[str, object], poll_fails: bool
) -> None:
    controller = _Controller(poll_fails=poll_fails)
    supervisor = worker(_settings(**extra), controller)
    _telegram_cycle(supervisor)
    _wait_for_polls(controller, 1)
    _telegram_cycle(supervisor)
    deadline = time.monotonic() + (1.0 if poll_fails else 5.0)
    while _stamp(factory) is None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert (_stamp(factory) is None) is poll_fails


def test_boot_cleanup_keeps_the_telegram_stamp_when_polling_runs(
    worker: Any, factory: sessionmaker[Session]
) -> None:
    earlier = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    _beat(factory, om.TELEGRAM_POLL_OK_COMPONENT, earlier)
    _beat(factory, om.BLOFIN_DEMO_OK_COMPONENT, earlier)
    worker(_settings(), _Controller())  # boots: cleanup runs, no cycle yet
    rows = om.read_runtime_rows(factory)
    assert rows is not None
    assert om.TELEGRAM_POLL_OK_COMPONENT in rows
    assert om.BLOFIN_DEMO_OK_COMPONENT not in rows  # demo snapshot sync is off here

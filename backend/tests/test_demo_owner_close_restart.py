"""Owner "Close now": the 5-minute stuck limit survives a worker restart.

"Stuck since" is read from the request's stored audit events (``demo_close_stuck``), not
from process memory. A restart is simulated by building a new governed loop (new process
state) over the same database, the same simulated venue and the same exit record. The
safety properties hold across the restart: stop management keeps running, a close is never
larger than what is held, at most one close is sent per step, and ids are never reused.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from app.db.models import AuditLog, ExecutionCommand
from app.schemas.common import AuditEventType
from app.services import governed_blofin_demo as loop_module
from app.services.demo_close_requests import demo_close_state
from app.services.partial_exits.demo import GovernedDemoPartialExitManager
from tests.test_demo_close_requests_api import BASE, NOW, _seed_trade, env  # noqa: F401
from tests.test_demo_owner_close import CloseVenue
from tests.test_guest_demo import SOFIEN_ORG, Env
from tests.test_partial_exit_demo import MemoryStore
from tests.test_partial_exit_demo_wiring import _demo_settings, _ladder_inputs, _loop

D = Decimal
LIMIT = loop_module.OWNER_CLOSE_STUCK_AFTER


class Worker:
    """The paper worker for one trade. ``restart()`` drops everything held in memory."""

    def __init__(
        self, world: Env, monkeypatch: pytest.MonkeyPatch, venue: CloseVenue, **settings: Any
    ) -> None:
        self.env, self.venue, self.store = world, venue, MemoryStore()
        self.settings = _demo_settings(True).model_copy(update=settings)
        self.command_id = _seed_trade(world)
        self.now = NOW
        self.pages: list[str] = []
        monkeypatch.setattr(
            "app.services.governed_blofin_demo._alert_ladder_problem",
            lambda settings, session, command, plan, problem: self.pages.append(problem),
        )
        headers = world.sofien_headers()
        requested = world.client.post(f"{BASE}/{self.command_id}/close", headers=headers)
        assert requested.status_code == 200, requested.text
        self.restart()

    def restart(self) -> None:
        loop_module._MISMATCH_SINCE.clear()
        self.loop, _ = _loop(self.settings, self.venue)
        self.loop._demo_ladder_store = lambda session, command, terms: self.store
        self.loop._clock = SimpleNamespace(now=lambda: self.now)

    def step(self, at: datetime) -> str:
        self.now = at
        plan, _command, evidence = _ladder_inputs()
        with self.env.factory() as session:
            command = session.get(ExecutionCommand, self.command_id)
            assert command is not None
            result = self.loop._manage_demo_ladder(session, command, plan, evidence)
            session.commit()
        return str(result)

    def events(self) -> list[tuple[str, str | None]]:
        with self.env.factory() as session:
            rows = session.execute(
                select(AuditLog.action, AuditLog.redacted_metadata)
                .where(AuditLog.resource_id == str(self.command_id))
                .order_by(AuditLog.created_at, AuditLog.id)
            ).all()
        return sorted(
            (AuditEventType(action).value, meta.get("state") or meta.get("reason"))
            for action, meta in rows
        )

    def count(self, event: str) -> int:
        return sum(1 for name, _ in self.events() if name == event)

    def state(self) -> Any:
        with self.env.factory() as session:
            return demo_close_state(session, organization_id=SOFIEN_ORG, command_id=self.command_id)

    def client(self, leg: str, attempt: int = 0) -> str:
        return GovernedDemoPartialExitManager.close_client_id(self.command_id, leg, attempt)

    def owner_closes(self) -> list[tuple[str, str, D]]:
        prefix = GovernedDemoPartialExitManager.client_prefix(self.command_id) + "cn"
        return [order for order in self.venue.placed if order[0].startswith(prefix)]


def test_a_restart_does_not_reset_the_stuck_limit(
    env: Env,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = Worker(env, monkeypatch, CloseVenue(mark=D("105"), position=D("0.400")))

    worker.step(NOW)
    assert worker.state().stuck_since == NOW
    assert ("demo_close_stuck", "started") in worker.events()

    worker.restart()
    worker.step(NOW + LIMIT - timedelta(seconds=1))
    state = worker.state()
    assert (state.status, state.stuck_since) == ("requested", NOW)  # not reset, not refused
    assert worker.count("demo_close_stuck") == 1  # recorded once, not once per process

    worker.restart()
    worker.step(NOW + LIMIT)
    state = worker.state()
    assert (state.status, state.reason) == ("refused", "venue_position_mismatch")
    assert worker.pages.count("owner_close_refused") == 1

    worker.restart()
    worker.step(NOW + LIMIT * 2)
    assert worker.count("demo_close_refused") == 1 and worker.count("demo_close_stuck") == 1
    assert worker.pages.count("owner_close_refused") == 1
    assert worker.owner_closes() == []  # no close was ever sent against a differing position
    assert not hasattr(loop_module, "_OWNER_STUCK_SINCE")


def test_without_a_restart_the_limit_is_the_same(
    env: Env,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = Worker(env, monkeypatch, CloseVenue(mark=D("105"), position=D("0.400")))
    worker.step(NOW)
    worker.step(NOW + LIMIT - timedelta(seconds=1))
    assert worker.state().status == "requested"
    worker.step(NOW + LIMIT)
    assert worker.state().status == "refused"


def test_an_uncancellable_target_is_refused_after_the_limit_across_a_restart(
    env: Env,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    venue = CloseVenue(mark=D("105"))
    worker = Worker(env, monkeypatch, venue, governed_demo_ladder_resting_targets=True)
    with env.factory() as session:  # the trade had resting targets before the request
        command = session.get(ExecutionCommand, worker.command_id)
        plan, _c, evidence = _ladder_inputs()
        worker.loop._demo_close = lambda session, command: demo_close_state(
            session, organization_id=uuid.uuid4(), command_id=command.id
        )
        worker.loop._manage_demo_ladder(session, command, plan, evidence)
    worker.restart()
    resting = [o.order_id for o in venue.orders.values() if o.state == "live"]
    assert len(resting) == 4
    venue.fail_cancel = True

    worker.step(NOW)
    assert worker.state().stuck_since == NOW
    worker.restart()
    worker.step(NOW + LIMIT)

    state = worker.state()
    assert (state.status, state.reason) == ("refused", "targets_not_cancelled")
    # Target management never stopped: the targets still rest, and no close went out.
    assert [o.order_id for o in venue.orders.values() if o.state == "live"] == resting
    assert worker.owner_closes() == []


def test_a_cleared_spell_does_not_shorten_the_next_one_after_a_restart(
    env: Env,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    venue = CloseVenue(mark=D("105"), position=D("0.400"), defer=True)
    worker = Worker(env, monkeypatch, venue)
    worker.step(NOW)  # stuck: the position differs
    assert worker.state().stuck_since == NOW

    venue.position = D("1.000")  # it matches again: the spell ends and ONE close goes out
    worker.restart()
    worker.step(NOW + timedelta(minutes=1))
    state = worker.state()
    assert (state.status, state.stuck_since, state.attempts) == ("sent", None, 1)
    assert ("demo_close_stuck", "cleared") in worker.events()
    assert worker.owner_closes() == [(worker.client("c"), "sell", D("1.000"))]

    # The close is live (not filled). After a restart no second close is sent.
    worker.restart()
    assert worker.step(NOW + timedelta(minutes=2)) == "demo_ladder_held_close_in_flight"
    assert len(worker.owner_closes()) == 1

    # BloFin drops that order unfilled and the position differs again, long after the
    # first spell began: the new spell starts now, so the request is not refused at once.
    order_id = next(iter(venue.orders))
    venue.orders[order_id] = replace(venue.orders[order_id], state="canceled")
    venue.position = D("0.400")
    later = NOW + LIMIT * 4
    worker.restart()
    worker.step(later)
    state = worker.state()
    assert (state.status, state.stuck_since) == ("sent", later)
    worker.restart()
    worker.step(later + LIMIT - timedelta(seconds=1))
    assert worker.state().status == "sent"

    # It matches again: the next close uses a new id (cn1), sized to what is held.
    venue.position = D("1.000")
    worker.restart()
    worker.step(later + LIMIT)
    assert worker.owner_closes() == [
        (worker.client("c"), "sell", D("1.000")),
        (worker.client("c", 1), "sell", D("1.000")),
    ]
    assert worker.state().attempts == 2
    assert worker.count("demo_close_refused") == 0


def test_the_stop_still_closes_while_the_request_is_stuck_across_a_restart(
    env: Env,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    venue = CloseVenue(mark=D("105"), position=D("0.400"))
    worker = Worker(env, monkeypatch, venue)
    worker.step(NOW)
    assert venue.placed == []

    venue.mark = D("94")  # the stop is crossed while the owner close cannot be sent
    worker.restart()
    worker.step(NOW + timedelta(minutes=2))

    # One close this step: the stop close, for what BloFin holds and no more.
    assert venue.placed == [(worker.client("x"), "sell", D("0.400"))]
    assert worker.owner_closes() == []
    assert worker.state().stuck_since == NOW  # the spell is still the same one


def test_a_flapping_position_is_refused_after_three_spells(
    env: Env,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Differ, match (a close goes out and BloFin drops it), differ again ... never five
    minutes in one spell. The fourth spell refuses the request: bounded rows, one page."""

    venue = CloseVenue(mark=D("105"), position=D("0.400"), defer=True)
    worker = Worker(env, monkeypatch, venue)
    at = NOW
    for spell in range(loop_module.MAX_OWNER_CLOSE_STUCK_SPELLS):
        venue.position = D("0.400")
        worker.restart()
        worker.step(at)
        assert worker.state().stuck_since == at and worker.state().stuck_spells == spell + 1
        venue.position = D("1.000")
        worker.step(at + timedelta(minutes=1))  # sent: the spell ends
        assert worker.state().stuck_since is None
        for order_id, order in list(venue.orders.items()):
            venue.orders[order_id] = replace(order, state="canceled")
        at += timedelta(minutes=2)
    assert worker.count("demo_close_stuck") == 6 and worker.count("demo_close_refused") == 0

    venue.position = D("0.400")
    worker.restart()
    worker.step(at)
    state = worker.state()
    assert (state.status, state.reason) == ("refused", "owner_close_stuck_repeatedly")
    worker.step(at + timedelta(minutes=1))
    assert worker.count("demo_close_stuck") == 6 and worker.count("demo_close_refused") == 1
    assert worker.pages.count("owner_close_refused") == 1
    # Three closes in all, one per step, each a new id, each for what was held.
    assert worker.owner_closes() == [(worker.client("c", n), "sell", D("1.000")) for n in range(3)]


def test_a_step_that_sends_nothing_keeps_the_spell_and_writes_no_row(
    env: Env,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    venue = CloseVenue(mark=D("94"), position=D("0.400"), defer=True)
    worker = Worker(env, monkeypatch, venue)
    worker.step(NOW)  # mismatch, and the crossed stop sends its own close (still live)
    assert venue.placed == [(worker.client("x"), "sell", D("0.400"))]
    before = worker.events()

    for minutes in (1, 2, 3):  # the stop close is in flight: the owner close does nothing
        worker.restart()
        assert worker.step(NOW + timedelta(minutes=minutes)) == "demo_ladder_held_close_in_flight"
    assert worker.events() == before  # no "cleared", no new "started"
    assert worker.state().stuck_since == NOW and len(venue.placed) == 1

    # The stop close is dropped unfilled and the position still differs: same spell,
    # so the limit is reached five minutes after it began.
    order_id = next(iter(venue.orders))
    venue.orders[order_id] = replace(venue.orders[order_id], state="canceled")
    venue.mark = D("105")
    worker.restart()
    worker.step(NOW + LIMIT)
    assert (worker.state().status, worker.state().reason) == (
        "refused",
        "venue_position_mismatch",
    )

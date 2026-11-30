"""Audit H-4: dead trade records must not starve a live demo position of its reconcile slot."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import inspect, select

from app.db.models import (
    ExecutionCommand,
    ExecutionProjection,
    ExecutionReceipt,
    TradePlanRevision,
    VenueSubmitEffect,
)
from app.schemas.execution_protocol import ExecutionReceiptState, VenueSubmitEffectState
from app.services import safety_alerts
from app.services.governed_blofin_demo import RECONCILE_WINDOW, GovernedBloFinDemoLoop
from app.services.venue_submit_dispatcher import VENUE_ABSENCE_MARGIN
from app.signal_fusion.memory import FrozenClock
from tests.support.phase5_market import EVALUATED_AT
from tests.support.postgres_persistence import requires_postgres
from tests.test_governed_demo_lifecycle import open_world

pytestmark = requires_postgres


def _copy(row, **update):
    values = {c.key: getattr(row, c.key) for c in inspect(type(row)).column_attrs}
    values.pop("id", None)
    values.update(update)
    return type(row)(**values)


def _add_dead(session, live_id, state, count):
    """Clone the live command's plan binding into dead commands in the given effect state."""
    live = session.get(ExecutionCommand, live_id)
    receipt = session.scalar(select(ExecutionReceipt).where(ExecutionReceipt.command_id == live_id))
    projection = session.scalar(
        select(ExecutionProjection).where(ExecutionProjection.receipt_id == receipt.id)
    )
    base = session.scalar(select(VenueSubmitEffect).where(VenueSubmitEffect.command_id == live_id))
    ids = []
    for index in range(count):
        command = _copy(
            live,
            opaque_idempotency_key=uuid4().hex,
            created_at=live.created_at - timedelta(hours=1, seconds=index),
        )
        session.add(command)
        session.flush()
        new_receipt = _copy(receipt, command_id=command.id)
        session.add(new_receipt)
        session.flush()
        session.add(
            _copy(
                projection,
                receipt_id=new_receipt.id,
                state=ExecutionReceiptState.RECONCILIATION_REQUIRED
                if state is VenueSubmitEffectState.SEND_AMBIGUOUS
                else projection.state,
                filled_quantity=0,
                weighted_price=None,
            )
        )
        session.add(
            _copy(
                base,
                command_id=command.id,
                receipt_id=new_receipt.id,
                client_order_id="dead-" + uuid4().hex,
                state=state,
                dispatch_authorized_at=None,
                dispatch_safety_epoch=None,
                dispatch_fencing_token=None,
                dispatch_attempt=None,
                uncertainty=state is VenueSubmitEffectState.SEND_AMBIGUOUS,
                reconciliation_disposition="AMBIGUOUS"
                if state is VenueSubmitEffectState.SEND_AMBIGUOUS
                else None,
            )
        )
        ids.append(command.id)
    session.commit()
    return ids


def _late_loop(world, *, absent: bool | None = None):
    plan_end = None
    with world.factory() as session:
        plan_end = session.scalar(select(TradePlanRevision.valid_until))
    now = plan_end + VENUE_ABSENCE_MARGIN + timedelta(minutes=1)
    loop = GovernedBloFinDemoLoop(
        world.loop._runtime, world.settings, FrozenClock(now), provider=world.provider
    )
    return loop


def _ids(loop, session):
    seen = []
    original = loop.reconcile_command
    loop.reconcile_command = lambda _s, *, command_id: seen.append(command_id) or "seen"
    try:
        loop.reconcile_pending(session)
    finally:
        loop.reconcile_command = original
    return seen


def test_dead_commands_never_starve_a_live_position(monkeypatch):
    world = open_world(monkeypatch)
    with world.factory() as session:
        _add_dead(
            session, world.command_id, VenueSubmitEffectState.SEND_AMBIGUOUS, RECONCILE_WINDOW + 3
        )
        _add_dead(session, world.command_id, VenueSubmitEffectState.CREATED, 2)
        seen = _ids(world.loop, session)
    assert len(seen) == RECONCILE_WINDOW
    assert seen[0] == world.command_id  # live position first, though it is the newest


def test_window_full_pages_once(monkeypatch):
    world = open_world(monkeypatch)
    pages = []
    monkeypatch.setattr(safety_alerts, "telegram_safety_configured", lambda _s: True)

    class _Provider:
        def __init__(self, _settings):
            pass

        def deliver(self, payload, **_):
            pages.append(payload)
            return SimpleNamespace(success=True)

    monkeypatch.setattr(safety_alerts, "TelegramAlertDeliveryProvider", _Provider)
    monkeypatch.setattr(
        safety_alerts,
        "_submit_background",
        lambda settings, alert, *a, **k: safety_alerts.deliver_safety_alert(settings, alert),
    )
    safety_alerts.reset_safety_alert_dedup()
    with world.factory() as session:
        _add_dead(
            session, world.command_id, VenueSubmitEffectState.SEND_AMBIGUOUS, RECONCILE_WINDOW + 3
        )
        for _ in range(3):
            _ids(world.loop, session)
    assert [p.alert_type for p in pages] == ["demo_reconcile_window_full"]


def test_dead_created_command_is_retired_through_the_state_machine(monkeypatch):
    world = open_world(monkeypatch)
    with world.factory() as session:
        (dead,) = _add_dead(session, world.command_id, VenueSubmitEffectState.CREATED, 1)
        # Inside the send window it may still dispatch: kept.
        assert world.loop.reconcile_command(session, command_id=dead) == "demo_not_sent"
        loop = _late_loop(world)
        assert loop.reconcile_command(session, command_id=dead) == "demo_orphan_retired"
        effect = session.scalar(
            select(VenueSubmitEffect).where(VenueSubmitEffect.command_id == dead)
        )
        assert effect.state is VenueSubmitEffectState.PROVEN_UNSENT
        assert dead not in _ids(loop, session)  # out of the window for good


def test_dispatch_authorized_created_command_is_never_retired(monkeypatch):
    world = open_world(monkeypatch)
    with world.factory() as session:
        (dead,) = _add_dead(session, world.command_id, VenueSubmitEffectState.LEASED, 1)
        effect = session.scalar(
            select(VenueSubmitEffect).where(VenueSubmitEffect.command_id == dead)
        )
        effect.dispatch_authorized_at = EVALUATED_AT
        session.commit()
        assert _late_loop(world).reconcile_command(session, command_id=dead) == "demo_not_sent"
        session.refresh(effect)
        assert effect.state is VenueSubmitEffectState.LEASED


class _AbsentClient:
    def __init__(self, order_rows):
        self.order_rows = order_rows

    def request(self, method, path, params=None, signed=False, **_):
        name = path.rsplit("/", 1)[-1]
        if name == "order-detail":
            return self.order_rows
        return []  # pending and history empty


def _ambiguous_retire(monkeypatch, *, venue_rows, early=False):
    world = open_world(monkeypatch)
    monkeypatch.setattr(
        "app.providers.exchange.governed_blofin.GovernedBloFinDemoProvider.reconcile",
        lambda self, **_: None,  # order lookup finds nothing (evidence is None)
    )
    world.provider._client = _AbsentClient(venue_rows)
    with world.factory() as session:
        (dead,) = _add_dead(session, world.command_id, VenueSubmitEffectState.SEND_AMBIGUOUS, 1)
        loop = world.loop if early else _late_loop(world)
        result = loop.reconcile_command(session, command_id=dead)
        effect = session.scalar(
            select(VenueSubmitEffect).where(VenueSubmitEffect.command_id == dead)
        )
        return result, effect.state


def test_ambiguous_command_with_no_order_on_blofin_is_retired(monkeypatch):
    result, state = _ambiguous_retire(monkeypatch, venue_rows=[])
    assert result == "demo_venue_absent_retired"
    assert state is VenueSubmitEffectState.PROVEN_UNSENT


def test_ambiguous_command_that_may_have_a_venue_order_is_kept(monkeypatch):
    # BloFin still shows something for the client id: keep it.
    result, state = _ambiguous_retire(monkeypatch, venue_rows=[{"clientOrderId": "x"}])
    assert result == "demo_ambiguous_operator_hold"
    assert state is VenueSubmitEffectState.SEND_AMBIGUOUS


def test_ambiguous_command_inside_the_send_window_is_kept(monkeypatch):
    result, state = _ambiguous_retire(monkeypatch, venue_rows=[], early=True)
    assert result == "demo_ambiguous_operator_hold"
    assert state is VenueSubmitEffectState.SEND_AMBIGUOUS


def test_ambiguous_command_is_kept_when_blofin_cannot_be_read(monkeypatch):
    world = open_world(monkeypatch)
    monkeypatch.setattr(
        "app.providers.exchange.governed_blofin.GovernedBloFinDemoProvider.reconcile",
        lambda self, **_: None,
    )

    class Broken:
        def request(self, *a, **k):
            raise RuntimeError("venue down")

    world.provider._client = Broken()
    with world.factory() as session:
        (dead,) = _add_dead(session, world.command_id, VenueSubmitEffectState.SEND_AMBIGUOUS, 1)
        assert (
            _late_loop(world).reconcile_command(session, command_id=dead)
            == "demo_ambiguous_operator_hold"
        )

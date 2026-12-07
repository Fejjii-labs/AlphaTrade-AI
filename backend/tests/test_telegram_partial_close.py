"""Owner partial close from Telegram: the request, its checks and what the app shows.

Against the SQLite app database with seeded governed demo ladder trades (entry 100, long,
size 1, lot 0.001, targets 30/20/20/10 % and a 20 % runner). No venue and no Telegram: the
price is a fake and the reply a list. The ladder step's side is in
``test_owner_partial_close.py``.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.errors import ValidationAppError
from app.db.models import AuditLog, TradePlanRevision
from app.db.position_exit_events import PositionExitEventRow
from app.schemas.common import AuditEventType
from app.security.tenant import TenantContext
from app.services.dashboard import open_positions as positions_module
from app.services.demo_close_requests import demo_close_state
from app.services.demo_ladder_telegram import partial_close_text
from app.services.demo_owner_requests import (
    ladder_partial_terms,
    open_partial_closes,
    partial_close_records,
    record_partial_answer,
    record_partial_cancelled,
    request_partial_close,
)
from app.services.partial_exits.demo import OWNER_PARTIAL_REASON
from app.services.partial_exits.demo_wiring import PositionExitDemoStore
from app.services.partial_exits.position import ExitFill, rebuild_position_state
from app.telegram_trade_control.handler import run_intent
from app.telegram_trade_control.intents import CloseTradeArgs
from tests.test_demo_close_requests_api import ACCOUNT
from tests.test_guest_demo import SOFIEN_ORG, SOFIEN_USER, Env, _make_env
from tests.test_partial_exit_demo import COMMAND, ORG, T0, _terms
from tests.test_telegram_trade_control import World, _actions, _manual, _seed

D = Decimal


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    for target in (
        "app.services.partial_exits.flags.partial_exits_enabled",
        "app.services.dashboard.open_positions.partial_exits_enabled",
    ):
        monkeypatch.setattr(target, lambda settings, venue: True)

    def no_feed(self: object, symbol: str) -> None:
        raise ValidationAppError("not followed")

    monkeypatch.setattr(positions_module.PersistedMarketMonitorReader, "view", no_feed)
    yield from _make_env(
        governed_blofin_demo_organization_id=str(SOFIEN_ORG),
        governed_blofin_demo_user_id=str(SOFIEN_USER),
        governed_blofin_demo_account_id=str(ACCOUNT),
        telegram_trade_control_enabled=True,
    )


PARTIAL = AuditEventType.DEMO_PARTIAL_CLOSE_REQUESTED


def _command(env: Env, command_id: uuid.UUID) -> Any:
    from app.db.models import ExecutionCommand

    with env.factory() as session:
        command = session.get(ExecutionCommand, command_id)
        assert command is not None
        session.expunge(command)
        return command


def _set_rules(env: Env, **rules: str) -> None:
    """Plans are immutable through the ORM; a fixture edit goes in with a Core update."""

    with env.factory() as session:
        table = TradePlanRevision.__table__
        for plan_id, payload in session.execute(
            select(TradePlanRevision.id, TradePlanRevision.semantic_payload)
        ).all():
            payload = dict(payload)
            payload["instrument_rules"] = {**payload["instrument_rules"], **rules}
            session.execute(
                table.update().where(table.c.id == plan_id).values(semantic_payload=payload)
            )
        session.commit()


def _add_exit(env: Env, command_id: uuid.UUID, key: str, minutes: int, **fields: Any) -> None:
    with env.factory() as session:
        session.execute(text("PRAGMA foreign_keys=OFF"))
        session.add(
            PositionExitEventRow(
                organization_id=SOFIEN_ORG,
                execution_lifecycle_id=command_id,
                venue="BLOFIN_DEMO",
                event_key=key,
                occurred_at=datetime.now(UTC) - timedelta(minutes=minutes),
                **fields,
            )
        )
        session.commit()


# --------------------------------------------------------------------------- the request


def test_close_half_records_one_request_and_says_what_will_happen(env: Env) -> None:
    command = _seed(env)
    reply = World(env).say("close half ETH")
    assert reply.startswith("OK: closing 0.5 ETH (half of your ETH long) at market, leaving 0.5.")
    assert "resizes your take-profits to what's left" in reply
    assert "Your stop stays where it is and covers all of it" in reply
    assert _actions(env, command) == [str(PARTIAL)]
    with env.factory() as session:
        (open_one,) = open_partial_closes(session, organization_id=SOFIEN_ORG, command_id=command)
        assert open_one.sequence == 1 and open_one.fraction == D("0.5")
        # Nothing here can close the trade whole.
        assert not demo_close_state(session, organization_id=SOFIEN_ORG, command_id=command).open


@pytest.mark.parametrize(
    ("text_", "fraction", "closing"),
    [
        ("close 25% eth", D("0.25"), "0.25"),
        ("close 30% of ETH", D("0.3"), "0.3"),
        ("close 99.9% of ETH", D("0.999"), "0.999"),
    ],
)
def test_a_percent_is_a_share_of_what_is_open(
    env: Env, text_: str, fraction: D, closing: str
) -> None:
    command = _seed(env)
    reply = World(env).say(text_)
    assert f"closing {closing} ETH" in reply
    with env.factory() as session:
        assert (
            open_partial_closes(session, organization_id=SOFIEN_ORG, command_id=command)[0].fraction
            == fraction
        )


def test_a_third_is_rounded_down_to_the_lot_and_says_so(env: Env) -> None:
    command = _seed(env)
    world = World(env)
    reply = run_intent(
        world.service,
        "close_trade",
        CloseTradeArgs(coin="ETH", fraction=D(1) / D(3)),
        source_key="telegram:bot:1",
    )
    assert (
        "closing 0.333 ETH (a third of your ETH long, rounded down to BloFin's step)" in reply.text
    )
    assert "leaving 0.667" in reply.text and reply.outcome == "close_part_requested"
    assert _actions(env, command) == [str(PARTIAL)]


def test_the_share_is_of_what_is_open_now_not_of_the_original_size(env: Env) -> None:
    command = _seed(env)
    _add_exit(
        env,
        command,
        "demo:o:t1",
        5,
        event_kind="fill",
        fill_kind="target",
        leg_order=1,
        quantity=D("0.300"),
        price=D("110"),
    )
    reply = World(env).say("close half ETH")
    assert "closing 0.35 ETH" in reply and "leaving 0.35" in reply


@pytest.mark.parametrize(
    ("rules", "text_", "why"),
    [
        # Five percent of 1 at a tenth-coin step rounds to nothing.
        (
            {"lot_size": "0.1", "minimum_quantity": "0.1"},
            "close 5% ETH",
            "less than BloFin's smallest step",
        ),
        # A whole step, but under the smallest order.
        (
            {"lot_size": "0.1", "minimum_quantity": "0.5"},
            "close 30% of ETH",
            "under BloFin's smallest order",
        ),
        # What is left would be under the smallest position.
        (
            {"lot_size": "0.1", "minimum_quantity": "0.5"},
            "close 70% of ETH",
            "less than BloFin's smallest position",
        ),
    ],
)
def test_a_share_that_is_too_small_or_leaves_too_little_is_refused_and_close_all_is_offered(
    env: Env, rules: dict[str, str], text_: str, why: str
) -> None:
    command = _seed(env)
    _set_rules(env, **rules)
    reply = World(env).say(text_)
    assert reply.startswith("I can't close") and why in reply
    assert "Nothing was changed" in reply and "Say 'close ETH now' to close all of it." in reply
    assert _actions(env, command) == []


def test_a_retried_message_records_nothing_twice(env: Env) -> None:
    command = _seed(env)
    world = World(env)
    world.say("close half ETH", update_id=7)
    again = world.say("close half ETH", update_id=7)  # the same Telegram update re-delivered
    assert again.startswith("Already closing part of ETH long")
    assert _actions(env, command).count(str(PARTIAL)) == 1


def test_a_second_request_waits_until_the_first_is_answered(env: Env) -> None:
    command = _seed(env)
    world = World(env)
    world.say("close half ETH", update_id=1)
    second = world.say("close 25% ETH", update_id=2)
    assert second.startswith("I'm already closing part of ETH long")
    assert _actions(env, command).count(str(PARTIAL)) == 1
    with env.factory() as session:
        record = _command(env, command)
        assert record_partial_answer(
            session, command=record, sequence=1, kind="done", quantity=D("0.5"), price=D("105")
        )
        session.commit()
    third = world.say("close 25% ETH", update_id=3)
    assert third.startswith("OK: closing")
    assert _actions(env, command).count(str(PARTIAL)) == 3  # two requests + one answer


def test_part_of_a_trade_that_is_being_closed_whole_is_refused(env: Env) -> None:
    command = _seed(env)
    world = World(env)
    world.say("close ETH now", update_id=1)
    reply = world.say("close half ETH", update_id=2)
    assert "already being closed" in reply
    assert PARTIAL not in _actions(env, command)


def test_a_manual_trade_stays_read_only_for_a_part_close(env: Env) -> None:
    _manual(env)
    reply = World(env).say("close half SOL")
    assert "your own manual trade on BloFin" in reply and "close or move it on BloFin" in reply


def test_two_open_trades_on_the_coin_are_never_guessed(env: Env) -> None:
    first, second = _seed(env), _seed(env)
    reply = World(env).say("close half ETH")
    assert "won't guess which one" in reply
    assert _actions(env, first) == [] and _actions(env, second) == []


def test_the_flag_off_records_nothing(env: Env) -> None:
    command = _seed(env)
    reply = World(env, telegram_trade_control_enabled=False).say("close half ETH")
    assert "isn't switched on" in reply and _actions(env, command) == []


def test_part_of_all_trades_is_not_a_thing() -> None:
    with pytest.raises(ValueError):
        CloseTradeArgs(all_trades=True, fraction=D("0.5"))


# --------------------------------------------------------------------------- the record


def test_the_request_the_answers_and_the_cancelled_targets_are_audit_events(env: Env) -> None:
    command_id = _seed(env)
    command = _command(env, command_id)
    with env.factory() as session:
        sequence, new = request_partial_close(
            session, command=command, user_id=SOFIEN_USER, fraction=D("0.5"), source_key="k1"
        )
        assert (sequence, new) == (1, True)
        assert request_partial_close(
            session, command=command, user_id=SOFIEN_USER, fraction=D("0.5"), source_key="k1"
        ) == (1, False)
        session.commit()
        records = partial_close_records(session, organization_id=SOFIEN_ORG, command_id=command_id)
        assert [r.answer for r in records] == [None]
        record_partial_cancelled(session, command=command, sequence=1, order_ids=("o1", "o2"))
        assert record_partial_answer(session, command=command, sequence=1, kind="failed")
        assert record_partial_answer(session, command=command, sequence=1, kind="failed")
        assert record_partial_answer(
            session, command=command, sequence=1, kind="done", quantity=D("0.5"), price=D("105")
        )
        # An answer is recorded once: a replay of it records nothing.
        assert not record_partial_answer(
            session, command=command, sequence=1, kind="refused", reason="expired"
        )
        session.commit()
        (done,) = partial_close_records(session, organization_id=SOFIEN_ORG, command_id=command_id)
        assert (done.answer, done.failures, done.quantity, done.price) == (
            "done",
            2,
            D("0.5"),
            D("105"),
        )
        assert open_partial_closes(session, organization_id=SOFIEN_ORG, command_id=command_id) == ()
        # The targets cancelled for it never count as failed resting attempts.
        state = demo_close_state(session, organization_id=SOFIEN_ORG, command_id=command_id)
        assert state.cancelled_resting == {"o1", "o2"} and not state.open


def test_a_share_must_be_between_zero_and_one(env: Env) -> None:
    command = _command(env, _seed(env))
    with env.factory() as session:
        for bad in (D("0"), D("1"), D("1.5"), D("-0.1")):
            with pytest.raises(ValueError):
                request_partial_close(session, command=command, user_id=SOFIEN_USER, fraction=bad)


def test_the_terms_follow_the_recorded_exits(env: Env) -> None:
    command_id = _seed(env)
    command = _command(env, command_id)
    with env.factory() as session:
        terms = ladder_partial_terms(session, command=command)
        assert (
            terms is not None and terms.remaining == D("1") and terms.limits.lot_size == D("0.001")
        )
        assert terms.size(D("0.5")).quantity == D("0.500")


# --------------------------------------------------------------------------- what the app shows


def test_the_open_positions_card_shows_the_part_closed_and_the_resized_targets(env: Env) -> None:
    command = _seed(env)
    evidence = {
        "reason": OWNER_PARTIAL_REASON,
        "sequence": "1",
        "leg_delta_1": "-0.15",
        "leg_delta_2": "-0.1",
        "leg_delta_3": "-0.1",
        "leg_delta_4": "-0.05",
    }
    _add_exit(
        env,
        command,
        "demo:o:t9",
        1,
        event_kind="fill",
        fill_kind="stop",
        quantity=D("0.5"),
        price=D("105"),
        evidence=evidence,
    )
    tenant = TenantContext(
        user_id=SOFIEN_USER,
        organization_id=SOFIEN_ORG,
        email="",
        membership_role="owner",  # type: ignore[arg-type]
    )
    with env.factory() as session:
        view = positions_module.open_positions(session, env.settings, tenant, demo_marks=True)
    (position,) = [p for p in view.items if p.kind == "bot"]
    assert position.quantity == D("0.5")  # what is open
    assert position.realized_pnl == D("2.50")  # (105 - 100) * 0.5, booked by the part close
    sizes = {t.label: t.size_percent for t in position.targets if t.label.startswith("TP")}
    assert sizes == {"TP1": D("15.0"), "TP2": D("10.0"), "TP3": D("10.0"), "TP4": D("5.0")}


def test_the_journal_names_the_exit_the_owner_asked_for() -> None:
    from app.services.journal_trade_service import _owner_exit_reason

    assert _owner_exit_reason({"reason": "owner_partial"}) == "owner_partial"
    assert _owner_exit_reason({"reason": "owner_close"}) == "owner_close"
    assert _owner_exit_reason({"reason": "other"}) is None and _owner_exit_reason(None) is None


def test_the_fill_and_its_resize_round_trip_through_the_exit_record() -> None:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    PositionExitEventRow.__table__.create(engine)
    session: Session = sessionmaker(bind=engine, expire_on_commit=False)()
    base = _terms().open_state()
    store = PositionExitDemoStore(session, organization_id=ORG, base=base)
    from app.services.partial_exits.demo import DemoExitRecord
    from app.services.partial_exits.ladder import InstrumentLimits
    from app.services.partial_exits.owner_partial import plan_leg_resize

    deltas = plan_leg_resize(base, D("0.5"), InstrumentLimits(D("0.001"), D("0.001"), D("0")))
    fill = ExitFill(
        "demo:o1:t1", "stop", None, D("0.5"), D("105"), T0 + timedelta(minutes=1), deltas
    )
    store.save(COMMAND, DemoExitRecord(fills=(fill,), partial_fills=((fill.fill_id, 3),)))
    store.save(COMMAND, DemoExitRecord(fills=(fill,)))  # idempotent: nothing new, no conflict
    (row,) = session.scalars(select(PositionExitEventRow)).all()
    assert row.fill_kind == "stop" and row.leg_order is None
    assert row.evidence["reason"] == OWNER_PARTIAL_REASON and row.evidence["sequence"] == "3"
    loaded = store.load(COMMAND)
    assert loaded.fills == (fill,)  # the resize comes back with the fill
    state = rebuild_position_state(base, fills=loaded.fills, stop_moves=())
    assert state.leg_open(1) == D("0.150") and state.remaining_quantity == D("0.500")


# --------------------------------------------------------------------------- wording


def _state_after_half() -> Any:
    from app.services.partial_exits.ladder import InstrumentLimits
    from app.services.partial_exits.owner_partial import plan_leg_resize

    base = _terms().open_state()
    deltas = plan_leg_resize(base, D("0.5"), InstrumentLimits(D("0.001"), D("0.001"), D("0")))
    fill = ExitFill("demo:o1:t1", "stop", None, D("0.5"), D("105"), T0, deltas)
    return rebuild_position_state(base, fills=(fill,), stop_moves=())


def test_the_done_message_is_plain_english_with_no_ids() -> None:
    message = partial_close_text(
        state=_state_after_half(),
        symbol="ETH-USDT",
        contract_multiplier=D("1"),
        done=True,
        reason="",
        quantity=D("0.5"),
        price=D("105"),
    )
    assert message.startswith("Closed 50% of ETH long as you asked: 0.5 ETH at 105 (+$")
    assert (
        "Still open: 0.5 ETH. Take-profits resized to what's left; the stop at 95 covers all of it."
        in message
    )
    assert not re.search(r"pe[0-9a-f]{20}|p1n|demo:|sequence|leg_|[0-9a-f]{8}-[0-9a-f]{4}", message)


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("expired", "I couldn't send it in time"),
        ("send_failed", "BloFin didn't accept the order"),
        ("attached_stop", "this trade's stop on BloFin is tied to the whole position"),
        ("leaves_dust", "it would leave less than BloFin's smallest position open"),
    ],
)
def test_a_refusal_says_why_and_that_nothing_changed(reason: str, expected: str) -> None:
    message = partial_close_text(
        state=_state_after_half(),
        symbol="ETH-USDT",
        contract_multiplier=D("1"),
        done=False,
        reason=reason,
        quantity=D("0"),
        price=None,
    )
    assert message.startswith("Didn't close part of ETH long: ") and expected in message
    assert "Nothing changed." in message


def test_the_audit_log_keeps_one_row_per_event_type(env: Env) -> None:
    """The request is not a close: no ``demo_close_requested`` row, so no full close opens."""

    command = _seed(env)
    World(env).say("close half ETH")
    with env.factory() as session:
        rows = session.scalars(select(AuditLog.action).where(AuditLog.resource_id == str(command)))
        assert list(rows) == [PARTIAL]

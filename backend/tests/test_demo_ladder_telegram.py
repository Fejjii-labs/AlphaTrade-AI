"""Telegram message for stepped-exit take-profit fills and stop moves (demo bot trades).

Against the simulated BloFin venue and the real loop hook (``_manage_demo_ladder``):

- a TP1 fill gives exactly one message, and a replay or a restart gives none;
- TP1 plus the break-even move is one combined message;
- a TP2 fill, a partial fill and the runner closing at its trailing stop;
- trailing moves are messaged only every 0.25R;
- the Settings switch off, a guest sandbox or the server code off sends nothing;
- the text carries no ids.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.db import models
from app.db.base import Base
from app.schemas.common import TradeDirection
from app.schemas.notifications import NotificationPreferencesUpdate, TelegramMessageSwitches
from app.services.audit_service import AuditService
from app.services.demo_ladder_telegram import (
    DEMO_TRADE_UPDATE,
    format_demo_ladder_update_text,
    ladder_update,
    messaged_stop_move_keys,
    queue_demo_ladder_update_telegram,
)
from app.services.notifications.preferences_service import NotificationPreferencesService
from app.services.partial_exits.position import ExitFill, StopMove, rebuild_position_state
from app.services.safety_alerts import (
    TELEGRAM_SAFETY_DEFAULT_CODES,
    safety_alert_telegram_allowed,
)
from tests.test_partial_exit_demo import COMMAND, T0, _terms
from tests.test_partial_exit_demo_wiring import LoopVenue, _demo_settings, _ladder_inputs, _loop

_QUEUE_KEY = "alphatrade_safety_alerts"
_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}|[0-9a-f]{16,}|ord-|tr-|demo:|pe[0-9a-f]{6}")


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "telegram_bot_token": "123456:simulated-token",
        "telegram_chat_id": "424242",
    }
    values.update(overrides)
    return _demo_settings(True).model_copy(update=values)


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Alerts queued by the loop; the guest and switch reads are stubbed (no DB here)."""

    alerts: list[Any] = []
    monkeypatch.setattr(
        "app.services.safety_alerts.queue_safety_alert",
        lambda session, settings, alert: alerts.append(alert),
    )
    monkeypatch.setattr(
        "app.services.governed_blofin_demo._strategy_name",
        lambda session, plan, organization_id: "Nested Continuation",
    )
    monkeypatch.setattr("app.core.guest_sandbox.organization_is_guest", lambda s, o: False)
    monkeypatch.setattr(
        "app.services.notifications.message_switches.telegram_message_switched_on",
        lambda s, o, c: True,
    )
    return alerts


def _inputs() -> tuple[Any, Any, Any]:
    plan, command, evidence = _ladder_inputs()
    plan.execution_instrument = "HYPE-USDT"
    plan.timeframe = "1h"
    plan.instrument_rules = SimpleNamespace(contract_multiplier=Decimal("1"))
    return plan, command, evidence


def _step(loop: Any, times: int = 1) -> None:
    plan, command, evidence = _inputs()
    for _ in range(times):
        loop._manage_demo_ladder(None, command, plan, evidence)


def _updates(alerts: list[Any]) -> list[str]:
    return [alert.message for alert in alerts if alert.code == DEMO_TRADE_UPDATE]


TP1_AND_BREAKEVEN = (
    "🎯 TP1 hit: HYPE long (Nested Continuation 1h)\n"
    "Closed 30% at 110 · +$2.96 (+0.59R) on this part, after est. fees\n"
    "🛡️ Stop moved to break-even: 100.5\n"
    "Remaining: 70% · next target TP2 120 (4.00R ≈ +$3.97 on 20%)"
)


def test_tp1_and_breakeven_make_one_combined_message_and_a_replay_sends_none(
    sent: list[Any],
) -> None:
    venue = LoopVenue(mark=Decimal("110"))
    loop, store = _loop(_settings(), venue)
    _step(loop)  # places the TP1 close; its fill is read on the next step
    assert _updates(sent) == []
    _step(loop)
    assert _updates(sent) == [TP1_AND_BREAKEVEN]
    alert = sent[-1]
    assert alert.telegram_verbatim and alert.background
    assert alert.fields["dedup_key"].startswith(f"{DEMO_TRADE_UPDATE}:{COMMAND}:")
    _step(loop, 3)  # replays: nothing new recorded
    assert len(_updates(sent)) == 1
    # A restart (new loop, same durable record) sends nothing either.
    restarted, _ = _loop(_settings(), venue)
    restarted._demo_ladder_store = lambda session, command, terms: store
    _step(restarted, 2)
    assert len(_updates(sent)) == 1


class _RacingVenue(LoopVenue):
    """Runs ``hook`` once, in the middle of the step (where the venue I/O happens)."""

    hook: Any = None

    def closed_bars(self, *, evaluated_at: Any, limit: int) -> tuple[Any, ...]:
        hook, self.hook = self.hook, None
        if hook is not None:
            hook()
        return super().closed_bars(evaluated_at=evaluated_at, limit=limit)


def test_two_workers_stepping_the_same_trade_announce_a_fill_once(sent: list[Any]) -> None:
    """The cause of two identical "TP2 hit" messages in one minute.

    Worker B reads the exit record, then does venue I/O. Worker A records the fill and
    queues the message in that gap. B then re-reads the same fill from the venue; the
    record already has it, so nothing new was written by B and it must not announce it
    again. Before, "new" was measured against B's early snapshot, so B announced the
    same fill a second time (the in-process dedup cannot see another worker).
    """

    venue = _RacingVenue(mark=Decimal("110"))
    worker_a, store = _loop(_settings(), venue)
    worker_b, _ = _loop(_settings(), venue)
    worker_b._demo_ladder_store = lambda session, command, terms: store  # type: ignore[method-assign]
    _step(worker_a)  # places the TP1 close
    venue.hook = lambda: _step(worker_a)  # A reads the fill and records it mid-step of B
    _step(worker_b)
    assert _updates(sent) == [TP1_AND_BREAKEVEN]  # one, not two
    _step(worker_b, 2)
    _step(worker_a, 2)
    assert len(_updates(sent)) == 1


def test_tp1_fill_alone_gives_exactly_one_message(sent: list[Any]) -> None:
    loop, _store = _loop(
        _settings(governed_demo_ladder_breakeven=False), LoopVenue(mark=Decimal("110"))
    )
    _step(loop, 4)
    assert _updates(sent) == [
        "🎯 TP1 hit: HYPE long (Nested Continuation 1h)\n"
        "Closed 30% at 110 · +$2.96 (+0.59R) on this part, after est. fees\n"
        "Remaining: 70% · next target TP2 120 (4.00R ≈ +$3.97 on 20%)"
    ]


def test_tp2_fill_has_its_own_message(sent: list[Any]) -> None:
    venue = LoopVenue(mark=Decimal("110"))
    loop, _store = _loop(_settings(), venue)
    _step(loop, 2)
    venue.mark = Decimal("120")
    _step(loop, 3)
    messages = _updates(sent)
    assert messages == [
        TP1_AND_BREAKEVEN,
        "🎯 TP2 hit: HYPE long (Nested Continuation 1h)\n"
        "Closed 20% at 120 · +$3.97 (+0.79R) on this part, after est. fees\n"
        "Remaining: 50% · next target TP3 130 (6.00R ≈ +$5.97 on 20%)",
    ]


def test_a_partial_fill_says_so_and_moves_no_stop(sent: list[Any]) -> None:
    venue = LoopVenue(mark=Decimal("110"), fill_ratio=Decimal("0.5"))
    loop, _store = _loop(_settings(), venue)
    _step(loop, 2)
    assert _updates(sent) == [
        "🎯 TP1 partly filled: HYPE long (Nested Continuation 1h)\n"
        "Closed 15% at 110 · +$1.48 (+0.30R) on this part, after est. fees\n"
        "Remaining: 85% · next target TP1 110 (2.00R ≈ +$1.48 on 15%)"
    ]


@pytest.mark.parametrize(
    "settings",
    [
        _settings(telegram_bot_token=""),  # not configured
        _settings(telegram_chat_id=""),
    ],
)
def test_server_off_sends_nothing_and_reads_nothing_extra(
    sent: list[Any], settings: Settings
) -> None:
    loop, _store = _loop(settings, LoopVenue(mark=Decimal("110")))
    _step(loop, 3)
    assert _updates(sent) == []


def test_the_update_code_is_a_default_safety_code() -> None:
    assert DEMO_TRADE_UPDATE in TELEGRAM_SAFETY_DEFAULT_CODES
    assert safety_alert_telegram_allowed(_settings(), DEMO_TRADE_UPDATE)


# Message text and the trailing throttle, on recorded states.


def _move(key: str, reason: str, previous: str, new: str, minute: int) -> StopMove:
    return StopMove(
        key=key,
        reason=reason,  # type: ignore[arg-type]
        previous_stop=Decimal(previous),
        new_stop=Decimal(new),
        effective_at=T0 + timedelta(minutes=minute),
        tightened=True,
    )


def _all_targets_filled() -> tuple[ExitFill, ...]:
    return tuple(
        ExitFill(f"demo:ord-{leg}:tr-{leg}", "target", leg, qty, Decimal(price), T0)
        for leg, qty, price in (
            (1, Decimal("0.300"), "110"),
            (2, Decimal("0.200"), "120"),
            (3, Decimal("0.200"), "130"),
            (4, Decimal("0.100"), "140"),
        )
    )


def test_trailing_moves_are_messaged_only_every_quarter_r() -> None:
    # Risk 5 per unit (entry 100, stop 95): 0.25R is 1.25.
    moves = (
        _move("breakeven", "breakeven", "95", "100.5", 1),
        _move("trail:a", "trail", "100.5", "101", 2),  # 0.5 from 100.5: quiet
        _move("trail:b", "trail", "101", "101.8", 3),  # 1.3 from 100.5: message
        _move("trail:c", "trail", "101.8", "102.5", 4),  # 0.7 from 101.8: quiet
        _move("trail:d", "trail", "102.5", "103.1", 5),  # 1.3 from 101.8: message
    )
    state = rebuild_position_state(
        _terms().open_state(), fills=_all_targets_filled(), stop_moves=moves
    )
    assert messaged_stop_move_keys(state) == ("breakeven", "trail:b", "trail:d")
    fills = frozenset(fill.fill_id for fill in state.fills)

    def update_after(keys: set[str]) -> Any:
        return ladder_update(before_fill_ids=fills, before_move_keys=frozenset(keys), after=state)

    seen = {"breakeven", "trail:a", "trail:b"}
    assert update_after(seen | {"trail:c"}) is not None  # trail:d is new
    quiet = rebuild_position_state(
        _terms().open_state(), fills=_all_targets_filled(), stop_moves=moves[:4]
    )
    assert (
        ladder_update(before_fill_ids=fills, before_move_keys=frozenset(seen), after=quiet) is None
    )  # only trail:c is new, and it is under 0.25R
    update = update_after(seen | {"trail:c"})
    text = format_demo_ladder_update_text(
        update, symbol="HYPE-USDT", strategy="Nested Continuation", timeframe="1h"
    )
    assert text == (
        "🛡️ Stop trailed: HYPE long (Nested Continuation 1h)\n"
        "Stop trailed to 103.1 (locks 0.62R)\n"
        "Remaining: 20% · runner trails the stop"
    )


def test_the_runner_closing_at_its_trailing_stop_is_messaged() -> None:
    state = rebuild_position_state(
        _terms().open_state(),
        fills=(
            *_all_targets_filled(),
            ExitFill(
                "demo:ord-9:tr-9",
                "runner_stop",
                None,
                Decimal("0.200"),
                Decimal("103"),
                T0 + timedelta(hours=1),
            ),
        ),
        stop_moves=(_move("breakeven", "breakeven", "95", "100.5", 1),),
    )
    before = frozenset(fill.fill_id for fill in _all_targets_filled())
    update = ladder_update(
        before_fill_ids=before, before_move_keys=frozenset({"breakeven"}), after=state
    )
    assert update is not None
    text = format_demo_ladder_update_text(
        update, symbol="HYPE-USDT", strategy="Nested Continuation", timeframe="1h"
    )
    assert text.splitlines()[0] == (
        "🏁 Runner closed at the trailing stop: HYPE long (Nested Continuation 1h)"
    )
    assert text.splitlines()[-1] == "Remaining: none, trade closed"


def test_a_short_and_two_legs_in_one_step() -> None:
    terms = _terms(TradeDirection.SHORT)
    fills = (
        ExitFill("demo:ord-1:tr-1", "target", 1, Decimal("0.300"), Decimal("90"), T0),
        ExitFill("demo:ord-2:tr-2", "target", 2, Decimal("0.200"), Decimal("80"), T0),
    )
    state = rebuild_position_state(terms.open_state(), fills=fills, stop_moves=())
    update = ladder_update(before_fill_ids=frozenset(), before_move_keys=frozenset(), after=state)
    assert update is not None
    text = format_demo_ladder_update_text(
        update, symbol="HYPE-USDT", strategy="Nested Continuation", timeframe="1h"
    )
    lines = text.splitlines()
    assert lines[0] == "🎯 TP1 hit · TP2 hit: HYPE short (Nested Continuation 1h)"
    assert lines[1].startswith("TP1: closed 30% at 90 · +$")
    assert lines[2].startswith("TP2: closed 20% at 80 · +$")
    assert lines[-1] == "Remaining: 50% · next target TP3 70 (6.00R ≈ +$5.98 on 20%)"


def test_text_carries_no_ids(sent: list[Any]) -> None:
    venue = LoopVenue(mark=Decimal("110"))
    loop, _store = _loop(_settings(), venue)
    _step(loop, 2)
    venue.mark = Decimal("120")
    _step(loop, 2)
    messages = _updates(sent)
    assert len(messages) == 2
    for message in messages:
        assert str(COMMAND) not in message
        assert not _ID.search(message), message


# The Settings switch and the guest sandbox, against a real preferences store.


@pytest.fixture
def db() -> Iterator[SimpleNamespace]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    w = SimpleNamespace(
        factory=sessionmaker(bind=engine), org=uuid.uuid4(), guest=uuid.uuid4(), user=uuid.uuid4()
    )
    with w.factory() as session:
        session.add(models.Organization(id=w.org, name="Synthetic org"))
        session.add(models.Organization(id=w.guest, name="Guest", is_guest_sandbox=True))
        session.add(models.User(id=w.user, email=f"{w.user.hex}@example.com", hashed_password="x"))
        session.commit()
    yield w
    engine.dispose()


def _tp1_update() -> Any:
    state = rebuild_position_state(
        _terms().open_state(),
        fills=(ExitFill("demo:ord-1:tr-1", "target", 1, Decimal("0.300"), Decimal("110"), T0),),
        stop_moves=(),
    )
    return ladder_update(before_fill_ids=frozenset(), before_move_keys=frozenset(), after=state)


def _queue(session: Any, org: uuid.UUID) -> bool:
    return queue_demo_ladder_update_telegram(
        session,
        _settings(),
        organization_id=org,
        trade_key=COMMAND,
        update=_tp1_update(),
        symbol="HYPE-USDT",
        strategy="Nested Continuation",
        timeframe="1h",
        contract_multiplier=Decimal("1"),
    )


def _switch(db: SimpleNamespace, switches: TelegramMessageSwitches) -> None:
    with db.factory() as session:
        NotificationPreferencesService(session, AuditService(session)).update(
            NotificationPreferencesUpdate(message_switches=switches),
            organization_id=db.org,
            user_id=db.user,
        )
        session.commit()


def test_switch_defaults_on_and_queues_one_message(db: SimpleNamespace) -> None:
    assert TelegramMessageSwitches().trade_updates is True
    with db.factory() as session:
        assert _queue(session, db.org)
        assert [alert.code for _, alert in session.info[_QUEUE_KEY]] == [DEMO_TRADE_UPDATE]


def test_switch_off_sends_nothing(db: SimpleNamespace) -> None:
    _switch(db, TelegramMessageSwitches(trade_updates=False))
    with db.factory() as session:
        assert not _queue(session, db.org)
        assert session.info.get(_QUEUE_KEY, []) == []


def test_other_switches_do_not_silence_updates(db: SimpleNamespace) -> None:
    _switch(
        db,
        TelegramMessageSwitches(
            trade_opened=False, trade_closed=False, daily_summary=False, sfp_setup=False
        ),
    )
    with db.factory() as session:
        assert _queue(session, db.org)


def test_never_sent_for_a_guest_sandbox(db: SimpleNamespace) -> None:
    with db.factory() as session:
        assert not _queue(session, db.guest)
        assert session.info.get(_QUEUE_KEY, []) == []


def test_the_open_page_target_dollars_equal_the_later_tp_hit_figures() -> None:
    """The open page prices each target with the ladder's own leg size and the TP-hit
    fee estimate, so "TP1 ... (≈ +$2.96 on 30%)" is what "TP1 hit" then reports."""

    from app.services.demo_trade_telegram import format_demo_trade_opened_text
    from app.services.governed_blofin_demo import _ladder_target_coins
    from tests.test_partial_exit_demo import four_target_payload

    plan, _command, _evidence = _inputs()
    planned = four_target_payload()["risk_and_exits"]["targets"]  # type: ignore[index]
    plan.quantity = SimpleNamespace(value=Decimal("1.000"))
    plan.risk_and_exits = SimpleNamespace(
        targets=[SimpleNamespace(order=target["order"]) for target in planned]
    )
    coins = _ladder_target_coins(plan, Decimal("100"))
    assert coins == [Decimal("0.300"), Decimal("0.200"), Decimal("0.200"), Decimal("0.100")]
    assert _ladder_target_coins(plan, None) is None  # no entry yet: nothing to price

    text = format_demo_trade_opened_text(
        symbol="HYPE-USDT",
        strategy="Nested Continuation",
        timeframe="1h",
        direction=TradeDirection.LONG,
        entry_price=Decimal("100"),
        stop_price=Decimal("95"),
        targets=[
            {
                "label": f"TP{target['order']}",
                "price": target["price"]["value"],
                "size_fraction": target["quantity_fraction"],
            }
            for target in planned
        ],
        quantity=Decimal("1.000"),
        target_quantities=coins,
    )
    assert text.splitlines()[4] == (
        "Targets: TP1 110 (2.00R ≈ +$2.96 on 30%), TP2 120 (4.00R ≈ +$3.97 on 20%), "
        "TP3 130 (6.00R ≈ +$5.97 on 20%), TP4 140 (8.00R ≈ +$3.99 on 10%)"
    )
    # The same figures as the take-profit messages of this ladder (see the tests above).
    assert "· +$2.96 (+0.59R) on this part" in TP1_AND_BREAKEVEN
    assert "next target TP2 120 (4.00R ≈ +$3.97 on 20%)" in TP1_AND_BREAKEVEN
    assert str(COMMAND) not in text  # no ids


def test_a_stop_only_message_prices_the_next_target_too() -> None:
    terms = _terms()
    fills = (ExitFill("demo:ord-1:tr-1", "target", 1, Decimal("0.300"), Decimal("110"), T0),)
    move = _move("breakeven", "breakeven", "95", "100.5", 1)
    state = rebuild_position_state(terms.open_state(), fills=fills, stop_moves=(move,))
    update = ladder_update(
        before_fill_ids=frozenset(fill.fill_id for fill in fills),
        before_move_keys=frozenset(),
        after=state,
    )
    assert update is not None
    text = format_demo_ladder_update_text(
        update, symbol="HYPE-USDT", strategy="Nested Continuation", timeframe="1h"
    )
    assert text == (
        "🛡️ Stop moved to break-even: HYPE long (Nested Continuation 1h)\n"
        "Stop moved to break-even: 100.5\n"
        "Remaining: 70% · next target TP2 120 (4.00R ≈ +$3.97 on 20%)"
    )


def test_the_next_target_dollars_scale_with_the_contract_size() -> None:
    terms = _terms()
    fills = (ExitFill("demo:ord-1:tr-1", "target", 1, Decimal("0.300"), Decimal("110"), T0),)
    state = rebuild_position_state(terms.open_state(), fills=fills, stop_moves=())
    update = ladder_update(before_fill_ids=frozenset(), before_move_keys=frozenset(), after=state)
    assert update is not None
    text = format_demo_ladder_update_text(
        update,
        symbol="HYPE-USDT",
        strategy="Nested Continuation",
        timeframe="1h",
        contract_multiplier=Decimal("10"),
    )
    lines = text.splitlines()
    assert lines[1].startswith("Closed 30% at 110 · +$29.62 ")
    assert lines[-1] == "Remaining: 70% · next target TP2 120 (4.00R ≈ +$39.74 on 20%)"


def _open_page_plan() -> Any:
    from tests.test_partial_exit_demo import four_target_payload

    plan, _command, _evidence = _inputs()
    planned = four_target_payload()["risk_and_exits"]["targets"]  # type: ignore[index]
    plan.quantity = SimpleNamespace(value=Decimal("1.000"))
    plan.risk_and_exits = SimpleNamespace(
        stop=SimpleNamespace(value=Decimal("95")),
        targets=[
            SimpleNamespace(
                order=target["order"],
                price=SimpleNamespace(value=Decimal(target["price"]["value"])),
                quantity_fraction=Decimal(target["quantity_fraction"]),
            )
            for target in planned
        ],
    )
    return plan


def _queued_open_page(monkeypatch: pytest.MonkeyPatch, **kwargs: Any) -> str:
    """The open page ``_queue_trade_telegram`` builds, with the trade lookups faked."""

    from app.services import demo_trade_telegram, governed_blofin_demo

    trade = SimpleNamespace(
        id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        symbol="HYPEUSDT",
        timeframe="1h",
        direction=TradeDirection.LONG,
        entry_price=Decimal("100"),
        entry_time=None,
    )
    bodies: list[str] = []
    monkeypatch.setattr(governed_blofin_demo, "demo_trade_pages_enabled", lambda s, c: True)
    monkeypatch.setattr(demo_trade_telegram, "demo_trade_pages_enabled", lambda s, c: True)
    monkeypatch.setattr(demo_trade_telegram, "telegram_message_switched_on", lambda *a: True)
    monkeypatch.setattr(governed_blofin_demo, "_journal_trade", lambda s, c: trade)
    monkeypatch.setattr(governed_blofin_demo, "_strategy_name", lambda s, p, o: "Nested")
    monkeypatch.setattr(governed_blofin_demo, "plan_family_risk_percent", lambda plan: None)
    monkeypatch.setattr(governed_blofin_demo, "record_open_page_due", lambda s, c: None)
    monkeypatch.setattr(governed_blofin_demo, "open_page_sent_recorder", lambda s, c: None)
    monkeypatch.setattr(
        demo_trade_telegram, "_queue", lambda s, st, code, tr, body, *_: bodies.append(body)
    )
    from contextlib import nullcontext

    session = SimpleNamespace(no_autoflush=nullcontext())
    command = SimpleNamespace(id=COMMAND, organization_id=trade.organization_id)
    governed_blofin_demo._queue_trade_telegram(
        session, _settings(), command, _open_page_plan(), opened=True, **kwargs
    )
    assert len(bodies) == 1
    return bodies[0]


def test_the_open_page_sizes_the_legs_from_the_filled_entry_when_known(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.governed_blofin_demo import _filled_contracts

    fills = SimpleNamespace(
        fills=tuple(SimpleNamespace(quantity=Decimal(q)) for q in ("0.200", "0.300"))
    )
    assert _filled_contracts(fills) == Decimal("0.500")  # type: ignore[arg-type]
    assert _filled_contracts(SimpleNamespace(fills=())) is None  # type: ignore[arg-type]
    assert _filled_contracts(None) is None

    planned = _queued_open_page(monkeypatch).splitlines()
    assert planned[3] == "Stop: 95 (risk $5.00)"
    assert planned[4].startswith(
        "Targets: TP1 110 (2.00R ≈ +$2.96 on 30%), TP2 120 (4.00R ≈ +$3.97"
    )

    # Half the planned size filled: the risk and every leg are half, like the TP messages.
    filled = _queued_open_page(monkeypatch, filled_contracts=Decimal("0.500")).splitlines()
    assert filled[3] == "Stop: 95 (risk $2.50)"
    assert filled[4] == (
        "Targets: TP1 110 (2.00R ≈ +$1.48 on 30%), TP2 120 (4.00R ≈ +$1.99 on 20%), "
        "TP3 130 (6.00R ≈ +$2.99 on 20%), TP4 140 (8.00R ≈ +$1.99 on 10%)"
    )


def test_the_open_page_falls_back_to_r_only_when_the_dollars_cannot_be_worked_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import demo_trade_telegram, governed_blofin_demo

    r_only = "Targets: TP1 110 (2.00R), TP2 120 (4.00R), TP3 130 (6.00R), TP4 140 (8.00R)"

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise ValueError("no ladder")

    # The ladder sizes fail: the page still goes out, priced from the planned fractions.
    with monkeypatch.context() as patched:
        patched.setattr(governed_blofin_demo, "demo_entry_terms", broken)
        assert governed_blofin_demo._ladder_target_coins(_open_page_plan(), Decimal("100")) is None
        page = _queued_open_page(patched).splitlines()
        assert page[0].startswith("🟢 Demo trade opened: HYPE long")
        assert page[4].startswith("Targets: TP1 110 (2.00R ≈ +$2.96 on 30%)")

    # The dollar estimate itself fails: the targets keep their R, the page is not dropped.
    with monkeypatch.context() as patched:
        patched.setattr(demo_trade_telegram, "target_net_dollars", broken)
        page = _queued_open_page(patched).splitlines()
        assert page[3] == "Stop: 95 (risk $5.00)" and page[4] == r_only


def test_a_skipped_owner_stop_move_is_told_once_per_request(db: SimpleNamespace) -> None:
    from app.services.demo_ladder_telegram import queue_owner_stop_skipped_telegram

    def queue(session: Any, org: uuid.UUID, sequence: int = 1) -> bool:
        return queue_owner_stop_skipped_telegram(
            session,
            _settings(),
            organization_id=org,
            trade_key=COMMAND,
            sequence=sequence,
            symbol="ETH-USDT",
            detail="93 is not tighter than the stop now at 95",
        )

    with db.factory() as session:
        assert queue(session, db.org)
        ((_, alert),) = session.info[_QUEUE_KEY]
        assert alert.message.startswith("Stop move not applied: ETH: 93 is not tighter")
        assert alert.fields["dedup_key"].endswith("stop_skipped:1")
    with db.factory() as session:
        assert not queue(session, db.guest)
        assert session.info.get(_QUEUE_KEY, []) == []
    _switch(db, TelegramMessageSwitches(trade_updates=False))
    with db.factory() as session:
        assert not queue(session, db.org)

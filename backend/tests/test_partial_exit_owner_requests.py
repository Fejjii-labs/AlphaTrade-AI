"""Owner stop moves and close-at-level on a governed demo ladder (A3, ladder side).

Simulated demo venue only. A stop move is applied only where it tightens (never
loosens), rounds away from the market to the tick, uses the bot's own break-even
level, survives the durable rebuild in any read order, and is followed by the backup
stop. A close-at level opens the owner close once the mark reaches it.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.schemas.common import TradeDirection
from app.services import demo_owner_requests
from app.services.demo_close_requests import DemoCloseState
from app.services.demo_ladder_telegram import format_demo_ladder_update_text, ladder_update
from app.services.demo_owner_requests import CloseAtRequest, OwnerStopRequest
from app.services.partial_exits.demo import (
    OWNER_MOVE_PREFIX,
    OwnerStopTarget,
    plan_owner_moves,
)
from app.services.partial_exits.position import rebuild_position_state
from tests.test_demo_owner_close import CloseVenue, _close_loop, _mgr
from tests.test_partial_exit_demo import (
    COMMAND,
    T0,
    MemoryStore,
    SimVenue,
    _client,
    _manager,
    _position,
    _stop,
    _terms,
)
from tests.test_partial_exit_demo_wiring import _ladder_inputs

D = Decimal
LATER = T0 + timedelta(hours=1)


def _req(sequence: int, stop: str | None = None, *, at=LATER) -> OwnerStopTarget:  # type: ignore[no-untyped-def]
    return OwnerStopTarget(sequence, None if stop is None else D(stop), stop is None, at)


def _moves(store: MemoryStore) -> list[tuple[str, str, Decimal]]:
    return [(m.key, m.reason, m.new_stop) for m in store.load(COMMAND).stop_moves]


def test_a_tighter_owner_stop_is_recorded_and_closes_when_crossed() -> None:
    venue, store = SimVenue(mark=D("105")), MemoryStore()
    manager = _manager(venue, store)
    manager.step(_position(), owner_stops=[_req(1, "98")])
    assert _moves(store) == [("owner:1", "trail", D("98.0"))]
    assert venue.placed == []
    venue.mark = D("97.9")
    manager.step(_position(), owner_stops=[_req(1, "98")])
    assert venue.placed == [(_client("x"), "sell", D("1.000"))]


def test_a_looser_owner_stop_is_never_applied() -> None:
    venue, store = SimVenue(mark=D("105")), MemoryStore()
    manager = _manager(venue, store)
    manager.step(_position(), owner_stops=[_req(1, "93")])
    assert _moves(store) == [] and _stop(store) == D("95")
    # A later tighter request still applies; a looser one after it never does.
    manager.step(_position(), owner_stops=[_req(1, "93"), _req(2, "99"), _req(3, "97")])
    assert _moves(store) == [("owner:2", "trail", D("99.0"))]


def test_owner_break_even_is_the_bots_own_level() -> None:
    venue, store = SimVenue(mark=D("105")), MemoryStore()
    _manager(venue, store).step(_position(), owner_stops=[_req(1)])
    assert _moves(store) == [("owner:1", "breakeven", D("100.5"))]  # entry 100 + 0.5 costs


@pytest.mark.parametrize(
    ("direction", "asked", "expected"),
    [(TradeDirection.LONG, "98.07", "98.0"), (TradeDirection.SHORT, "101.93", "102.0")],
)
def test_a_price_rounds_to_the_tick_away_from_the_market(
    direction: TradeDirection, asked: str, expected: str
) -> None:
    state = _terms(direction).open_state()
    (move,) = plan_owner_moves(state, [_req(1, asked)])
    assert move.new_stop == D(expected) and move.key == f"{OWNER_MOVE_PREFIX}1"


def test_the_same_request_is_applied_once() -> None:
    venue, store = SimVenue(mark=D("105")), MemoryStore()
    manager = _manager(venue, store)
    for _ in range(3):
        manager.step(_position(), owner_stops=[_req(1, "98")])
    assert len(store.load(COMMAND).stop_moves) == 1


@pytest.mark.parametrize("hold", ["kill_switch_active", "worker_paused", "daily_loss_lock"])
def test_owner_stops_apply_under_the_holds_that_only_stop_new_risk(hold: str) -> None:
    venue, store = SimVenue(mark=D("105")), MemoryStore()
    _manager(venue, store, hold=hold).step(_position(), owner_stops=[_req(1, "98")])
    assert _moves(store) == [("owner:1", "trail", D("98.0"))]


def test_an_operator_hold_applies_nothing() -> None:
    venue, store = SimVenue(mark=D("105")), MemoryStore()
    _manager(venue, store, hold="hold_state_unavailable").step(
        _position(), owner_stops=[_req(1, "98")]
    )
    assert _moves(store) == []


def test_break_even_read_late_still_rebuilds_after_an_owner_move() -> None:
    """TP1 filled before the owner's move but is read after it: the bot's break-even
    must sort after the owner move, or the durable rebuild would see a widening."""

    venue, store = SimVenue(mark=D("105")), MemoryStore()
    manager = _manager(venue, store)
    manager.step(_position(), owner_stops=[_req(1, "98")])  # owner move at LATER
    venue.mark = D("110")
    manager.step(_position(), owner_stops=[_req(1, "98")])  # TP1 sent, filled at T0+1m
    manager.step(_position(), owner_stops=[_req(1, "98")])  # fill read: break-even planned
    record = store.load(COMMAND)
    keys = [(m.key, m.new_stop) for m in record.stop_moves]
    assert keys == [("owner:1", D("98.0")), ("breakeven", D("100.5"))]
    owner, breakeven = record.stop_moves
    assert breakeven.effective_at > owner.effective_at
    rebuilt = rebuild_position_state(
        _terms().open_state(), fills=record.fills, stop_moves=record.stop_moves
    )
    assert rebuilt.current_stop == D("100.5")


def test_an_owner_move_after_break_even_rebuilds() -> None:
    venue, store = SimVenue(mark=D("110")), MemoryStore()
    manager = _manager(venue, store)
    manager.step(_position())
    manager.step(_position())  # break-even 100.5
    manager.step(_position(), owner_stops=[_req(1, "104", at=T0)])  # asked "before" it
    record = store.load(COMMAND)
    assert [m.key for m in record.stop_moves] == ["breakeven", "owner:1"]
    rebuilt = rebuild_position_state(
        _terms().open_state(), fills=record.fills, stop_moves=record.stop_moves
    )
    assert rebuilt.current_stop == D("104.0")


def test_the_backup_stop_follows_an_owner_move() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    manager.step(_position())
    manager.step(_position(), owner_stops=[_req(1, "99")])
    assert venue.resting is not None and venue.resting[1] == D("99.0")


def test_the_trade_page_says_the_owner_moved_the_stop() -> None:
    venue, store = SimVenue(mark=D("105")), MemoryStore()
    _manager(venue, store).step(_position(), owner_stops=[_req(1, "98")])
    state = rebuild_position_state(
        _terms().open_state(), fills=(), stop_moves=store.load(COMMAND).stop_moves
    )
    update = ladder_update(before_fill_ids=frozenset(), before_move_keys=frozenset(), after=state)
    assert update is not None
    text = format_demo_ladder_update_text(update, symbol="ETH-USDT", strategy="", timeframe="")
    assert "as you asked" in text and "98" in text


# --------------------------------------------------------------------------- loop wiring


def test_loop_close_at_level_opens_the_owner_close_once_reached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop, _store, venue, notes = _close_loop()
    state = {"close": DemoCloseState()}
    loop._demo_close = lambda session, command: state["close"]
    request = CloseAtRequest(1, D("108"), "above", T0)
    triggered: list[Decimal] = []
    monkeypatch.setattr(demo_owner_requests, "close_at_request", lambda session, **kw: request)

    def trigger(session: Any, *, command: Any, request: Any, mark: Decimal, at: Any, symbol: str):  # type: ignore[no-untyped-def]
        triggered.append(mark)
        state["close"] = DemoCloseState("requested", None, 1)
        return True

    monkeypatch.setattr(demo_owner_requests, "trigger_close_at", trigger)
    plan, command, evidence = _ladder_inputs()
    plan.execution_instrument = "ETH-USDT"
    loop._manage_demo_ladder(None, command, plan, evidence)
    assert triggered == [] and not any(p[0] == _client("c") for p in venue.placed)
    venue.mark = D("108.2")
    loop._manage_demo_ladder(None, command, plan, evidence)
    assert triggered == [D("108.2")]
    assert (_client("c"), "sell", D("1.000")) in venue.placed
    assert notes == [("sent", None, (_client("c"),))]


def test_loop_passes_the_owner_stop_requests_to_the_step(monkeypatch: pytest.MonkeyPatch) -> None:
    loop, store, venue, _notes = _close_loop()
    loop._demo_close = lambda session, command: DemoCloseState()
    monkeypatch.setattr(
        demo_owner_requests,
        "owner_stop_requests",
        lambda session, **kw: (OwnerStopRequest(1, D("99"), False, T0),),
    )
    monkeypatch.setattr(demo_owner_requests, "close_at_request", lambda session, **kw: None)
    plan, command, evidence = _ladder_inputs()
    loop._manage_demo_ladder(None, command, plan, evidence)
    assert [m.key for m in store.load(COMMAND).stop_moves] == ["owner:1"]
    assert all(client != _client("c") for client, *_ in venue.placed)


def test_loop_an_unreadable_request_store_applies_nothing() -> None:
    loop, store, _venue, _notes = _close_loop()
    loop._demo_close = lambda session, command: DemoCloseState()
    plan, command, evidence = _ladder_inputs()
    loop._manage_demo_ladder(None, command, plan, evidence)  # session None: reads fail
    assert store.load(COMMAND).stop_moves == ()


def test_close_at_reached_both_directions() -> None:
    above = CloseAtRequest(1, D("110"), "above", T0)
    below = CloseAtRequest(1, D("90"), "below", T0)
    assert above.reached(D("110")) and not above.reached(D("109.9"))
    assert below.reached(D("90")) and not below.reached(D("90.1"))


def test_owner_request_values_are_checked() -> None:
    command = SimpleNamespace(id=COMMAND, organization_id=COMMAND)
    with pytest.raises(ValueError):
        demo_owner_requests.request_owner_stop_move(
            None,  # type: ignore[arg-type]
            command=command,  # type: ignore[arg-type]
            user_id=COMMAND,
            stop=D("98"),
            breakeven=True,
        )
    with pytest.raises(ValueError):
        demo_owner_requests.request_close_at(
            None,  # type: ignore[arg-type]
            command=command,  # type: ignore[arg-type]
            user_id=COMMAND,
            level=D("100"),
            direction=None,
        )


def test_skipped_owner_moves_say_why() -> None:
    from app.services.partial_exits.demo import plan_owner_moves_detailed

    state = _terms(TradeDirection.LONG).open_state()
    moves, skips = plan_owner_moves_detailed(state, [_req(1, "93"), _req(2, "99"), _req(3, "97")])
    assert [m.key for m in moves] == ["owner:2"]
    assert [(s.sequence, s.reason) for s in skips] == [(1, "not_tighter"), (3, "not_tighter")]
    assert "93 is not tighter than the stop now at 95" in skips[0].detail
    # Equal to the stop is skipped too, and break-even below the stop says so.
    _, equal = plan_owner_moves_detailed(state, [_req(4, "95")])
    assert [s.reason for s in equal] == ["not_tighter"]


def test_loop_tells_the_owner_once_when_the_ladder_skips_a_stop_move(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop, store, _venue, _notes = _close_loop()
    loop._demo_close = lambda session, command: DemoCloseState()
    request = OwnerStopRequest(1, D("93"), False, T0)  # looser than the stop at 95
    monkeypatch.setattr(
        demo_owner_requests, "owner_stop_requests", lambda session, **kw: (request,)
    )
    monkeypatch.setattr(demo_owner_requests, "close_at_request", lambda session, **kw: None)
    recorded: list[tuple[int, str]] = []
    told: list[str] = []
    monkeypatch.setattr(
        demo_owner_requests,
        "record_owner_stop_skip",
        lambda session, *, command, request, reason, detail, at=None: (
            recorded.append((request.sequence, reason)) or len(recorded) == 1
        ),
    )
    from app.services import demo_ladder_telegram

    monkeypatch.setattr(
        demo_ladder_telegram,
        "queue_owner_stop_skipped_telegram",
        lambda session, settings, **kw: told.append(kw["detail"]) or True,
    )
    session = SimpleNamespace(commit=lambda: None, rollback=lambda: None)
    plan, command, evidence = _ladder_inputs()
    plan.execution_instrument = "ETH-USDT"
    loop._manage_demo_ladder(session, command, plan, evidence)
    loop._manage_demo_ladder(session, command, plan, evidence)  # next cycle: already recorded
    assert recorded == [(1, "not_tighter"), (1, "not_tighter")]
    assert len(told) == 1 and "93 is not tighter than the stop now at 95" in told[0]
    assert store.load(COMMAND).stop_moves == ()

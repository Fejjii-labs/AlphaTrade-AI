"""Owner partial close ("close half of ETH"): size, take-profit resizing, and the ladder step.

Pure functions first (share rounding, leg resizing, the durable fold), then the ladder step
against the simulated demo venue: cancel the resting targets, ONE reduce-only market order
under ``p<request>n<attempt>``, its fill read back as an explained ``stop`` fill that carries
the leg resize, the targets rested again at their new size (never above the position), and no
second order on a replay, a restart or a lost response.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.schemas.common import TradeDirection
from app.services.partial_exits.demo import (
    MAX_PARTIAL_CLOSE_FAILURES,
    PARTIAL_CLOSE_EXPIRES,
    OwnerPartialTarget,
)
from app.services.partial_exits.ladder import InstrumentLimits
from app.services.partial_exits.owner_partial import plan_leg_resize, size_partial_close
from app.services.partial_exits.position import ExitFill, apply_fill, rebuild_position_state
from tests.test_demo_owner_close import CloseVenue, _mgr
from tests.test_partial_exit_demo import (
    COMMAND,
    ORG,
    T0,
    DemoLadderPosition,
    MemoryStore,
    _client,
    _position,
    _terms,
)

D = Decimal
LIMITS = InstrumentLimits(D("0.001"), D("0.001"), D("0"))
HALF = OwnerPartialTarget(1, D("0.5"), T0)


def _state() -> Any:
    return _terms().open_state()


# --------------------------------------------------------------------------- share rounding


@pytest.mark.parametrize(
    ("remaining", "fraction", "expected"),
    [
        (D("1.000"), D("0.5"), D("0.500")),
        (D("1.000"), D("0.25"), D("0.250")),
        (D("1.000"), D("0.3"), D("0.300")),
        (D("1.000"), D("0.3333333333333333333333333333"), D("0.333")),  # a third, down
        (D("0.777"), D("0.5"), D("0.388")),  # 0.3885 rounds DOWN to the lot
        (D("10"), D("0.999"), D("9.990")),
    ],
)
def test_the_share_is_rounded_down_to_the_lot(remaining: D, fraction: D, expected: D) -> None:
    sized = size_partial_close(remaining=remaining, fraction=fraction, limits=LIMITS)
    assert sized.quantity == expected and sized.refusal is None
    assert sized.quantity is not None and sized.quantity % LIMITS.lot_size == 0
    assert sized.quantity <= remaining * fraction


@pytest.mark.parametrize(
    ("remaining", "fraction", "limits", "refusal"),
    [
        # Rounds to nothing at the lot.
        (D("0.003"), D("0.3"), LIMITS, "no_size"),
        (D("1.000"), D("0.0004"), LIMITS, "no_size"),
        # A whole lot, but under the smallest order size.
        (D("1.000"), D("0.005"), InstrumentLimits(D("0.001"), D("0.01"), D("0")), "below_minimum"),
        # What is left would be under the smallest position.
        (D("1.000"), D("0.995"), InstrumentLimits(D("0.001"), D("0.01"), D("0")), "leaves_dust"),
        # A record that is not on the lot: what rounding leaves is under the smallest position.
        (D("0.0025"), D("0.9999"), LIMITS, "leaves_dust"),
        (D("1.000"), D("1"), LIMITS, "no_size"),  # 1 is not a partial close
        (D("0"), D("0.5"), LIMITS, "no_size"),
    ],
)
def test_a_share_that_cannot_be_sent_is_refused_with_the_reason(
    remaining: D, fraction: D, limits: InstrumentLimits, refusal: str
) -> None:
    sized = size_partial_close(remaining=remaining, fraction=fraction, limits=limits)
    assert sized.quantity is None and sized.refusal == refusal


# --------------------------------------------------------------------------- resizing


def _close(state: Any, quantity: D, at: int = 1) -> Any:
    deltas = plan_leg_resize(state, quantity, LIMITS)
    at_time = T0 + timedelta(minutes=at)
    fill = ExitFill(f"demo:o{at}:t{at}", "stop", None, quantity, D("105"), at_time, deltas)
    outcome = apply_fill(state, fill)
    assert outcome.status == "applied", outcome.reason
    return outcome.state


def _open_sizes(state: Any) -> dict[int, D]:
    return {order: state.leg_open(order) for order in state.pending_target_legs()}


def test_half_closed_halves_every_pending_leg_and_never_exceeds_what_is_open() -> None:
    state = _close(_state(), D("0.500"))
    assert state.remaining_quantity == D("0.500")
    assert _open_sizes(state) == {1: D("0.150"), 2: D("0.100"), 3: D("0.100"), 4: D("0.050")}
    assert sum(_open_sizes(state).values()) <= state.remaining_quantity
    # The runner keeps its 20 % share: 0.100 of the 0.500 still open.
    assert state.remaining_quantity - sum(_open_sizes(state).values()) == D("0.100")


@pytest.mark.parametrize("quantity", ["0.001", "0.137", "0.333", "0.5", "0.77", "0.999"])
def test_the_legs_never_exceed_the_remainder_and_stay_on_the_lot(quantity: str) -> None:
    state = _close(_state(), D(quantity))
    sizes = _open_sizes(state)
    assert sum(sizes.values()) <= state.remaining_quantity
    assert all(size % LIMITS.lot_size == 0 and size > 0 for size in sizes.values())


def test_after_tp1_only_the_pending_legs_are_resized() -> None:
    state = _state()
    state = apply_fill(
        state, ExitFill("demo:t1:1", "target", 1, D("0.300"), D("110"), T0 + timedelta(minutes=1))
    ).state
    assert state.remaining_quantity == D("0.700") and 1 not in state.pending_target_legs()
    state = _close(state, D("0.350"), at=2)  # half of the 0.700 left
    assert _open_sizes(state) == {2: D("0.100"), 3: D("0.100"), 4: D("0.050")}
    assert state.leg_filled(1) == D("0.300") and state.leg_quantity(1) == D("0.300")


def test_without_a_runner_the_crumbs_go_to_the_last_leg_so_the_legs_still_sum_to_the_position() -> (
    None
):
    terms = _terms()
    ladder = replace(
        terms.ladder,
        legs=tuple(leg for leg in terms.ladder.legs if leg.kind == "target"),
    )
    ladder = replace(
        ladder,
        legs=(
            replace(ladder.legs[0], quantity=D("0.400")),
            replace(ladder.legs[1], quantity=D("0.300")),
            replace(ladder.legs[2], quantity=D("0.200")),
            replace(ladder.legs[3], quantity=D("0.100")),
        ),
    )
    state = replace(terms.open_state(), ladder=ladder)
    state = _close(state, D("0.333"))
    assert sum(_open_sizes(state).values()) == state.remaining_quantity == D("0.667")


def test_a_leg_left_under_the_minimum_merges_into_the_next_leg() -> None:
    limits = InstrumentLimits(D("0.001"), D("0.06"), D("0"))
    state = _state()
    deltas = dict(plan_leg_resize(state, D("0.500"), limits))
    resized = replace(
        state,
        fills=(
            ExitFill("demo:o:t", "stop", None, D("0.500"), D("105"), T0, tuple(deltas.items())),
        ),
    )
    sizes = _open_sizes(resized)
    # Halving gives 0.150 / 0.100 / 0.100 / 0.050: the last is under 0.06 and merges back.
    assert sizes == {1: D("0.150"), 2: D("0.100"), 3: D("0.150")}
    assert sum(sizes.values()) <= resized.remaining_quantity


def test_a_resize_is_stored_with_the_fill_and_survives_a_rebuild() -> None:
    state = _close(_state(), D("0.500"))
    rebuilt = rebuild_position_state(_state(), fills=state.fills, stop_moves=state.stop_moves)
    assert _open_sizes(rebuilt) == _open_sizes(state)
    assert state.fills[0].kind == "stop" and state.fills[0].leg_order is None
    assert dict(state.fills[0].leg_deltas) == {
        1: D("-0.150"), 2: D("-0.100"), 3: D("-0.100"), 4: D("-0.050"),
    }  # fmt: skip


def test_a_resize_that_would_take_a_leg_below_what_it_filled_is_refused() -> None:
    state = apply_fill(
        _state(),
        ExitFill("demo:t1:1", "target", 1, D("0.300"), D("110"), T0 + timedelta(minutes=1)),
    ).state
    bad = ExitFill("demo:o:t", "stop", None, D("0.100"), D("105"), T0 + timedelta(minutes=2),
                   ((1, D("-0.100")),))  # fmt: skip
    assert apply_fill(state, bad).reason == "leg_resize_below_filled"
    on_target = ExitFill("demo:t2:1", "target", 2, D("0.100"), D("120"), T0 + timedelta(minutes=2),
                         ((2, D("-0.050")),))  # fmt: skip
    assert apply_fill(state, on_target).reason == "leg_deltas_on_target_fill"


def test_breakeven_still_needs_a_real_tp1_fill_even_if_tp1_was_resized_away() -> None:
    state = _close(_state(), D("0.500"))
    assert not state.tp1_confirmed  # nothing filled at TP1 yet
    state = apply_fill(
        state, ExitFill("demo:t1:2", "target", 1, D("0.150"), D("110"), T0 + timedelta(minutes=5))
    ).state
    assert state.tp1_confirmed  # the resized TP1 (0.150) is complete


# --------------------------------------------------------------------------- the ladder step


def _step(manager: Any, *, partials: tuple[OwnerPartialTarget, ...] = (HALF,), **kw: Any) -> Any:
    kw.setdefault("evaluated_at", T0 + timedelta(minutes=1))
    return manager.step(_position(), owner_partials=partials, **kw)


def _fold(store: MemoryStore) -> Any:
    record = store.load(COMMAND)
    return rebuild_position_state(
        _terms().open_state(), fills=record.fills, stop_moves=record.stop_moves
    )


def _rested(venue: CloseVenue) -> dict[str, D]:
    return {
        o.client_order_id.rsplit("n", 1)[0][-2:]: o.size
        for o in venue.orders.values()
        if o.state == "live" and "r" in o.client_order_id[22:]
    }


def test_the_targets_are_cancelled_first_then_one_market_order_for_the_rounded_down_share() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())  # four resting targets and the backup stop
    venue.events.clear()
    report = _step(manager)
    assert [e.split(":")[0] for e in venue.events] == ["cancel"] * 4 + ["market"]
    assert venue.placed == [(_client("p1"), "sell", D("0.500"))]
    assert report.partial is not None and report.partial.status == "sent"
    assert report.reason == "owner_partial_sent" and len(report.partial.cancelled) == 4
    # No target stands while the order goes out: nothing can exceed the position.
    assert [o for o in venue.orders.values() if o.state == "live"] == []


def test_the_fill_resizes_the_legs_and_the_targets_rest_again_at_the_new_size() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())
    _step(manager)  # the order goes out and fills
    venue.limits.clear()
    report = _step(manager)  # the fill is read back, the targets are rested again
    assert report.partial is not None and report.partial.status == "done"
    assert report.partial.quantity == D("0.500") and report.partial.price == D("105")
    assert [(cid[-4:], size) for cid, size, _ in venue.limits] == [
        ("r1n1", D("0.150")),
        ("r2n1", D("0.100")),
        ("r3n1", D("0.100")),
        ("r4n1", D("0.050")),
    ]
    # Resting size 0.400 of the 0.500 open (the runner has the rest): never above it.
    assert venue.resting_size() == D("0.400") <= venue.position == D("0.500")
    state = _fold(store)
    assert state.remaining_quantity == D("0.500")
    assert _open_sizes(state) == {1: D("0.150"), 2: D("0.100"), 3: D("0.100"), 4: D("0.050")}
    record = store.load(COMMAND)
    assert [(f.kind, f.leg_order, f.quantity) for f in record.fills] == [("stop", None, D("0.500"))]
    assert record.partial_fills == ((record.fills[0].fill_id, 1),)
    assert state.stop_moves == ()  # a partial close is not TP1: no break-even


def test_a_replayed_request_sends_nothing_twice_and_a_restart_reads_the_same_order() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())
    _step(manager)
    _step(manager)
    for fresh in (manager, _mgr(venue, store), _mgr(venue, store, resting_targets=False)):
        report = _step(fresh)  # the request is still listed: nothing new may go out
        assert report.partial is not None and report.partial.status == "done"
    assert [p for p in venue.placed if "p1n" in p[0]] == [(_client("p1"), "sell", D("0.500"))]
    assert len(store.load(COMMAND).fills) == 1


def test_a_recorded_fill_whose_order_the_venue_no_longer_lists_is_never_sent_again() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    _step(manager)  # the order goes out and fills
    assert _step(manager).partial.status == "done"  # type: ignore[union-attr]
    # The answer was not saved (worker stopped) and the order fell out of the venue's list.
    for order_id in [k for k, o in venue.orders.items() if "p1n" in o.client_order_id]:
        del venue.orders[order_id]
    report = _step(_mgr(venue, store, resting_targets=False))
    assert report.partial is not None and report.partial.status == "done"
    assert report.partial.quantity == D("0.500") and report.partial.price == D("105")
    assert [p for p in venue.placed if "p1n" in p[0]] == [(_client("p1"), "sell", D("0.500"))]
    assert _fold(store).remaining_quantity == D("0.500")


def test_a_lost_response_is_read_back_by_client_id_and_never_doubled() -> None:
    venue, store = CloseVenue(mark=D("105"), lose_response=True), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    first = _step(manager)
    assert first.partial is not None and first.partial.status == "failed"
    assert "close_place_failed" in first.alerts
    venue.lose_response = False
    again = _step(manager)
    assert again.partial is not None and again.partial.status == "done"
    assert len(venue.placed) == 1 and _fold(store).remaining_quantity == D("0.500")


def test_a_refused_send_is_tried_with_the_same_id_then_given_up() -> None:
    venue, store = CloseVenue(mark=D("105"), fail_place=True), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    assert _step(manager).partial.status == "failed"  # type: ignore[union-attr]
    venue.fail_place = False
    _step(manager)
    assert venue.placed == [(_client("p1"), "sell", D("0.500"))]
    spent = replace(HALF, failures=MAX_PARTIAL_CLOSE_FAILURES)
    other = CloseVenue(mark=D("105"), fail_place=True)
    report = _step(_mgr(other, MemoryStore(), resting_targets=False), partials=(spent,))
    assert report.partial is not None and report.partial.reason == "send_failed"
    assert other.placed == []


def test_a_second_attempt_after_an_order_that_filled_nothing_gets_a_new_id() -> None:
    venue, store = CloseVenue(mark=D("105"), fill_ratio=D("0")), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    _step(manager)  # sent, filled nothing (cancelled)
    venue.fill_ratio = D("1")
    report = _step(manager)
    assert report.partial is not None and report.partial.status == "sent"
    assert [p[0] for p in venue.placed] == [_client("p1", 0), _client("p1", 1)]


@pytest.mark.parametrize(
    ("request_", "reason"),
    [
        (OwnerPartialTarget(1, D("0.0004"), T0), "no_size"),
        (
            OwnerPartialTarget(1, D("0.5"), T0 - PARTIAL_CLOSE_EXPIRES - timedelta(seconds=1)),
            "expired",
        ),
    ],
)
def test_a_share_that_cannot_be_sent_or_a_stale_request_is_refused_and_nothing_goes_out(
    request_: OwnerPartialTarget, reason: str
) -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())
    venue.events.clear()
    report = _step(manager, partials=(request_,))
    assert report.partial is not None and report.partial.status == "refused"
    assert report.partial.reason == reason
    assert venue.events == [] and venue.placed == []  # not even a cancel


def test_a_caller_block_refuses_without_touching_the_venue() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())
    venue.events.clear()
    report = _step(manager, partial_blocked="attached_stop")
    assert report.partial is not None and report.partial.reason == "attached_stop"
    assert venue.events == []


def test_a_position_that_differs_from_the_record_waits_and_sends_nothing() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    venue.position = D("0.800")  # someone changed it on BloFin
    report = _step(manager)
    assert report.partial is not None and report.partial.status == "mismatch"
    assert venue.placed == []


def test_a_target_that_will_not_cancel_stops_the_close_before_any_order() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())
    venue.fail_cancel = True
    report = _step(manager)
    assert report.partial is not None and report.partial.status == "waiting"
    assert report.partial.reason == "targets_not_cancelled" and venue.placed == []


def test_a_crossed_stop_is_left_to_the_stop_which_closes_everything() -> None:
    venue, store = CloseVenue(mark=D("90")), MemoryStore()  # through the 95 stop
    report = _step(_mgr(venue, store, resting_targets=False))
    assert report.partial is not None and report.partial.reason == "stop_crossed"
    assert [p[0] for p in venue.placed] == [_client("x")]  # the stop close, not a partial


def test_a_full_close_request_always_wins() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    report = manager.step(_position(), close_requested=True, owner_partials=(HALF,))
    assert report.owner_close == "sent" and report.partial is None
    assert [p[0] for p in venue.placed] == [_client("c")]


@pytest.mark.parametrize("hold", ["kill_switch_active", "worker_paused", "daily_loss_lock"])
def test_a_partial_close_only_reduces_risk_so_the_holds_do_not_stop_it(hold: str) -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    report = _step(_mgr(venue, store, hold=hold, resting_targets=False))
    assert report.partial is not None and report.partial.status == "sent"


def test_an_operator_hold_sends_nothing() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    manager.step(_position())
    # A closing order of ours that cannot be explained holds the whole ladder.
    venue.hand_close(_client("q9", 0))
    report = _step(manager)
    assert report.status == "held" and report.partial is None


def test_the_next_request_waits_for_the_first_to_be_answered() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    second = OwnerPartialTarget(2, D("0.5"), T0)
    _step(manager, partials=(HALF, second))
    report = _step(manager, partials=(HALF, second))
    assert report.partial is not None and report.partial.sequence == 1  # still on the first
    answered = _step(manager, partials=(second,))  # the loop recorded the answer to #1
    assert answered.partial is not None and answered.partial.sequence == 2
    assert answered.partial.status == "sent"
    assert venue.placed[-1] == (_client("p2"), "sell", D("0.250"))  # half of the 0.500 left


def test_a_resting_target_larger_than_its_leg_is_cancelled_and_rested_again() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())
    # The partial fill is recorded (as the step would) but the old targets are still standing.
    venue.position = D("0.500")
    state = _state()
    deltas = plan_leg_resize(state, D("0.500"), LIMITS)
    record = store.load(COMMAND)
    fill = ExitFill(
        "demo:o9:t9", "stop", None, D("0.500"), D("105"), T0 + timedelta(minutes=9), deltas
    )
    store.save(COMMAND, replace(record, fills=(*record.fills, fill)))
    venue.events.clear()
    venue.limits.clear()
    report = manager.step(_position())
    assert len(report.resized_cancelled) == 4
    assert [e.split(":")[0] for e in venue.events].count("cancel") == 4
    assert [size for _, size, _ in venue.limits] == [D("0.150"), D("0.100"), D("0.100"), D("0.050")]


def test_a_short_trade_closes_on_the_buy_side_and_resizes_the_same_way() -> None:
    terms = _terms(TradeDirection.SHORT)
    venue, store = CloseVenue(long=False, mark=D("95")), MemoryStore()
    manager = _mgr(venue, store)
    position = DemoLadderPosition(organization_id=ORG, command_id=COMMAND, terms=terms)
    manager.step(position)
    for _ in range(2):
        manager.step(position, owner_partials=(HALF,), evaluated_at=T0 + timedelta(minutes=1))
    assert venue.placed[-1] == (_client("p1"), "buy", D("0.500"))
    record = store.load(COMMAND)
    state = rebuild_position_state(terms.open_state(), fills=record.fills, stop_moves=())
    assert state.remaining_quantity == D("0.500")
    assert sum(_open_sizes(state).values()) <= D("0.500")

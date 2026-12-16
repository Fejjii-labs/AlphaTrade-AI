"""Owner "Close now" for a governed BloFin demo ladder trade (the ladder step side).

Against the simulated demo venue: the step cancels the trade's own resting targets,
sends ONE reduce-only market close for exactly the recorded remainder under the bot's
own client id (``...cn<attempt>``), reads its fills back as explained ``stop`` fills
with the ``owner_close`` reason, never sends a second close while one is live or its
outcome is unknown, completes a partial fill with a new attempt for the remainder only,
and leaves the backup stop alone. It runs under the kill switch, the worker pause and
the loss lock (it only reduces the position) and is refused under the operator holds.
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest

from app.providers.exchange.governed_blofin_exit import DemoPositionLineageError
from app.providers.exchange.governed_blofin_partial_exits import backup_stop_client_id
from app.schemas.common import TradeDirection
from app.services import governed_blofin_demo as loop_module
from app.services.demo_close_requests import OWNER_CLOSE_EXIT_REASON, DemoCloseState
from app.services.partial_exits.demo import (
    _SUFFIX,
    MAX_OWNER_CLOSE_ATTEMPTS,
    GovernedDemoPartialExitManager,
    VenueCloseOrder,
    VenueExitFill,
)
from app.services.partial_exits.demo_wiring import PositionExitDemoStore
from tests.test_audit_h3_ladder_stop import World
from tests.test_ladder_backup_stop import BackupVenue, _backup_adapter
from tests.test_partial_exit_demo import (
    COMMAND,
    ORG,
    T0,
    MemoryStore,
    _client,
    _position,
    _settings,
)
from tests.test_partial_exit_demo_wiring import _demo_settings, _ladder_inputs, _loop
from tests.test_partial_exit_resting_targets import RestingVenue

D = Decimal
OPEN = DemoCloseState("requested", None, 1)


@dataclass
class CloseVenue(RestingVenue, BackupVenue):
    """Resting targets and a backup stop; ``lose_response`` lands the close, then raises."""

    lose_response: bool = False

    def place_reduce_only_market(self, *, client_order_id: str, side: str, size: D) -> str:
        order_id = super().place_reduce_only_market(
            client_order_id=client_order_id, side=side, size=size
        )
        if self.lose_response:
            raise RuntimeError("response lost")
        return order_id

    def cancel_backup_stop(self, tpsl_id: str) -> None:
        assert self.resting is not None and tpsl_id == self.resting[0]
        assert self.position == 0  # never while there is a position to protect
        self.backup_calls.append(("cancel", self.resting[1]))
        self.resting = None

    def hand_close(self, client_order_id: str) -> None:
        """Someone closes the whole position on BloFin with this client id (not the bot)."""

        order_id = f"hand-{len(self.orders) + 1}"
        size = abs(self.position)
        self.orders[order_id] = VenueCloseOrder(
            order_id, client_order_id, self.close_side, size, D("0"), True, "live"
        )
        self.settle(order_id)


def _mgr(venue: CloseVenue, store: MemoryStore, *, hold: str | None = None, **flags: Any):
    return GovernedDemoPartialExitManager(
        settings=_settings(),
        venue=venue,
        store=store,
        hold=lambda organization_id: hold,
        backup_stop=flags.get("backup_stop", True),
        resting_targets=flags.get("resting_targets", True),
    )


def _owner(store: MemoryStore) -> list[tuple[str, Any, D]]:
    record = store.load(COMMAND)
    return [
        (f.kind, f.leg_order, f.quantity)
        for f in record.fills
        if f.fill_id in record.owner_close_fill_ids
    ]


def test_cancels_resting_targets_then_one_market_close_for_the_remainder() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())  # four resting targets and the backup stop
    venue.events.clear()
    report = manager.step(_position(), close_requested=True)
    assert [e.split(":")[0] for e in venue.events] == ["cancel"] * 4 + ["market"]
    assert venue.placed == [(_client("c"), "sell", D("1.000"))]
    assert report.status == "managed" and report.reason == "owner_close_sent"
    assert report.placed == (_client("c"),)
    assert [o.client_order_id for o in venue.orders.values() if o.state == "live"] == []


def test_the_close_fill_is_explained_recorded_as_owner_close_and_closes_the_ladder() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())
    manager.step(_position(), close_requested=True)
    report = manager.step(_position(), close_requested=True)
    assert report.status == "closed" and report.reason == ""
    assert _owner(store) == [("stop", None, D("1.000"))]
    assert venue.position == 0 and len(venue.placed) == 1
    # Idempotent: the next cycle sends nothing and records nothing new.
    again = manager.step(_position(), close_requested=True)
    assert again.status == "closed" and len(venue.placed) == 1
    assert len(store.load(COMMAND).fills) == 1


def test_after_tp1_the_close_is_sized_to_what_is_left() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    venue.mark = D("110")
    manager.step(_position())  # TP1 closes 0.300 at market
    manager.step(_position())  # TP1 fill read, break-even stop recorded
    report = manager.step(_position(), close_requested=True)
    assert report.reason == "owner_close_sent"
    assert venue.placed[-1] == (_client("c"), "sell", D("0.700"))
    manager.step(_position(), close_requested=True)
    fills = store.load(COMMAND).fills
    assert [(f.kind, f.leg_order, f.quantity) for f in fills] == [
        ("target", 1, D("0.300")),
        ("stop", None, D("0.700")),
    ]


def test_a_partial_fill_is_completed_by_a_new_attempt_for_the_remainder_only() -> None:
    venue, store = CloseVenue(mark=D("105"), fill_ratio=D("0.5")), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    manager.step(_position(), close_requested=True)
    assert venue.placed == [(_client("c"), "sell", D("1.000"))]
    venue.fill_ratio = D("1")
    report = manager.step(_position(), close_requested=True)
    assert venue.placed[-1] == (_client("c", 1), "sell", D("0.500"))
    assert report.reason == "owner_close_sent"
    assert manager.step(_position(), close_requested=True).status == "closed"
    assert _owner(store) == [("stop", None, D("0.500")), ("stop", None, D("0.500"))]


def test_no_second_close_while_one_is_live() -> None:
    venue, store = CloseVenue(mark=D("105"), defer=True), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    manager.step(_position(), close_requested=True)
    report = manager.step(_position(), close_requested=True)
    assert report.status == "held" and report.reason == "close_in_flight"
    assert len(venue.placed) == 1


def test_an_unknown_send_outcome_is_read_back_and_never_doubled() -> None:
    venue, store = CloseVenue(mark=D("105"), defer=True, lose_response=True), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    first = manager.step(_position(), close_requested=True)
    assert first.reason == "owner_close_send_failed" and "close_place_failed" in first.alerts
    assert first.owner_close == "failed"
    venue.lose_response = False
    assert manager.step(_position(), close_requested=True).reason == "close_in_flight"
    assert len(venue.placed) == 1
    venue.settle(next(iter(venue.orders)))
    assert manager.step(_position(), close_requested=True).status == "closed"
    assert len(venue.placed) == 1


def test_a_refused_send_retries_with_the_same_client_id() -> None:
    venue, store = CloseVenue(mark=D("105"), fail_place=True), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    assert "close_place_failed" in manager.step(_position(), close_requested=True).alerts
    venue.fail_place = False
    manager.step(_position(), close_requested=True)
    assert venue.placed == [(_client("c"), "sell", D("1.000"))]


def _unfilled_sends(manager: Any, count: int = MAX_OWNER_CLOSE_ATTEMPTS) -> None:
    """``count`` owner sends of one request (the loop passes the sends so far)."""

    for attempts in range(count):
        manager.step(_position(), close_requested=True, owner_attempts=attempts)


def test_repeated_unfilled_closes_stop_after_the_attempt_cap() -> None:
    venue, store = CloseVenue(mark=D("105"), fill_ratio=D("0")), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    _unfilled_sends(manager)
    report = manager.step(
        _position(), close_requested=True, owner_attempts=MAX_OWNER_CLOSE_ATTEMPTS
    )
    assert report.owner_close == "exhausted" and "close_place_failed" in report.alerts
    assert len(venue.placed) == MAX_OWNER_CLOSE_ATTEMPTS
    assert [c for c, _s, _z in venue.placed] == [_client("c", n) for n in range(5)]


def test_a_new_request_after_an_exhausted_one_sends_again() -> None:
    """The cap is per request: earlier requests' cn orders never block a new one."""

    venue, store = CloseVenue(mark=D("105"), fill_ratio=D("0")), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    _unfilled_sends(manager)  # cn0..cn4, nothing filled
    exhausted = manager.step(
        _position(), close_requested=True, owner_attempts=MAX_OWNER_CLOSE_ATTEMPTS
    )
    assert exhausted.owner_close == "exhausted"  # the loop refuses this request
    venue.fill_ratio = D("1")
    report = manager.step(_position(), close_requested=True, owner_attempts=0)  # new request
    assert report.owner_close == "sent" and report.owner_sent == (_client("c", 5),)
    assert venue.placed[-1] == (_client("c", 5), "sell", D("1.000"))


def test_the_backup_stop_stays_until_the_close_fill_is_recorded_then_is_cancelled() -> None:
    venue, store = CloseVenue(mark=D("105"), defer=True), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())
    assert venue.backup_calls == [("place", D("95"))]
    manager.step(_position(), close_requested=True)  # close sent, not filled yet
    manager.step(_position(), close_requested=True)  # in flight
    assert venue.backup_calls == [("place", D("95"))]  # not moved or cancelled meanwhile
    venue.settle(next(o.order_id for o in venue.orders.values() if "cn" in o.client_order_id))
    report = manager.step(_position(), close_requested=True)
    assert report.status == "closed" and report.alerts == ()
    assert venue.backup_calls == [("place", D("95")), ("cancel", D("95"))]
    manager.step(_position(), close_requested=True)  # already gone: nothing more
    assert len(venue.backup_calls) == 2


def test_a_backup_stop_on_a_position_still_open_is_never_cancelled() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    manager.step(_position())
    manager.step(_position(), close_requested=True)
    venue.position = D("0.100")  # BloFin still shows size: keep the protection
    report = manager.step(_position(), close_requested=True)
    assert report.status == "closed"
    assert venue.backup_calls == [("place", D("95"))]


def test_any_cn_order_of_ours_is_read_as_an_owner_close() -> None:
    """A filled ``<prefix>cn<attempt>`` close is explained whoever sent it (no request needed):
    no ``unexplained_order`` hold, owner-close fills, resting targets and backup stop cleared."""

    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    _mgr(venue, store).step(_position())  # resting targets and the backup stop rest
    venue.hand_close(_client("c", 1))
    assert venue.position == 0
    report = _mgr(venue, store, hold="kill_switch_active").step(_position())
    assert report.status == "closed" and report.reason == ""  # no unexplained_order hold
    assert _owner(store) == [("stop", None, D("1.000"))]
    assert [o.client_order_id for o in venue.orders.values() if o.state == "live"] == []
    assert venue.backup_calls[-1] == ("cancel", D("95"))
    assert venue.placed == []  # the bot sent nothing itself


def test_the_cn_suffix_is_reserved_for_owner_closes() -> None:
    """No target, resting target or stop id of the bot can read as an owner close, and back."""

    def is_owner(command_id: UUID, client_order_id: str) -> bool:
        prefix = GovernedDemoPartialExitManager.client_prefix(command_id)
        match = _SUFFIX.fullmatch(client_order_id.removeprefix(prefix))
        return client_order_id.startswith(prefix) and bool(match and match["owner"])

    for attempt in (0, 1, 999):
        assert is_owner(COMMAND, _client("c", attempt))
        for leg in ("t1", "t12", "r1", "r99", "x"):
            assert not is_owner(COMMAND, _client(leg, attempt))
    assert not is_owner(COMMAND, _client("c", 1).replace("cn", "xn"))
    other = GovernedDemoPartialExitManager.close_client_id(UUID(int=1), "c", 1)
    assert not is_owner(COMMAND, other)  # another trade's owner close is not ours
    # Owner closes never shift the bot's own stop numbering (and the reverse).
    venue, store = CloseVenue(mark=D("94"), fill_ratio=D("0")), MemoryStore()
    venue.orders["own"] = VenueCloseOrder(
        "own", _client("c", 0), "sell", D("1"), D("0"), True, "canceled"
    )
    _mgr(venue, store, resting_targets=False).step(_position())
    assert venue.placed[-1][0] == _client("x", 0)


def test_a_short_is_closed_by_a_buy() -> None:
    venue, store = CloseVenue(long=False, mark=D("95")), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    manager.step(_position(TradeDirection.SHORT), close_requested=True)
    assert venue.placed == [(_client("c"), "buy", D("1.000"))]


def test_a_venue_position_that_differs_from_the_record_holds_with_no_close() -> None:
    venue, store = CloseVenue(mark=D("105"), position=D("0.400")), MemoryStore()
    report = _mgr(venue, store, resting_targets=False).step(_position(), close_requested=True)
    assert report.reason == "venue_position_mismatch" and report.owner_close == "mismatch"
    assert venue.placed == []


def test_a_failed_target_cancel_sends_no_close_this_cycle() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())
    venue.fail_cancel = True
    report = manager.step(_position(), close_requested=True)
    assert report.owner_close == "waiting" and "resting_cancel_failed" in report.alerts
    assert venue.placed == []


# A request that cannot send this step never stops the normal protection.


def test_a_crossed_stop_still_closes_while_the_request_is_stuck_on_a_mismatch() -> None:
    venue, store = CloseVenue(mark=D("94"), position=D("0.400")), MemoryStore()
    report = _mgr(venue, store, resting_targets=False).step(_position(), close_requested=True)
    assert report.owner_close == "mismatch"
    assert venue.placed == [(_client("x"), "sell", D("0.400"))]  # never more than BloFin holds


def test_a_crossed_stop_still_closes_after_the_attempts_ran_out() -> None:
    venue, store = CloseVenue(mark=D("105"), fill_ratio=D("0")), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    _unfilled_sends(manager)
    venue.mark, venue.fill_ratio = D("94"), D("1")
    report = manager.step(
        _position(), close_requested=True, owner_attempts=MAX_OWNER_CLOSE_ATTEMPTS
    )
    assert report.owner_close == "exhausted"
    assert venue.placed[-1] == (_client("x"), "sell", D("1.000"))


def test_rejected_sends_count_as_attempts_and_the_stop_still_closes() -> None:
    venue, store = CloseVenue(mark=D("94")), MemoryStore()
    report = _mgr(venue, store, resting_targets=False).step(
        _position(), close_requested=True, owner_attempts=MAX_OWNER_CLOSE_ATTEMPTS
    )
    assert report.owner_close == "exhausted"
    assert venue.placed == [(_client("x"), "sell", D("1.000"))]


def test_a_failed_send_sends_no_second_close_in_the_same_step() -> None:
    venue, store = CloseVenue(mark=D("94"), fail_place=True), MemoryStore()
    report = _mgr(venue, store, resting_targets=False).step(_position(), close_requested=True)
    assert report.owner_close == "failed"
    assert [c for c in venue.calls if c[0] == "place"] == [("place", _client("c"))]


def test_the_backup_stop_is_placed_when_the_request_predates_the_first_step() -> None:
    venue, store = CloseVenue(mark=D("105"), defer=True), MemoryStore()
    report = _mgr(venue, store, resting_targets=False).step(_position(), close_requested=True)
    assert report.owner_close == "sent" and "backup_stop" in report.placed
    assert venue.backup_calls == [("place", D("95"))]


def test_the_backup_stop_is_placed_while_the_request_cannot_send() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    report = _mgr(venue, store, resting_targets=False).step(
        _position(), close_requested=True, owner_attempts=MAX_OWNER_CLOSE_ATTEMPTS
    )
    assert report.owner_close == "exhausted" and venue.placed == []
    assert venue.backup_calls == [("place", D("95"))]


def test_without_a_request_a_step_with_new_fills_still_rests_targets() -> None:
    """Regression: the owner path must not change resting placement for ordinary steps."""

    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())
    r2 = next(i for i, o in venue.orders.items() if o.client_order_id == _client("r2"))
    o = venue.orders[r2]
    venue.orders[r2] = VenueCloseOrder(
        o.order_id, o.client_order_id, o.side, o.size, o.filled, True, "canceled"
    )
    venue.touch(D("110"))  # TP1 fills: this step folds a fill
    venue.mark = D("105")
    manager.step(_position())
    assert venue.limits[-1][0] == _client("r2", 1)


@dataclass
class RaceVenue(CloseVenue):
    """A resting target fills partly while it is being cancelled; another will not cancel."""

    fill_during_cancel: dict[str, D] = field(default_factory=dict)
    stuck: set[str] = field(default_factory=set)

    def cancel_closing_order(self, order_id: str) -> None:
        o = self.orders[order_id]
        if o.client_order_id in self.stuck:
            raise RuntimeError("cancel failed")
        part = self.fill_during_cancel.get(o.client_order_id, D("0"))
        if part:
            self.minute += 1
            self.fills.append(
                VenueExitFill(
                    order_id, f"tr-{order_id}", o.client_order_id, part, self.prices[order_id], T0
                )
            )
            self.position -= part
        self.events.append(f"cancel:{order_id}")
        self.orders[order_id] = VenueCloseOrder(
            o.order_id, o.client_order_id, o.side, o.size, part, True, "canceled"
        )


def test_a_target_cancelled_by_the_owner_close_is_not_also_closed_at_market() -> None:
    """r1 fills 0.1 during its cancel and r4 will not cancel: t1 must not send 0.3."""

    venue = RaceVenue(
        mark=D("105"), fill_during_cancel={_client("r1"): D("0.100")}, stuck={_client("r4")}
    )
    store = MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())  # r1..r4 rest
    venue.mark = D("111")  # TP1 reached, the r1 limit has not filled on its own
    report = manager.step(_position(), close_requested=True)
    assert report.owner_close == "waiting" and "resting_cancel_failed" in report.alerts
    assert venue.placed == []  # no t1 market close for the leg it just cancelled
    assert report.owner_cancelled  # recorded so they never count as failed rests
    venue.stuck.clear()
    report = manager.step(_position(), close_requested=True)
    assert report.status == "managed" and report.owner_close == "sent"
    assert venue.placed == [(_client("c"), "sell", D("0.900"))]
    assert [(f.kind, f.leg_order, f.quantity) for f in store.load(COMMAND).fills] == [
        ("target", 1, D("0.100"))
    ]  # the partial r1 fill, folded with no leg overfill and no operator hold


def test_resting_orders_an_owner_close_cancelled_do_not_count_as_failed_rests() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    for n in range(3):  # three r1 orders, all cancelled by owner closes
        venue.orders[f"own-r1-{n}"] = VenueCloseOrder(
            f"own-r1-{n}", _client("r1", n), "sell", D("0.3"), D("0"), True, "canceled"
        )
    cancelled = frozenset(f"own-r1-{n}" for n in range(3))
    report = _mgr(venue, store).step(_position(), owner_cancelled_resting=cancelled)
    assert "resting_target_place_failed" not in report.alerts
    assert (_client("r1", 3), D("0.300"), D("110")) in venue.limits  # id past every one seen
    venue2 = CloseVenue(mark=D("105"))
    venue2.orders.update(venue.orders)
    for order_id in [o for o in venue2.orders if not o.startswith("own-")]:
        del venue2.orders[order_id]
    plain = _mgr(venue2, MemoryStore()).step(_position())  # not excluded: capped as before
    assert "resting_target_place_failed" in plain.alerts


def test_resting_targets_stay_live_while_the_request_waits_on_a_mismatch() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())
    venue.events.clear()
    venue.position = D("0.900")  # BloFin differs from the record
    report = manager.step(_position(), close_requested=True)
    assert report.owner_close == "mismatch"
    assert not any(e.startswith("cancel") for e in venue.events)
    assert len([o for o in venue.orders.values() if o.state == "live"]) == 4


def test_no_owner_id_past_999_is_ever_sent() -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    venue.orders["last"] = VenueCloseOrder(
        "last", _client("c", 999), "sell", D("1"), D("0"), True, "canceled"
    )
    report = _mgr(venue, store, resting_targets=False).step(_position(), close_requested=True)
    assert report.owner_close == "no_id" and venue.placed == []


def test_the_sent_ids_never_include_backup_stop_labels() -> None:
    venue, store = CloseVenue(mark=D("105"), defer=True), MemoryStore()
    report = _mgr(venue, store, resting_targets=False).step(_position(), close_requested=True)
    assert report.placed == (_client("c"), "backup_stop")
    assert report.owner_sent == (_client("c"),)


def test_the_next_owner_id_is_past_every_one_seen() -> None:
    venue, store = CloseVenue(mark=D("105"), fill_ratio=D("0")), MemoryStore()
    prefix = GovernedDemoPartialExitManager.client_prefix(COMMAND)
    venue.orders["hand"] = VenueCloseOrder(
        "hand", prefix + "cn3", "sell", D("1"), D("0"), True, "canceled"
    )
    _mgr(venue, store, resting_targets=False).step(_position(), close_requested=True)
    assert venue.placed == [(_client("c", 4), "sell", D("1.000"))]


@pytest.mark.parametrize("hold", ["kill_switch_active", "worker_paused", "daily_loss_lock"])
def test_runs_under_the_holds_that_only_stop_new_risk(hold: str) -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    report = _mgr(venue, store, hold=hold, resting_targets=False).step(
        _position(), close_requested=True
    )
    assert report.reason == "owner_close_sent"
    assert venue.placed == [(_client("c"), "sell", D("1.000"))]


def test_an_unreadable_hold_touches_no_venue() -> None:
    venue = CloseVenue(mark=D("105"))
    report = _mgr(venue, MemoryStore(), hold="hold_state_unavailable").step(
        _position(), close_requested=True
    )
    assert report.reason == "hold_state_unavailable" and venue.calls == []


@pytest.mark.parametrize(
    ("suffix", "reduce_only", "reason"),
    [("zz", True, "unexplained_order"), ("cn0", False, "order_shape_unexpected")],
)
def test_refused_under_an_operator_hold(suffix: str, reduce_only: bool, reason: str) -> None:
    venue, store = CloseVenue(mark=D("105")), MemoryStore()
    prefix = GovernedDemoPartialExitManager.client_prefix(COMMAND)
    venue.orders["odd"] = VenueCloseOrder(
        "odd", prefix + suffix, "sell", D("0.1"), D("0"), reduce_only, "canceled"
    )
    report = _mgr(venue, store).step(_position(), close_requested=True)
    assert report.status == "held" and report.reason == reason
    assert venue.placed == []


def test_owner_closes_do_not_shift_the_stop_close_ids() -> None:
    venue, store = CloseVenue(mark=D("105"), fill_ratio=D("0")), MemoryStore()
    manager = _mgr(venue, store, resting_targets=False)
    manager.step(_position(), close_requested=True)  # cn0, nothing filled
    venue.fill_ratio, venue.mark = D("1"), D("94")
    manager.step(_position())  # request gone; the crossed stop closes as usual
    assert venue.placed[-1] == (_client("x"), "sell", D("1.000"))


def test_the_store_writes_the_owner_close_reason_as_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    written: dict[str, Any] = {}
    monkeypatch.setattr(
        "app.services.partial_exits.demo_wiring.PositionExitEventRepository.append",
        lambda self, **kwargs: written.update(kwargs),
    )
    venue, memory = CloseVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, memory, resting_targets=False)
    manager.step(_position(), close_requested=True)
    manager.step(_position(), close_requested=True)
    record = memory.load(COMMAND)
    store = PositionExitDemoStore(None, organization_id=COMMAND, base=None)  # type: ignore[arg-type]
    store.save(COMMAND, record)
    (fill_id,) = record.owner_close_fill_ids
    assert written["evidence"] == {fill_id: {"reason": "owner_close"}}


def test_adapter_cancels_only_our_own_resting_backup_stop() -> None:
    mine = backup_stop_client_id("ATentry")
    venue, recorder, identity = _backup_adapter(
        {
            "/api/v1/trade/cancel-tpsl": [{"tpslId": "t9", "code": "0"}],
            "/api/v1/trade/orders-tpsl-pending": [
                {"tpslId": "other", "clientOrderId": "bsother", "slTriggerPrice": "90"},
                {"tpslId": "t9", "clientOrderId": mine, "slTriggerPrice": "95.1"},
            ],
        }
    )
    with pytest.raises(ValueError):
        venue.cancel_backup_stop("other")
    assert all(path != "/api/v1/trade/cancel-tpsl" for _m, path, _p, _b in recorder.requests)
    venue.cancel_backup_stop("t9")
    identity.assert_called_once_with()
    assert recorder.requests[-1][:2] == ("POST", "/api/v1/trade/cancel-tpsl")
    assert recorder.requests[-1][3] == [
        {"instId": "BTC-USDT", "tpslId": "t9", "clientOrderId": mine}
    ]


def test_adapter_refuses_a_backup_stop_cancel_off_the_demo_host() -> None:
    venue, recorder, _ = _backup_adapter({})
    venue._client._base_url = "https://openapi.blofin.com"  # type: ignore[attr-defined]
    with pytest.raises(Exception):  # noqa: B017 - the live host is refused before any request
        venue.cancel_backup_stop("t9")
    assert recorder.requests == []


# The governed loop: a request runs the close, a refusal is recorded once.


def _close_loop(hold: str | None = None, venue: CloseVenue | None = None) -> Any:
    venue = venue or CloseVenue(mark=D("105"))
    loop, store = _loop(_demo_settings(True), venue, hold=hold)
    notes: list[tuple[str, str | None, tuple[str, ...]]] = []
    loop._demo_close = lambda session, command: OPEN
    loop._note_demo_close = lambda session, command, event, reason=None, placed=(), order_ids=(): (
        notes.append((event, reason, placed)) or True
    )
    return loop, store, venue, notes


@pytest.mark.parametrize("hold", [None, "kill_switch_active", "worker_paused", "daily_loss_lock"])
def test_loop_sends_the_close_and_records_it(hold: str | None) -> None:
    loop, _store, venue, notes = _close_loop(hold)
    plan, command, evidence = _ladder_inputs()
    loop._manage_demo_ladder(None, command, plan, evidence)
    assert venue.placed == [(_client("c"), "sell", D("1.000"))]
    assert notes == [("sent", None, (_client("c"),))]
    armed: list[str] = []
    loop._arm_ladder_kill_switch = lambda session, command, detail: armed.append(detail)
    assert loop._manage_demo_ladder(None, command, plan, evidence) == (
        "demo_ladder_flat_awaiting_exit_proof"
    )
    assert armed == [] and len(venue.placed) == 1


def test_loop_refuses_the_close_under_an_operator_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    pages: list[str] = []
    monkeypatch.setattr(
        "app.services.governed_blofin_demo._alert_ladder_problem",
        lambda settings, session, command, plan, problem: pages.append(problem),
    )
    loop, _store, venue, notes = _close_loop("kill_switch_active")
    prefix = GovernedDemoPartialExitManager.client_prefix(COMMAND)
    venue.orders["odd"] = VenueCloseOrder(
        "odd", prefix + "zz", "sell", D("0.1"), D("0"), True, "canceled"
    )
    armed: list[str] = []
    loop._arm_ladder_kill_switch = lambda session, command, detail: armed.append(detail)
    plan, command, evidence = _ladder_inputs()
    assert loop._manage_demo_ladder(None, command, plan, evidence) == "demo_ladder_operator_hold"
    assert venue.placed == []
    assert armed == ["ladder held: unexplained_order"]
    assert notes == [("refused", "unexplained_order", ())]
    assert pages == ["owner_close_refused"]


def test_loop_an_unreadable_hold_leaves_the_request_waiting() -> None:
    loop, _store, venue, notes = _close_loop("hold_state_unavailable")
    plan, command, evidence = _ladder_inputs()
    assert loop._manage_demo_ladder(None, command, plan, evidence) == (
        "demo_ladder_held_hold_state_unavailable"
    )
    assert venue.calls == [] and notes == []


def _world(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, list[tuple[str, str | None]]]:
    world = World(monkeypatch)
    notes: list[tuple[str, str | None]] = []
    world.loop._demo_close = lambda session, command: OPEN
    world.loop._note_demo_close = (
        lambda session, command, event, reason=None, placed=(), order_ids=(): (
            notes.append((event, reason)) or True
        )
    )
    return world, notes


def test_loop_refuses_the_close_when_the_position_lineage_differs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world, notes = _world(monkeypatch)
    world.exit_error = DemoPositionLineageError("Demo position differs from owned fills.")
    assert world.reconcile() == "demo_position_lineage_operator_hold"
    assert world.venue.calls == [] and notes == [("refused", "position_lineage")]
    assert "owner_close_refused" in world.page_problems()


def test_loop_refuses_the_close_when_the_entry_is_unreadable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world, notes = _world(monkeypatch)
    world.read_error = RuntimeError("order-detail timeout")
    world.projection = None  # recorded fills, but the entry is not proven finished
    assert world.reconcile() == "demo_reconciliation_unavailable"
    assert world.venue.calls == [] and notes == [("refused", "entry_unreadable")]


@pytest.mark.parametrize(
    ("categories", "owner_fills", "expected"),
    [
        (("normal",), True, OWNER_CLOSE_EXIT_REASON),
        (("normal", "sl"), True, None),  # BloFin's stop fired too
        (("normal",), False, None),  # request open, but no fill of ours closed it
    ],
)
def test_the_journal_close_reads_as_closed_by_the_owner(
    monkeypatch: pytest.MonkeyPatch,
    categories: tuple[str, ...],
    owner_fills: bool,
    expected: str | None,
) -> None:
    world, _notes = _world(monkeypatch)
    steps: list[str] = []
    world.loop._manage_demo_ladder = lambda session, command, plan, evidence: steps.append("step")
    world.loop._owner_close_recorded = lambda session, command, exit_evidence: owner_fills
    world.loop._finish_closed = lambda session, command, reason: reason
    world.session.begin_nested = nullcontext  # type: ignore[attr-defined]
    exit_evidence = SimpleNamespace(fills=[SimpleNamespace(category=c) for c in categories])
    world.loop._provider.reconcile_exit = lambda *, plan, entry: exit_evidence
    resolved: list[str | None] = []

    def resolve(session: object, **kwargs: Any) -> tuple[None, bool]:
        resolved.append(kwargs["exit_reason"])
        return None, False

    monkeypatch.setattr("app.services.governed_blofin_demo.resolve_verified_demo_exit", resolve)
    assert world.reconcile() == "demo_closed_reconciled"
    assert resolved == [expected]
    assert steps == ["step"]  # the owner close's fills are folded in before the close


def test_the_owner_close_is_named_by_the_recorded_fills_not_the_request() -> None:
    loop, _store, _venue, _notes = _close_loop()
    rows = [("demo:ord-9:tr-1", {"reason": "owner_close"}), ("demo:ord-2:tr-2", {})]
    session = SimpleNamespace(execute=lambda statement: SimpleNamespace(all=lambda: rows))
    command = SimpleNamespace(id=COMMAND, organization_id=ORG)

    def proof(*order_ids: str) -> Any:
        return SimpleNamespace(fills=[SimpleNamespace(order_id=o) for o in order_ids])

    assert loop._owner_close_recorded(session, command, proof("ord-2", "ord-9"))
    assert not loop._owner_close_recorded(session, command, proof("ord-2"))
    assert not loop._owner_close_recorded(session, command, proof("hand-1"))


def test_loop_records_a_failed_send_as_an_attempt_not_as_sent() -> None:
    loop, _store, _venue, notes = _close_loop(venue=CloseVenue(mark=D("105"), fail_place=True))
    plan, command, evidence = _ladder_inputs()
    loop._manage_demo_ladder(None, command, plan, evidence)
    assert notes == [("failed", None, ())]


def test_loop_refuses_once_the_attempts_ran_out(monkeypatch: pytest.MonkeyPatch) -> None:
    pages: list[str] = []
    monkeypatch.setattr(
        "app.services.governed_blofin_demo._alert_ladder_problem",
        lambda settings, session, command, plan, problem: pages.append(problem),
    )
    loop, _store, venue, notes = _close_loop()
    loop._demo_close = lambda session, command: DemoCloseState(
        "requested", None, 1, MAX_OWNER_CLOSE_ATTEMPTS
    )
    plan, command, evidence = _ladder_inputs()
    assert loop._manage_demo_ladder(None, command, plan, evidence) == "demo_ladder_managed"
    assert venue.placed == [] and notes == [("refused", "owner_close_attempts_exhausted", ())]
    assert pages == ["close_place_failed", "owner_close_refused"]


def test_loop_refuses_when_no_owner_id_is_left(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.services.governed_blofin_demo._alert_ladder_problem", lambda *args: None
    )
    loop, _store, venue, notes = _close_loop()
    venue.orders["last"] = VenueCloseOrder(
        "last", _client("c", 999), "sell", D("1"), D("0"), True, "canceled"
    )
    plan, command, evidence = _ladder_inputs()
    loop._manage_demo_ladder(None, command, plan, evidence)
    assert venue.placed == [] and notes == [("refused", "owner_close_ids_exhausted", ())]


def test_loop_records_resting_targets_the_owner_close_cancelled() -> None:
    loop, _store, venue, _notes = _close_loop(venue=CloseVenue(mark=D("105")))
    recorded: list[tuple[str, tuple[str, ...]]] = []
    loop._note_demo_close = lambda session, command, event, reason=None, placed=(), order_ids=(): (
        recorded.append((event, order_ids or placed)) or True
    )
    GovernedDemoPartialExitManager(
        settings=_settings(),
        venue=venue,
        store=MemoryStore(),
        hold=lambda o: None,
        resting_targets=True,
    ).step(_position())  # four resting targets
    loop._settings = loop._settings.model_copy(
        update={"governed_demo_ladder_resting_targets": True}
    )
    plan, command, evidence = _ladder_inputs()
    loop._manage_demo_ladder(None, command, plan, evidence)
    cancelled = sorted(o.order_id for o in venue.orders.values() if o.state == "canceled")
    assert recorded == [("cancelled", tuple(cancelled)), ("sent", (_client("c"),))]


def test_loop_refuses_a_mismatch_that_lasts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.services.governed_blofin_demo._alert_ladder_problem", lambda *args: None
    )
    loop, _store, _venue, notes = _close_loop(venue=CloseVenue(mark=D("105"), position=D("0.4")))
    plan, command, evidence = _ladder_inputs()
    loop._manage_demo_ladder(None, command, plan, evidence)
    # A short mismatch (a fill in flight) just waits; its start is recorded once.
    assert notes == [("stuck", "mismatch", ())]
    now = loop._clock.now()
    almost = now - loop_module.OWNER_CLOSE_STUCK_AFTER + timedelta(seconds=1)
    loop._demo_close = lambda session, command: replace(OPEN, stuck_since=almost)
    loop._manage_demo_ladder(None, command, plan, evidence)
    assert notes == [("stuck", "mismatch", ())]  # not yet, and not recorded again
    since = now - loop_module.OWNER_CLOSE_STUCK_AFTER
    loop._demo_close = lambda session, command: replace(OPEN, stuck_since=since)
    loop._manage_demo_ladder(None, command, plan, evidence)
    assert notes[1:] == [("refused", "venue_position_mismatch", ())]
    assert not hasattr(loop_module, "_OWNER_STUCK_SINCE")  # nothing is kept in memory


def test_loop_records_the_end_of_a_stuck_spell_then_sends() -> None:
    loop, _store, venue, notes = _close_loop()
    since = loop._clock.now() - loop_module.OWNER_CLOSE_STUCK_AFTER * 3
    loop._demo_close = lambda session, command: replace(OPEN, stuck_since=since)
    plan, command, evidence = _ladder_inputs()
    loop._manage_demo_ladder(None, command, plan, evidence)
    # The position matches again: the old spell ends and the close goes out, not a refusal.
    assert notes == [("unstuck", None, ()), ("sent", None, (_client("c"),))]
    assert venue.placed == [(_client("c"), "sell", D("1.000"))]


def test_loop_without_a_request_runs_the_ladder_as_before() -> None:
    loop, _store, venue, notes = _close_loop()
    loop._demo_close = lambda session, command: DemoCloseState()
    plan, command, evidence = _ladder_inputs()
    assert loop._manage_demo_ladder(None, command, plan, evidence) == "demo_ladder_managed"
    assert venue.placed == [] and notes == []


def test_loop_a_step_that_sends_nothing_does_not_end_a_stuck_spell() -> None:
    loop, _store, venue, notes = _close_loop(venue=CloseVenue(mark=D("105"), defer=True))
    plan, command, evidence = _ladder_inputs()
    loop._manage_demo_ladder(None, command, plan, evidence)  # the close goes out, unfilled
    assert notes == [("sent", None, (_client("c"),))]
    since = loop._clock.now() - loop_module.OWNER_CLOSE_STUCK_AFTER * 2
    loop._demo_close = lambda session, command: replace(OPEN, stuck_since=since, stuck_spells=1)
    assert loop._manage_demo_ladder(None, command, plan, evidence) == (
        "demo_ladder_held_close_in_flight"
    )
    # Nothing was sent this step (owner outcome ""): no "cleared" row, and no refusal.
    assert notes == [("sent", None, (_client("c"),))] and len(venue.placed) == 1


def test_loop_refuses_a_request_that_gets_stuck_too_often(monkeypatch: pytest.MonkeyPatch) -> None:
    pages: list[str] = []
    monkeypatch.setattr(
        "app.services.governed_blofin_demo._alert_ladder_problem",
        lambda settings, session, command, plan, problem: pages.append(problem),
    )
    limit = loop_module.MAX_OWNER_CLOSE_STUCK_SPELLS
    assert limit == 3
    loop, _store, venue, notes = _close_loop(venue=CloseVenue(mark=D("105"), position=D("0.4")))
    plan, command, evidence = _ladder_inputs()
    loop._demo_close = lambda session, command: replace(OPEN, stuck_spells=limit - 1)
    loop._manage_demo_ladder(None, command, plan, evidence)
    assert notes == [("stuck", "mismatch", ())]  # the third spell may still start
    loop._demo_close = lambda session, command: replace(OPEN, stuck_spells=limit)
    loop._manage_demo_ladder(None, command, plan, evidence)
    assert notes[1:] == [("refused", "owner_close_stuck_repeatedly", ())]
    assert pages.count("owner_close_refused") == 1 and venue.placed == []

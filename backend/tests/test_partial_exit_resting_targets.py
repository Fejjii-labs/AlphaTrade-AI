"""Resting stepped-exit targets (audit H-2): reduce-only limits that fill on touch.

Against a simulated venue and the BloFin adapter: placement, fills read as the leg's
target step, cancel when the stop is crossed or the position is gone, restart
reconciliation by client id, no double close, resting size never above the position,
a failed placement paging and falling back, and the flag off changing nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pydantic
import pytest

from app.core.config import Settings
from app.providers.exchange.governed_blofin_partial_exits import BloFinDemoReduceOnlyVenue
from app.services.partial_exits.demo import (
    GovernedDemoPartialExitManager,
    VenueCloseOrder,
    VenueExitFill,
)
from tests.test_partial_exit_demo import (
    COMMAND,
    T0,
    MemoryStore,
    SimVenue,
    _client,
    _position,
    _settings,
)
from tests.test_partial_exit_demo_wiring import _adapter, _plan_stub

D = Decimal
LEGS = {1: (D("110"), D("0.300")), 2: (D("120"), D("0.200")), 3: (D("130"), D("0.200")),
        4: (D("140"), D("0.100"))}  # fmt: skip


@dataclass
class RestingVenue(SimVenue):
    fail_limit: bool = False
    land_then_fail: bool = False
    fail_cancel: bool = False
    limits: list[tuple[str, D, D]] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    prices: dict[str, D] = field(default_factory=dict)

    def resting_size(self) -> D:
        return sum((o.size - o.filled for o in self.orders.values() if o.state == "live"), D("0"))

    def place_reduce_only_limit(self, *, client_order_id: str, side: str, size: D, price: D) -> str:
        assert side == self.close_side and "r" in client_order_id
        order_id = f"lim-{len(self.orders) + 1}"
        # Reduce-only: resting size can never exceed the position.
        assert size > 0 and self.resting_size() + size <= abs(self.position)
        if self.fail_limit:
            raise RuntimeError("venue rejected limit")
        self.limits.append((client_order_id, size, price))
        self.events.append(f"limit:{client_order_id}")
        self.prices[order_id] = price
        self.orders[order_id] = VenueCloseOrder(
            order_id, client_order_id, side, size, D("0"), True, "live"
        )
        if self.land_then_fail:
            raise RuntimeError("response lost")
        return order_id

    def cancel_closing_order(self, order_id: str) -> None:
        self.events.append(f"cancel:{order_id}")
        if self.fail_cancel:
            raise RuntimeError("cancel failed")
        o = self.orders[order_id]
        self.orders[order_id] = VenueCloseOrder(
            o.order_id, o.client_order_id, o.side, o.size, o.filled, True, "canceled"
        )

    def place_reduce_only_market(self, *, client_order_id: str, side: str, size: D) -> str:
        self.events.append(f"market:{client_order_id}")
        return super().place_reduce_only_market(
            client_order_id=client_order_id, side=side, size=size
        )

    def touch(self, price: D) -> None:
        """The market trades through ``price``: every resting limit reached fills in full."""

        for order_id, order in list(self.orders.items()):
            limit = self.prices.get(order_id)
            if order.state != "live" or limit is None:
                continue
            if (price >= limit) if self.long else (price <= limit):
                self.minute += 1
                self.fills.append(
                    VenueExitFill(
                        order_id,
                        f"tr-{order_id}",
                        order.client_order_id,
                        order.size,
                        limit,
                        T0 + timedelta(minutes=self.minute),
                    )
                )
                self.position += -order.size if self.long else order.size
                self.orders[order_id] = VenueCloseOrder(
                    order_id, order.client_order_id, order.side, order.size, order.size,
                    True, "filled",
                )  # fmt: skip


def _mgr(venue: RestingVenue, store: MemoryStore, *, on: bool = True, hold: str | None = None):
    return GovernedDemoPartialExitManager(
        settings=_settings(),
        venue=venue,
        store=store,
        hold=lambda organization_id: hold,
        resting_targets=on,
    )


def _live(venue: RestingVenue) -> list[str]:
    return [o.client_order_id for o in venue.orders.values() if o.state == "live"]


def test_places_one_reduce_only_limit_per_leg_at_its_price_and_size() -> None:
    venue = RestingVenue(mark=D("105"))
    report = _mgr(venue, MemoryStore()).step(_position())
    assert venue.limits == [(_client(f"r{n}"), size, price) for n, (price, size) in LEGS.items()]
    assert report.status == "managed" and report.placed == tuple(c for c, _, _ in venue.limits)
    assert venue.placed == []  # no market close
    assert sum(size for _, size, _ in venue.limits) <= venue.position  # runner stays unrested


def test_placement_is_idempotent_across_cycles() -> None:
    venue = RestingVenue(mark=D("105"))
    manager = _mgr(venue, MemoryStore())
    manager.step(_position())
    manager.step(_position())
    assert len(venue.limits) == 4


def test_a_touch_between_cycles_fills_the_legs_and_records_each_step() -> None:
    venue, store = RestingVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())
    venue.touch(D("125"))  # wick through TP1 and TP2, back to 105 before the next cycle
    venue.mark = D("105")
    report = manager.step(_position())
    fills = store.load(COMMAND).fills
    assert [(f.kind, f.leg_order, f.quantity, f.price) for f in fills] == [
        ("target", 1, D("0.300"), D("110")),
        ("target", 2, D("0.200"), D("120")),
    ]
    assert venue.placed == [] and report.status == "managed"
    assert _live(venue) == [_client("r3"), _client("r4")]
    assert store.load(COMMAND).stop_moves  # break-even followed TP1


def test_break_even_and_trail_leave_resting_targets_alone() -> None:
    venue, store = RestingVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())
    venue.touch(D("110"))
    manager.step(_position())
    assert not any(e.startswith("cancel") for e in venue.events)
    assert _live(venue) == [_client(f"r{n}") for n in (2, 3, 4)]


def test_crossed_stop_cancels_resting_targets_before_the_stop_close() -> None:
    venue, store = RestingVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())
    venue.events.clear()
    venue.mark = D("94")
    report = manager.step(_position())
    kinds = [e.split(":")[0] for e in venue.events]
    assert kinds == ["cancel"] * 4 + ["market"]
    assert venue.placed == [(_client("x"), "sell", D("1.000"))]
    assert _live(venue) == [] and report.status == "managed"


def test_a_target_filling_during_the_cancel_shrinks_the_stop_close() -> None:
    venue, store = RestingVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())
    venue.touch(D("110"))  # TP1 fills after the last read, before the stop is acted on
    venue.mark = D("94")
    # position is 0.700 now; the step still believes 1.000 until it reads the fill.
    manager.step(_position())
    assert venue.placed[-1][2] <= D("0.700")


def test_a_flat_position_cancels_leftover_targets() -> None:
    """The backup stop closed the position: no resting order may linger (exit proof)."""

    venue = RestingVenue(mark=D("105"))
    manager = _mgr(venue, MemoryStore())
    manager.step(_position())
    venue.position = D("0")
    report = manager.step(_position())
    assert _live(venue) == []
    assert report.reason == "venue_position_mismatch" and venue.placed == []


def test_a_failed_cancel_pages_and_the_stop_close_still_goes() -> None:
    venue, store = RestingVenue(mark=D("105")), MemoryStore()
    manager = _mgr(venue, store)
    manager.step(_position())
    venue.fail_cancel, venue.mark = True, D("94")
    report = manager.step(_position())
    assert "resting_cancel_failed" in report.alerts
    assert [p[0] for p in venue.placed] == [_client("x")]


def test_restart_finds_the_existing_orders_and_reads_fills_from_the_venue() -> None:
    venue = RestingVenue(mark=D("105"))
    _mgr(venue, MemoryStore()).step(_position())
    venue.touch(D("110"))
    reborn_store = MemoryStore()  # restart with nothing durable
    report = _mgr(venue, reborn_store).step(_position())
    assert len(venue.limits) == 4  # nothing placed again
    assert [(f.leg_order, f.quantity) for f in reborn_store.load(COMMAND).fills] == [
        (1, D("0.300"))
    ]
    assert report.placed == ()
    _mgr(venue, reborn_store).step(_position())
    assert len(reborn_store.load(COMMAND).fills) == 1  # counted once


def test_a_leg_with_a_live_resting_order_is_never_closed_at_market() -> None:
    venue = RestingVenue(mark=D("105"))
    manager = _mgr(venue, MemoryStore())
    manager.step(_position())
    venue.mark = D("111")  # beyond TP1 but the limit has not filled yet
    manager.step(_position())
    assert venue.placed == []
    venue.touch(D("111"))
    manager.step(_position())
    manager.step(_position())
    assert venue.placed == [] and venue.position == D("0.700")


def test_resting_size_never_exceeds_the_venue_position() -> None:
    venue = RestingVenue(mark=D("105"), position=D("0.500"))
    report = _mgr(venue, MemoryStore()).step(_position())
    assert report.reason == "venue_position_mismatch" and venue.limits == []
    # Position equal to the legs but one live order already counted: no extra order.
    full = RestingVenue(mark=D("105"))
    manager = _mgr(full, MemoryStore())
    manager.step(_position())
    assert full.resting_size() <= abs(full.position)


def test_a_placement_failure_pages_and_that_leg_falls_back_to_the_cycle_check() -> None:
    venue = RestingVenue(mark=D("111"), fail_limit=True)
    report = _mgr(venue, MemoryStore()).step(_position())
    assert report.alerts == ("resting_target_place_failed",)
    assert [p[0] for p in venue.placed] == [_client("t1")]  # today's market close for TP1


def test_a_placement_whose_response_was_lost_is_not_also_closed_at_market() -> None:
    venue = RestingVenue(mark=D("111"), land_then_fail=True)
    report = _mgr(venue, MemoryStore()).step(_position())
    assert "resting_target_place_failed" in report.alerts
    assert venue.placed == []  # the order landed; the leg is covered


@pytest.mark.parametrize("hold", ["kill_switch_active", "worker_paused", "daily_loss_lock"])
def test_a_risk_hold_does_not_stop_resting_targets_but_still_blocks_market_closes(
    hold: str,
) -> None:
    venue = RestingVenue(mark=D("111"))
    report = _mgr(venue, MemoryStore(), hold=hold).step(_position())
    assert len(venue.limits) == 4 and venue.placed == []
    assert report.status == "held" and report.reason == hold


def test_an_unreadable_hold_gate_places_nothing() -> None:
    venue = RestingVenue(mark=D("105"))
    report = _mgr(venue, MemoryStore(), hold="hold_state_unavailable").step(_position())
    assert report.status == "held" and venue.limits == [] and venue.calls == []


def test_replacements_are_capped_per_leg() -> None:
    venue = RestingVenue(mark=D("105"))
    manager = _mgr(venue, MemoryStore())
    for _ in range(5):  # something keeps cancelling our orders
        manager.step(_position())
        for order_id, order in list(venue.orders.items()):
            if order.state == "live":
                venue.cancel_closing_order(order_id)
    assert len(venue.limits) == 12  # 4 legs x attempts n0..n2, then the cap
    assert max(int(c[-1]) for c, _, _ in venue.limits) == 2
    report = manager.step(_position())
    assert "resting_target_place_failed" in report.alerts


def test_flag_off_places_no_limit_and_behaves_as_before() -> None:
    on_off = RestingVenue(mark=D("111"))
    plain = SimVenue(mark=D("111"))
    _mgr(on_off, MemoryStore(), on=False).step(_position())
    GovernedDemoPartialExitManager(
        settings=_settings(), venue=plain, store=MemoryStore(), hold=lambda o: None
    ).step(_position())
    assert on_off.limits == [] and on_off.placed == plain.placed
    assert on_off.calls == plain.calls


# The BloFin adapter.


def _resting_adapter(routes: dict[str, Any], **kwargs: Any):
    venue, recorder, identity = _adapter(routes, **kwargs)
    venue._plan.instrument_rules = SimpleNamespace(tick_size=D("0.1"))
    return venue, recorder, identity


LIMIT_ID = GovernedDemoPartialExitManager.close_client_id(COMMAND, "r1", 0)


def test_adapter_rests_a_reduce_only_limit_on_the_closing_side() -> None:
    venue, recorder, identity = _resting_adapter(
        {"/api/v1/trade/order": [{"orderId": "o1", "clientOrderId": LIMIT_ID, "code": "0"}]}
    )
    assert (
        venue.place_reduce_only_limit(
            client_order_id=LIMIT_ID, side="sell", size=D("0.300"), price=D("110.04")
        )
        == "o1"
    )
    identity.assert_called_once_with()
    method, path, _params, body = recorder.requests[-1]
    assert (method, path) == ("POST", "/api/v1/trade/order")
    assert body == {
        "instId": "BTC-USDT",
        "marginMode": "isolated",
        "positionSide": "net",
        "side": "sell",
        "orderType": "limit",
        "price": "110.0",  # long: off-tick rounds down toward the entry
        "size": "0.300",
        "reduceOnly": "true",
        "clientOrderId": LIMIT_ID,
    }


@pytest.mark.parametrize(
    "kwargs",
    [
        {"side": "buy"},
        {"size": D("0")},
        {"price": D("0")},
        {"client_order_id": "pe1t1n0"},  # a market-close id is not a resting id
    ],
)
def test_adapter_refuses_a_bad_resting_target_before_any_request(kwargs: dict[str, Any]) -> None:
    venue, recorder, _ = _resting_adapter({})
    args: dict[str, Any] = {
        "client_order_id": LIMIT_ID, "side": "sell", "size": D("1"), "price": D("110"),
    }  # fmt: skip
    args.update(kwargs)
    with pytest.raises(ValueError):
        venue.place_reduce_only_limit(**args)
    assert recorder.requests == []


def test_adapter_cancels_only_a_live_resting_target_it_read_as_ours() -> None:
    prefix = GovernedDemoPartialExitManager.client_prefix(COMMAND)
    venue, recorder, _ = _resting_adapter(
        {
            "/api/v1/trade/orders-pending": [
                {
                    "orderId": "o1",
                    "clientOrderId": LIMIT_ID,
                    "side": "sell",
                    "size": "0.3",
                    "filledSize": "0",
                    "reduceOnly": "true",
                    "state": "live",
                },
                {
                    "orderId": "o2",
                    "clientOrderId": prefix + "t2n0",
                    "side": "sell",
                    "size": "0.2",
                    "filledSize": "0",
                    "reduceOnly": "true",
                    "state": "live",
                },
            ],
            "/api/v1/trade/orders-history": [],
            "/api/v1/trade/cancel-order": [{"orderId": "o1", "code": "0"}],
        }
    )
    with pytest.raises(ValueError):
        venue.cancel_closing_order("o1")  # not read yet
    venue.closing_orders(prefix)
    for foreign in ("o2", "nope"):  # a market close, an unknown order
        with pytest.raises(ValueError):
            venue.cancel_closing_order(foreign)
    venue.cancel_closing_order("o1")
    method, path, _params, body = recorder.requests[-1]
    assert (method, path, body) == (
        "POST", "/api/v1/trade/cancel-order", {"instId": "BTC-USDT", "orderId": "o1"}
    )  # fmt: skip


def test_adapter_refuses_a_non_demo_host_for_resting_targets() -> None:
    client = Mock(base_url="https://openapi.blofin.com")
    identity = Mock()
    venue = BloFinDemoReduceOnlyVenue(client, plan=_plan_stub(), require_identity=identity)
    with pytest.raises(ValueError):
        venue.place_reduce_only_limit(
            client_order_id=LIMIT_ID, side="sell", size=D("1"), price=D("110")
        )
    with pytest.raises(ValueError):
        venue.cancel_closing_order("o1")
    client.request.assert_not_called()
    identity.assert_not_called()


# The setting.


def test_setting_defaults_off_and_accepts_only_true_or_false() -> None:
    assert Settings(_env_file=None).governed_demo_ladder_resting_targets is False  # type: ignore[call-arg]
    on = Settings(_env_file=None, governed_demo_ladder_resting_targets="true")  # type: ignore[call-arg]
    assert on.governed_demo_ladder_resting_targets is True
    with pytest.raises(pydantic.ValidationError):
        Settings(_env_file=None, governed_demo_ladder_resting_targets="yes")  # type: ignore[call-arg]

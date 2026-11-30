"""Audit H-3 (1 Dec): a ladder entry whose fill cannot be split still gets its stop.

A partly filled, then cancelled entry can leave a size that is not a lot multiple.
The ladder is refused, the kill switch arms and the owner is told, but the entry
has no attached stop. The whole position is now guarded at the plan's stop: the
BloFin backup stop (flag on) and the bot's own reduce-only close once crossed.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.providers.exchange.governed_blofin import DemoFill
from tests import test_audit_h3_ladder_stop as h3
from tests.test_audit_h3_ladder_stop import World
from tests.test_partial_exit_demo import T0

ODD = Decimal("0.0105")  # not a multiple of the 0.001 lot
HELD = "demo_ladder_unmanageable_operator_hold"


def _fill_exactly(venue, order_id: str) -> None:
    # The shared simulator rounds fills to 0.001; an odd lot needs the exact size.
    from app.services.partial_exits.demo import VenueCloseOrder

    order = venue.orders[order_id]
    venue.position -= order.size
    venue.orders[order_id] = VenueCloseOrder(
        order_id, order.client_order_id, order.side, order.size, order.size, True, "filled"
    )


def _odd_world(monkeypatch: pytest.MonkeyPatch, *, backup: bool = True) -> World:
    monkeypatch.setattr(
        h3, "FILLS", (DemoFill("ord-1:t1", ODD, Decimal("100"), T0, Decimal("0"), "USDT"),)
    )
    world = World(monkeypatch)
    world.settings = world.settings.model_copy(update={"governed_demo_ladder_backup_stop": backup})
    world.loop._settings = world.settings
    world.plan.risk_and_exits.stop = SimpleNamespace(value=Decimal("95"))
    world.venue.position = ODD
    world.venue.settle = lambda order_id, **_k: _fill_exactly(world.venue, order_id)  # type: ignore[method-assign]
    return world


def test_unsplittable_fill_gets_the_whole_position_backup_stop(monkeypatch) -> None:
    world = _odd_world(monkeypatch)
    assert world.reconcile() == HELD
    assert len(world.armed) == 1  # the owner is still told
    assert world.venue.backup_calls == [("place", Decimal("95"))]
    assert world.venue.placed == []  # nothing is closed while the stop is not crossed
    assert world.entry_venues == [h3.ENTRY_CLIENT_ID]


def test_repeat_cycle_places_nothing_new(monkeypatch) -> None:
    world = _odd_world(monkeypatch)
    world.reconcile()
    world.reconcile()
    world.reconcile()
    assert world.venue.backup_calls == [("place", Decimal("95"))]
    assert world.venue.placed == []


def test_crossed_stop_closes_the_whole_position_once_under_the_kill_switch(monkeypatch) -> None:
    world = _odd_world(monkeypatch)
    world.venue.mark = Decimal("90")
    world.reconcile()
    assert [(side, size) for _i, side, size in world.venue.placed] == [("sell", ODD)]
    assert world.venue.backup_calls == []  # the bot closes; no backup stop is needed
    world.reconcile()  # flat now
    assert len(world.venue.placed) == 1


def test_a_live_close_blocks_a_second_one(monkeypatch) -> None:
    world = _odd_world(monkeypatch)
    world.venue.mark = Decimal("90")
    world.venue.defer = True
    world.reconcile()
    world.reconcile()
    assert len(world.venue.placed) == 1


def test_backup_stop_failure_pages(monkeypatch) -> None:
    world = _odd_world(monkeypatch)
    world.venue.fail_backup = True
    assert world.reconcile() == HELD
    assert len(world.armed) == 1
    assert world.page_problems() == ["backup_stop_failed"]


def test_close_failure_pages(monkeypatch) -> None:
    world = _odd_world(monkeypatch)
    world.venue.mark = Decimal("90")
    world.venue.fail_place = True
    assert world.reconcile() == HELD
    assert world.page_problems() == ["close_place_failed"]


def test_flag_off_places_no_backup_stop_but_the_bot_stop_still_closes(monkeypatch) -> None:
    world = _odd_world(monkeypatch, backup=False)
    world.reconcile()
    assert world.venue.backup_calls == [] and world.venue.placed == []
    assert world.entry_venues == [None]  # no entry identity, as before
    world.venue.mark = Decimal("90")
    world.reconcile()
    assert [size for _i, _s, size in world.venue.placed] == [ODD]


def test_no_fill_means_nothing_to_guard(monkeypatch) -> None:
    world = _odd_world(monkeypatch)
    world.facts.clear()
    monkeypatch.setattr(h3, "FILLS", ())
    world.reconcile()
    assert world.venue.backup_calls == [] and world.venue.placed == []


def test_a_splittable_fill_takes_the_normal_ladder_path(monkeypatch) -> None:
    world = World(monkeypatch)
    world.venue.mark = Decimal("110")  # TP1
    world.reconcile()
    assert [size for _i, _s, size in world.venue.placed] == [Decimal("0.300")]
    assert world.venue.backup_calls == [("place", Decimal("95"))]
    assert world.armed == [] and world.pages == []

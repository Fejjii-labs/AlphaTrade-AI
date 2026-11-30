"""The bot's stop and BloFin's backup stop can both fire (audit M-2).

A stepped-exit trade has two stops: the bot's own market reduce-only close when
the mark crosses the stop, and the BloFin backup stop (``size`` -1, reduce-only).
Both only reduce, so neither can flip the position. Against a simulated venue:

- BloFin closes first: the bot places nothing (it reads a flat position), or its
  close is refused after the read; the report says so and the position stays flat;
- the bot closes first: the manager reports closed and sends nothing more, and a
  later BloFin stop finds nothing to close;
- each closes part of the remainder (BloFin's venue either caps or refuses the
  bot's reduce-only close): the position never goes past flat, the manager holds
  on the mismatch, and the bot closes only what is left on its side.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

import pytest

from tests.test_ladder_backup_stop import BackupVenue, _manager
from tests.test_partial_exit_demo import MemoryStore, _client, _position

STOP_CROSSED = Decimal("94")  # the long's stop is 95


@dataclass
class RacingVenue(BackupVenue):
    """BackupVenue where BloFin's stop can fire between the bot's read and its close."""

    race_quantity: Decimal | None = None
    race_outcome: Literal["cap", "reject"] = "cap"

    def blofin_stop_fires(self, quantity: Decimal | None = None) -> Decimal:
        """BloFin's reduce-only stop closes up to ``quantity`` (default: all) of ours."""

        closed = min(quantity if quantity is not None else abs(self.position), abs(self.position))
        self.position += -closed if self.long else closed
        return closed

    def place_reduce_only_market(self, *, client_order_id: str, side: str, size: Decimal) -> str:
        if self.race_quantity is not None:
            quantity, self.race_quantity = self.race_quantity, None
            self.blofin_stop_fires(quantity)
            if self.race_outcome == "reject" or self.position == 0:
                self.calls.append(("place", client_order_id))
                raise RuntimeError("reduce-only close refused: nothing to reduce")
            size = min(size, abs(self.position))  # reduce-only is capped at the position
        return super().place_reduce_only_market(
            client_order_id=client_order_id, side=side, size=size
        )


def _protected_manager(venue: RacingVenue):
    """A manager that has already placed the backup stop at 95 (mark above it)."""

    store = MemoryStore()
    manager = _manager(venue, store)
    first = manager.step(_position())
    assert first.status == "managed" and venue.backup_calls == [("place", Decimal("95"))]
    return manager


def _flat_or_long(venue: RacingVenue) -> bool:
    return Decimal("0") <= venue.position <= Decimal("1.000")


def test_blofin_closes_first_and_the_bot_places_nothing() -> None:
    venue = RacingVenue(mark=Decimal("105"))
    manager = _protected_manager(venue)
    venue.mark = STOP_CROSSED
    assert venue.blofin_stop_fires() == Decimal("1.000")
    report = manager.step(_position())
    assert (report.status, report.reason) == ("held", "venue_position_mismatch")
    assert report.placed == () and report.alerts == ()
    assert venue.placed == [] and venue.position == 0


def test_blofin_closes_between_the_bot_read_and_its_close() -> None:
    venue = RacingVenue(mark=Decimal("105"))
    manager = _protected_manager(venue)
    venue.mark = STOP_CROSSED
    venue.race_quantity = Decimal("1.000")  # BloFin fires after the bot read the position
    report = manager.step(_position())
    # The refused close is only an alert; nothing is recorded as filled.
    assert report.alerts == ("close_place_failed",) and report.placed == ()
    assert venue.placed == [] and venue.fills == [] and venue.position == 0
    later = manager.step(_position())
    assert (later.status, later.reason) == ("held", "venue_position_mismatch")
    assert later.placed == () and venue.placed == [] and venue.position == 0


def test_the_bot_closes_first_and_a_later_blofin_stop_finds_nothing() -> None:
    venue = RacingVenue(mark=Decimal("105"))
    manager = _protected_manager(venue)
    venue.mark = STOP_CROSSED
    closing = manager.step(_position())
    assert closing.placed == (_client("x"),)
    assert venue.placed == [(_client("x"), "sell", Decimal("1.000"))] and venue.position == 0
    assert venue.blofin_stop_fires() == 0  # nothing left for BloFin's stop to reduce
    assert venue.position == 0
    done = manager.step(_position())
    assert done.status == "closed" and done.placed == ()
    assert len(venue.placed) == 1
    assert venue.backup_calls == [("place", Decimal("95"))]  # not moved after the close


@pytest.mark.parametrize("outcome", ["cap", "reject"])
def test_a_split_close_never_flips_and_the_bot_closes_only_its_remainder(
    outcome: Literal["cap", "reject"],
) -> None:
    venue = RacingVenue(mark=Decimal("105"), race_outcome=outcome)
    manager = _protected_manager(venue)
    venue.mark = STOP_CROSSED
    venue.race_quantity = Decimal("0.400")  # BloFin closes 0.4 first
    first = manager.step(_position())
    assert _flat_or_long(venue)
    if outcome == "cap":
        # The bot's 1.0 close is capped to the 0.6 BloFin left.
        assert first.placed == (_client("x"),)
        assert venue.placed == [(_client("x"), "sell", Decimal("0.600"))]
    else:
        assert first.alerts == ("close_place_failed",) and venue.placed == []
        assert venue.position == Decimal("0.600")
    # The recorded remainder (1.0 or 0.4) no longer matches the venue: hold, and
    # never close more than is on our side.
    for _ in range(3):
        report = manager.step(_position())
        assert _flat_or_long(venue)
        assert all(size <= Decimal("1.000") for _cid, _side, size in venue.placed)
        assert report.status in {"held", "closed"}
    assert venue.position == 0
    assert sum(size for _cid, _side, size in venue.placed) <= Decimal("0.600")


# Trigger price type (audit M-2). The audit could not tell which price BloFin's stop
# triggers on when the request names none. The only evidence in the repo is the demo
# recording of 27 Nov 2026: every stop row it holds reads ``slTriggerPriceType: "last"``,
# the same price the bot compares against (the ticker's ``last``). The recording holds
# the response field only; no request parameter name is documented or recorded, so the
# adapter must not send one. These tests pin both facts; revisit if a request is recorded.


def test_recorded_demo_stops_trigger_on_the_last_price_the_bot_compares_against() -> None:
    import json
    from pathlib import Path

    fixture = Path(__file__).parent / "fixtures" / "blofin_demo_recorded" / "responses.json"
    rows = json.loads(fixture.read_text())["_endpoints"]["tpsl_history"]["response"]["data"]
    stops = [row for row in rows if row.get("slTriggerPrice")]
    assert stops, "the recording holds no stop rows"
    assert {row["slTriggerPriceType"] for row in stops} == {"last"}


def test_the_backup_stop_requests_send_no_unverified_price_type_field() -> None:
    from decimal import Decimal

    from tests.test_ladder_backup_stop import _backup_adapter

    venue, recorder, _ = _backup_adapter(
        {
            "/api/v1/trade/order-tpsl": [{"tpslId": "t9", "code": "0"}],
            "/api/v1/trade/amend-tpsl": [{"tpslId": "t9", "code": "0"}],
        }
    )
    venue.place_backup_stop(Decimal("95.1"))
    venue.amend_backup_stop("t9", Decimal("100.5"))
    for _method, _path, _params, body in recorder.requests:
        assert not [key for key in body if "pricetype" in key.lower()]

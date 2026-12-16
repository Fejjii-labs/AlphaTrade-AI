"""Audit C6-03: the fill content hash must not depend on the machine's timezone.

A fill instant can reach ``fill_content_hash`` as an aware UTC value (the write
path), as a naive value (SQLite drops tzinfo on read-back) or as an aware value in
the database session's zone (PostgreSQL returns ``timestamptz`` in the session
``TimeZone``, which on a developer machine is usually the local zone). All of them
are the same instant and must give the same digest under any process ``TZ``.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from app.services.canonical_serialization import canonical_sha256
from app.services.execution_fills import fill_content_hash

pytestmark = pytest.mark.skipif(not hasattr(time, "tzset"), reason="time.tzset is POSIX-only")

ZONES = ("UTC", "Africa/Tunis", "America/New_York")
# 2026-07-15 is inside New York DST (UTC-4); 2026-01-15 is outside it (UTC-5).
INSTANTS = (
    datetime(2026, 7, 15, 14, 30, 0, 123456, tzinfo=UTC),
    datetime(2026, 1, 15, 23, 30, 0, tzinfo=UTC),
)


@pytest.fixture
def process_tz() -> Iterator[object]:
    """Switch the process timezone; restore the original value afterwards."""

    original = os.environ.get("TZ")

    def set_tz(name: str) -> None:
        os.environ["TZ"] = name
        time.tzset()

    try:
        yield set_tz
    finally:
        if original is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = original
        time.tzset()


def _hash(occurred_at: datetime) -> str:
    return fill_content_hash(
        receipt_id="11111111-1111-4111-8111-111111111111",
        command_id="22222222-2222-4222-8222-222222222222",
        venue_source="blofin_demo",
        source_fill_identity="trade-1",
        quantity=Decimal("0.010"),
        price=Decimal("65000.5"),
        unit="CONTRACTS",
        occurred_at=occurred_at,
    )


def _utc_reference(instant: datetime) -> str:
    """The digest stored today for an aware UTC instant (servers run in UTC)."""

    return canonical_sha256(
        {
            "receipt_id": "11111111-1111-4111-8111-111111111111",
            "command_id": "22222222-2222-4222-8222-222222222222",
            "venue_source": "blofin_demo",
            "source_fill_identity": "trade-1",
            "quantity": "0.010",
            "price": "65000.5",
            "unit": "CONTRACTS",
            "occurred_at": instant.isoformat(),
        }
    )


@pytest.mark.parametrize("instant", INSTANTS, ids=["inside_dst", "outside_dst"])
@pytest.mark.parametrize("zone", ZONES)
def test_fill_hash_is_identical_in_every_process_timezone(
    process_tz: object, zone: str, instant: datetime
) -> None:
    expected = _utc_reference(instant)
    process_tz(zone)  # type: ignore[operator]

    representations = {
        "aware_utc": instant,
        # SQLite read-back: the UTC wall clock without tzinfo, taken as UTC.
        "naive_utc": instant.replace(tzinfo=None),
        # PostgreSQL read-back in a session whose TimeZone is the machine zone.
        "aware_process_local": instant.astimezone(),
        "aware_named_zone": instant.astimezone(ZoneInfo(zone)),
        "aware_tunis": instant.astimezone(ZoneInfo("Africa/Tunis")),
        "aware_new_york": instant.astimezone(ZoneInfo("America/New_York")),
    }
    digests = {name: _hash(value) for name, value in representations.items()}

    assert digests == dict.fromkeys(representations, expected)


def test_fill_hash_keeps_the_stored_utc_bytes() -> None:
    """Already-UTC inputs keep the exact pre-fix digest, so stored hashes stay valid."""

    instant = datetime(2026, 7, 15, 14, 30, tzinfo=UTC)
    assert _hash(instant) == _utc_reference(instant)
    assert instant.isoformat() == "2026-07-15T14:30:00+00:00"

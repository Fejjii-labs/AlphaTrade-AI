"""BloFin's live fills and orders history ignore ``begin``/``end`` (measured 2026-12-01).

The shared mirror read stops once a page reaches rows older than ``begin`` and
keeps only rows inside the window, so a long account history no longer runs
into the page cap on every cycle.
"""

from __future__ import annotations

from typing import Any

from app.services.blofin_demo_manual_mirror import _history_pages

_FILLS = "/api/v1/trade/fills-history"
_ORDERS = "/api/v1/trade/orders-history"
_HISTORY = "/api/v1/account/positions-history"

BEGIN = 1_000_000
END = 2_000_000


class _UnfilteredClient:
    """Serves the whole history newest first, ignoring ``begin``/``end`` like live BloFin."""

    def __init__(self, times: list[int], *, id_key: str, time_key: str) -> None:
        self.rows = [
            {id_key: f"r{index}", time_key: str(when), "instId": "BTC-USDT"}
            for index, when in enumerate(sorted(times, reverse=True))
        ]
        self.id_key = id_key
        self.calls = 0
        self.params: list[dict[str, Any]] = []

    def request(self, method: str, path: str, *, params: dict[str, Any], signed: bool) -> Any:
        assert method == "GET" and signed
        self.calls += 1
        self.params.append(dict(params))
        start = 0
        if "after" in params:
            start = (
                next(i for i, row in enumerate(self.rows) if row[self.id_key] == params["after"])
                + 1
            )
        return [dict(row) for row in self.rows[start : start + int(params["limit"])]]


def _times(inside: int, older: int) -> list[int]:
    # ``inside`` rows inside the window, ``older`` rows before ``begin``.
    return [END - 1 - i for i in range(inside)] + [BEGIN - 1 - i for i in range(older)]


def test_fills_read_stops_at_the_first_page_older_than_the_window() -> None:
    client = _UnfilteredClient(_times(150, 6000), id_key="tradeId", time_key="ts")
    rows, capped = _history_pages(client, _FILLS, str(BEGIN), str(END), max_pages=40)
    assert capped is False
    assert client.calls == 2  # page 2 reaches before ``begin``; no further pages
    assert len(rows) == 150
    assert all(BEGIN <= int(row["ts"]) <= END for row in rows)


def test_orders_read_uses_create_time_and_drops_rows_outside_the_window() -> None:
    client = _UnfilteredClient(_times(30, 500), id_key="orderId", time_key="createTime")
    rows, capped = _history_pages(client, _ORDERS, str(BEGIN), str(END), max_pages=40)
    assert capped is False and client.calls == 1 and len(rows) == 30


def test_a_window_with_more_rows_than_the_cap_still_reports_the_cap() -> None:
    client = _UnfilteredClient(_times(450, 100), id_key="tradeId", time_key="ts")
    rows, capped = _history_pages(client, _FILLS, str(BEGIN), str(END), max_pages=3)
    assert capped is True and client.calls == 3 and len(rows) == 300


def test_rows_without_a_readable_time_are_kept_and_never_stop_the_read() -> None:
    client = _UnfilteredClient(_times(120, 0), id_key="tradeId", time_key="ts")
    for row in client.rows[:5]:
        row["ts"] = "not-a-time"
    rows, capped = _history_pages(client, _FILLS, str(BEGIN), str(END), max_pages=40)
    assert capped is False and len(rows) == 120


def test_positions_history_is_not_filtered_client_side() -> None:
    # Positions history honours ``begin``/``end`` at the venue; the read keeps what it is given.
    client = _UnfilteredClient(_times(20, 30), id_key="historyId", time_key="updateTime")
    rows, capped = _history_pages(client, _HISTORY, str(BEGIN), str(END), max_pages=40)
    assert capped is False and len(rows) == 50


def test_every_request_still_sends_the_documented_window() -> None:
    client = _UnfilteredClient(_times(150, 200), id_key="tradeId", time_key="ts")
    _history_pages(client, _FILLS, str(BEGIN), str(END), max_pages=40)
    assert all(p["begin"] == str(BEGIN) and p["end"] == str(END) for p in client.params)

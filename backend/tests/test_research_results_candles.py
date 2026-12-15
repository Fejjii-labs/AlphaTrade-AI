"""Research -> Results comparison charts read candles through the Day review candle route.

The lab's trades are from 2023-2025, so the route must serve a historical window unchanged and
keep its bound (at most 500 closed candles per read). No network: the reader is replaced.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.api.routes import research_day_review as routes
from app.core.config import Settings
from app.core.errors import ValidationAppError
from app.services import day_review
from app.services.day_review_sim import Candle

OWNER: Any = SimpleNamespace(is_guest_sandbox=False)
GUEST: Any = SimpleNamespace(is_guest_sandbox=True)
START = datetime(2024, 3, 4, 8, 0, tzinfo=UTC)  # a 4h boundary


def _candle(start: datetime, minutes: int) -> Candle:
    return Candle(
        start,
        start + timedelta(minutes=minutes),
        Decimal("100"),
        Decimal("101"),
        Decimal("99"),
        Decimal("100.5"),
    )


@pytest.mark.parametrize(
    ("timeframe", "minutes", "candles"),
    [("15m", 15, 480), ("30m", 30, 480), ("1h", 60, 480), ("4h", 240, 480)],
)
def test_a_historical_window_is_read_unchanged(
    monkeypatch: pytest.MonkeyPatch, timeframe: str, minutes: int, candles: int
) -> None:
    seen: list[tuple[str, str, datetime, datetime]] = []

    def reader(_settings: Settings) -> Any:
        def read(symbol: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
            seen.append((symbol, interval, start, end))
            return [_candle(start, minutes)]

        return read

    monkeypatch.setattr(routes, "binance_candle_reader", reader)
    end = START + timedelta(minutes=minutes * candles)
    symbol = f"HIST{minutes}USDT"  # its own cache entry
    body = routes.get_day_review_candles(
        OWNER,
        symbol=symbol,
        timeframe=timeframe,  # type: ignore[arg-type]
        start=START,
        end=end,
    )
    assert seen == [(symbol, timeframe, START, end)]  # 2024, not clipped to "now"
    assert body.sample is False and body.source == day_review.CANDLE_SOURCE
    assert body.candles[0].time == int(START.timestamp()) and body.candles[0].close == 100.5


def test_a_window_over_500_candles_is_refused_before_any_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def reader(_settings: Settings) -> Any:
        raise AssertionError("an oversized window must not reach the reader")

    monkeypatch.setattr(routes, "binance_candle_reader", reader)
    with pytest.raises(ValidationAppError):
        routes.get_day_review_candles(
            OWNER,
            symbol="BTCUSDT",
            timeframe="15m",
            start=START,
            end=START + timedelta(minutes=15 * 501),
        )


def test_a_guest_never_reads_real_historical_candles(monkeypatch: pytest.MonkeyPatch) -> None:
    def reader(_settings: Settings) -> Any:
        raise AssertionError("a guest must never read real candles")

    monkeypatch.setattr(routes, "binance_candle_reader", reader)
    body = routes.get_day_review_candles(
        GUEST, symbol="BTCUSDT", timeframe="1h", start=START, end=START + timedelta(hours=24)
    )
    # The Results page hides its chart when it sees this flag.
    assert body.sample is True and body.source == "synthetic_sample"


def test_the_binance_reader_asks_for_the_historical_time_range(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[tuple[str, dict[str, Any]]] = []

    class FakeClient:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        def get_json(self, path: str, params: dict[str, Any]) -> list[list[Any]]:
            requests.append((path, params))
            first = int(START.timestamp() * 1000)
            return [[first + i * 900_000, "100", "101", "99", "100.5"] for i in range(4)]

        def close(self) -> None:
            pass

    import app.market_contracts.adapters.http as http

    monkeypatch.setattr(http, "ReadOnlyHttpGetClient", FakeClient)
    from app.core.config import Settings

    # The reader now goes through the shared Binance pool, which reads the weight settings.
    settings: Any = Settings(market_data_futures_base_url="https://example.invalid")
    end = START + timedelta(hours=1)
    candles = day_review.binance_candle_reader(settings)("BTCUSDT", "15m", START, end)
    assert len(candles) == 4 and candles[0].interval_start == START
    assert candles[-1].interval_end == end
    assert requests == [
        (
            "/fapi/v1/klines",
            {
                "symbol": "BTCUSDT",
                "interval": "15m",
                "startTime": int(START.timestamp() * 1000),
                "endTime": int(end.timestamp() * 1000) - 1,
                "limit": 6,  # only the 4 missing candles plus 2 (Binance weight is by limit)
            },
        )
    ]

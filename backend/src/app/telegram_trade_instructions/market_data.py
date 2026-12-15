"""Exchange data for Telegram market conditions: one venue per snapshot, cached per coin.

Binance USD-M is the primary venue, Bybit linear the secondary (AT-ADR-068/153):
a snapshot is read whole from one venue. A ban, rate limit, closed gate or
unreachable primary (the same switch errors as ``FailoverPerpetualSource``)
drops everything read from it in that pass and reads the whole snapshot from
Bybit; nothing is ever combined across venues. Other errors leave that metric
unavailable on the venue that answered.

Every Binance read goes through ``ReadOnlyHttpGetClient`` with the process
evidence pool's weight budget and ban pause, and the process REST gate
(``binance_rest_gate``): a closed gate raises before anything is sent. Reads are
spaced (``min_request_interval``), one coin at a time, and deduplicated per
coin, so many instructions on one coin cost the same as one.

The background thread refreshes only coins with a tracked condition, every
``refresh_seconds``. The candle-close evaluation reads the cache only; it never
waits on the network. A "now" entry may read once on demand (``check_now``).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol
from uuid import UUID

import structlog

from app.core.config import Settings
from app.market_contracts.errors import (
    MarketContractError,
    RateLimitedError,
    RegionalProviderFailureError,
    RetrievalBudgetExceededError,
    UpstreamBanError,
)
from app.telegram_trade_instructions.market_conditions import (
    FLOW_TIMEFRAME_MINUTES,
    OI_STEP_MINUTES,
    DataCheck,
    FlowCandle,
    MarketCondition,
    MarketConditionKind,
    MarketSnapshot,
    Needs,
    Point,
    check,
    covers,
    merge_needs,
    needs_for,
)

logger = structlog.get_logger(__name__)

SWITCH_ERRORS = (
    UpstreamBanError,
    RateLimitedError,
    RegionalProviderFailureError,
    RetrievalBudgetExceededError,
)

BINANCE_PATHS = frozenset(
    {
        "/fapi/v1/premiumIndex",
        "/futures/data/openInterestHist",
        "/futures/data/globalLongShortAccountRatio",
        "/fapi/v1/klines",
    }
)
BYBIT_PATHS = frozenset(
    {"/v5/market/tickers", "/v5/market/open-interest", "/v5/market/account-ratio"}
)
BYBIT_NO_FLOW = "Bybit's public candles have no buy/sell split (Binance is unavailable)"
UNREADABLE = "the exchange's answer was unreadable"
# An on-demand read reuses a snapshot this recent instead of reading again.
ON_DEMAND_REUSE = timedelta(seconds=20)


class UnsupportedMetricError(Exception):
    """The venue has no public data for this metric."""


class JsonGet(Protocol):
    def get_json(self, path: str, params: Mapping[str, str | int] | None = None) -> Any: ...


def _ms(value: object) -> datetime:
    if isinstance(value, bool) or not str(value).isdigit():
        raise ValueError("timestamp")
    return datetime.fromtimestamp(int(str(value)) / 1000, tz=UTC)


def _dec(value: object) -> Decimal:
    number = Decimal(str(value))
    if not number.is_finite():
        raise ValueError("number")
    return number


class BinanceReader:
    venue = "binance"

    def __init__(self, client: JsonGet) -> None:
        self._client = client

    def funding(self, symbol: str) -> Point:
        row = self._client.get_json("/fapi/v1/premiumIndex", {"symbol": symbol})
        if not isinstance(row, dict) or row.get("symbol") != symbol:
            raise ValueError("premiumIndex")
        return Point(at=_ms(row["time"]), value=_dec(row["lastFundingRate"]) * 100)

    def open_interest(self, symbol: str, points: int) -> tuple[Point, ...]:
        rows = self._client.get_json(
            "/futures/data/openInterestHist",
            {"symbol": symbol, "period": f"{OI_STEP_MINUTES}m", "limit": min(points, 500)},
        )
        if not isinstance(rows, list):
            raise ValueError("openInterestHist")
        out = [
            Point(at=_ms(r["timestamp"]), value=_dec(r["sumOpenInterest"]))
            for r in rows
            if isinstance(r, dict) and r.get("symbol") == symbol
        ]
        if len(out) != len(rows):
            raise ValueError("openInterestHist rows")
        return tuple(sorted(out, key=lambda p: p.at))

    def long_short(self, symbol: str) -> Point:
        rows = self._client.get_json(
            "/futures/data/globalLongShortAccountRatio",
            {"symbol": symbol, "period": f"{OI_STEP_MINUTES}m", "limit": 1},
        )
        if not isinstance(rows, list) or len(rows) != 1 or rows[0].get("symbol") != symbol:
            raise ValueError("globalLongShortAccountRatio")
        return Point(at=_ms(rows[0]["timestamp"]), value=_dec(rows[0]["longShortRatio"]))

    def flow(self, symbol: str, timeframe: str, candles: int) -> tuple[FlowCandle, ...]:
        # limit < 100 keeps the kline read at weight 1; one extra row is the forming one.
        rows = self._client.get_json(
            "/fapi/v1/klines", {"symbol": symbol, "interval": timeframe, "limit": candles + 1}
        )
        if not isinstance(rows, list):
            raise ValueError("klines")
        out: list[FlowCandle] = []
        for row in rows:
            if not isinstance(row, list) or len(row) < 10:
                raise ValueError("kline row")
            opened = _ms(row[0])
            closes = opened + timedelta(minutes=FLOW_TIMEFRAME_MINUTES[timeframe])
            if _ms(int(row[6]) + 1) != closes:
                raise ValueError("kline close time")
            volume, bought = _dec(row[5]), _dec(row[9])
            if volume < 0 or not 0 <= bought <= volume:
                raise ValueError("kline volume")
            out.append(FlowCandle(opened, closes, volume, bought))
        return tuple(out)


class BybitReader:
    venue = "bybit"
    _CATEGORY = "linear"

    def __init__(self, client: JsonGet) -> None:
        self._client = client

    def _result(self, path: str, params: dict[str, str | int]) -> tuple[list[Any], Any]:
        payload = self._client.get_json(path, {"category": self._CATEGORY, **params})
        if not isinstance(payload, dict):
            raise ValueError("bybit payload")
        code = str(payload.get("retCode", ""))
        if code == "10006":
            raise RateLimitedError("Bybit public perpetual source rate-limited the read.")
        if code != "0":
            raise RegionalProviderFailureError(f"Bybit returned retCode {code}.")
        result = payload.get("result")
        rows = result.get("list") if isinstance(result, dict) else None
        if not isinstance(rows, list):
            raise ValueError("bybit list")
        return rows, payload.get("time")

    def funding(self, symbol: str) -> Point:
        rows, at = self._result("/v5/market/tickers", {"symbol": symbol})
        if len(rows) != 1 or rows[0].get("symbol") != symbol:
            raise ValueError("tickers")
        return Point(at=_ms(at), value=_dec(rows[0]["fundingRate"]) * 100)

    def open_interest(self, symbol: str, points: int) -> tuple[Point, ...]:
        rows, _ = self._result(
            "/v5/market/open-interest",
            {"symbol": symbol, "intervalTime": f"{OI_STEP_MINUTES}min", "limit": min(points, 200)},
        )
        out = [Point(at=_ms(r["timestamp"]), value=_dec(r["openInterest"])) for r in rows]
        return tuple(sorted(out, key=lambda p: p.at))

    def long_short(self, symbol: str) -> Point:
        rows, _ = self._result(
            "/v5/market/account-ratio",
            {"symbol": symbol, "period": f"{OI_STEP_MINUTES}min", "limit": 1},
        )
        if len(rows) != 1 or rows[0].get("symbol") != symbol:
            raise ValueError("account-ratio")
        sell = _dec(rows[0]["sellRatio"])
        if sell <= 0:
            raise ValueError("sellRatio")
        return Point(at=_ms(rows[0]["timestamp"]), value=_dec(rows[0]["buyRatio"]) / sell)

    def flow(self, symbol: str, timeframe: str, candles: int) -> tuple[FlowCandle, ...]:
        raise UnsupportedMetricError(BYBIT_NO_FLOW)


class VenueReader(Protocol):
    venue: str

    def funding(self, symbol: str) -> Point: ...

    def open_interest(self, symbol: str, points: int) -> tuple[Point, ...]: ...

    def long_short(self, symbol: str) -> Point: ...

    def flow(self, symbol: str, timeframe: str, candles: int) -> tuple[FlowCandle, ...]: ...


class MarketConditionsFeed:
    """Per-coin snapshots for tracked conditions, refreshed on a paced background thread."""

    def __init__(
        self,
        readers: Sequence[VenueReader],
        *,
        refresh_seconds: float = 60.0,
        min_request_interval: float = 0.5,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not readers:
            raise ValueError("at least one venue")
        self._readers = tuple(readers)
        self._refresh_seconds = refresh_seconds
        self._interval = min_request_interval
        self._clock = clock
        self._monotonic = monotonic
        self._sleep = sleep
        self._lock = threading.Lock()
        self._fetch_lock = threading.Lock()  # one read pass at a time (no parallel bursts)
        self._tracked: dict[UUID, tuple[str, tuple[MarketCondition, ...]]] = {}
        self._cache: dict[str, MarketSnapshot] = {}
        self._last_send: float | None = None
        self._pending: set[str] = set()  # newly tracked coins to read ahead of the cadence
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.requests = 0

    # ---------------------------------------------------------------- tracking

    def track(self, key: UUID, coin: str, conditions: Sequence[MarketCondition]) -> None:
        with self._lock:
            self._tracked[key] = (coin.upper(), tuple(conditions))
            self._pending.add(coin.upper())
        self._wake.set()

    def untrack(self, key: UUID) -> None:
        with self._lock:
            self._tracked.pop(key, None)

    def untrack_all(self) -> None:
        with self._lock:
            self._tracked.clear()

    def tracked_needs(self) -> dict[str, Needs]:
        with self._lock:
            by_coin: dict[str, list[Needs]] = {}
            for coin, conditions in self._tracked.values():
                by_coin.setdefault(coin, []).append(needs_for(conditions))
        return {coin: merge_needs(items) for coin, items in sorted(by_coin.items())}

    # ---------------------------------------------------------------- reads

    def snapshot(self, coin: str) -> MarketSnapshot | None:
        with self._lock:
            return self._cache.get(coin.upper())

    def check(self, coin: str, conditions: Sequence[MarketCondition]) -> DataCheck:
        """Cache only (the candle-close path)."""

        return check(conditions, self.snapshot(coin), now=self._clock())

    def check_now(self, coin: str, conditions: Sequence[MarketCondition]) -> DataCheck:
        """For a "now" entry: reuse a recent snapshot that covers it, else read once."""

        coin = coin.upper()
        needs = needs_for(conditions)
        cached = self.snapshot(coin)
        if not (
            cached is not None
            and self._clock() - cached.fetched_at <= ON_DEMAND_REUSE
            and covers(cached, needs)
        ):
            tracked = self.tracked_needs().get(coin)
            self.refresh_coin(coin, needs if tracked is None else merge_needs([needs, tracked]))
        return self.check(coin, conditions)

    def refresh_once(self) -> int:
        """One pass over every coin with a tracked condition. Returns coins refreshed."""

        with self._lock:
            self._pending.clear()  # this pass reads them all
        done = 0
        for coin, needs in self.tracked_needs().items():
            if self._stop.is_set():
                break
            if not needs.empty and self.refresh_coin(coin, needs) is not None:
                done += 1
        return done

    def refresh_pending(self) -> int:
        """Read only the coins tracked since the last pass (a new instruction's own coin)."""

        with self._lock:
            pending, self._pending = self._pending, set()
        done = 0
        for coin, needs in self.tracked_needs().items():
            if self._stop.is_set():
                break
            if coin in pending and not needs.empty and self.refresh_coin(coin, needs) is not None:
                done += 1
        return done

    def refresh_coin(self, coin: str, needs: Needs) -> MarketSnapshot | None:
        """Read one coin's snapshot from the first venue that answers, whole."""

        with self._fetch_lock:
            for reader in self._readers:
                try:
                    snapshot = self._read(reader, coin, needs)
                except SWITCH_ERRORS as exc:
                    logger.warning(
                        "telegram_market_data_venue_failed",
                        venue=reader.venue,
                        coin=coin,
                        error_class=type(exc).__name__,
                    )
                    continue
                with self._lock:
                    self._cache[coin] = snapshot
                return snapshot
        logger.warning("telegram_market_data_unavailable", coin=coin)
        return None

    def _read(self, reader: VenueReader, coin: str, needs: Needs) -> MarketSnapshot:
        symbol = f"{coin}USDT"
        unavailable: dict[str, str] = {}
        values: dict[str, Any] = {}

        def read(kind: MarketConditionKind, slot: str, call: Callable[[], Any]) -> None:
            self._pace()
            try:
                values[slot] = call()
            except SWITCH_ERRORS:
                raise
            except UnsupportedMetricError as exc:
                unavailable[kind.value] = str(exc)
            except (
                MarketContractError,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                IndexError,
                InvalidOperation,
            ):
                unavailable[kind.value] = UNREADABLE

        if needs.funding:
            read(MarketConditionKind.FUNDING, "funding", lambda: reader.funding(symbol))
        if needs.oi_points:
            read(
                MarketConditionKind.OPEN_INTEREST,
                "oi",
                lambda: reader.open_interest(symbol, needs.oi_points),
            )
        if needs.long_short:
            read(MarketConditionKind.LONG_SHORT, "ls", lambda: reader.long_short(symbol))
        flows: dict[str, tuple[FlowCandle, ...]] = {}
        for timeframe, candles in needs.flows:
            if MarketConditionKind.CVD.value in unavailable:
                break
            read(
                MarketConditionKind.CVD,
                f"flow:{timeframe}",
                lambda tf=timeframe, n=candles: reader.flow(symbol, tf, n),  # type: ignore[misc]
            )
            if f"flow:{timeframe}" in values:
                flows[timeframe] = values[f"flow:{timeframe}"]
        fetched_at = self._clock()
        # The candle still forming at read time has partial volume: never cache it.
        flows = {
            tf: tuple(k for k in rows if k.close_time <= fetched_at) for tf, rows in flows.items()
        }
        return MarketSnapshot(
            coin=coin,
            venue=reader.venue,
            fetched_at=fetched_at,
            funding=values.get("funding"),
            open_interest=values.get("oi", ()),
            long_short=values.get("ls"),
            flows=flows,
            unavailable=unavailable,
        )

    def _pace(self) -> None:
        """At most one read every ``min_request_interval`` seconds, all coins together."""

        now = self._monotonic()
        if self._last_send is not None:
            wait = self._last_send + self._interval - now
            if wait > 0:
                self._sleep(wait)
                now += wait
        self._last_send = now
        self.requests += 1

    # ---------------------------------------------------------------- thread

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="telegram-market-data", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)
        self._thread = None

    def _run(self) -> None:
        full_at = self._monotonic()
        while not self._stop.is_set():
            try:
                if self._monotonic() >= full_at:
                    self.refresh_once()
                    full_at = self._monotonic() + self._refresh_seconds
                else:  # woken by a new instruction: its coin only, cadence unchanged
                    self.refresh_pending()
            except Exception:
                logger.error("telegram_market_data_refresh_failed", exc_info=True)
            self._wake.wait(max(0.0, full_at - self._monotonic()))
            self._wake.clear()


def build_market_conditions_feed(settings: Settings) -> MarketConditionsFeed | None:
    """Readers from the configured perpetual evidence venues; None without a live one."""

    from app.market_activation.profile import LIVE_MODES
    from app.market_contracts.adapters.bybit_usdt_perpetual import BYBIT_ALLOWED_HOSTS
    from app.market_contracts.adapters.evidence_pool import shared_binance_evidence_pool
    from app.market_contracts.adapters.http import ReadOnlyHttpGetClient

    mode = settings.perpetual_evidence_source.strip().lower()
    if mode not in LIVE_MODES:
        logger.warning("telegram_market_conditions_no_live_source", source=mode)
        return None
    timeout = settings.perpetual_evidence_timeout_seconds
    bybit = BybitReader(
        ReadOnlyHttpGetClient(
            base_url=settings.bybit_perpetual_base_url,
            timeout_seconds=timeout,
            allowed_hosts=BYBIT_ALLOWED_HOSTS,
            allowed_paths=BYBIT_PATHS,
            failure_label="Bybit USDT perpetual",
            weight_per_minute=120,
            fail_fast_rate_limits=True,
        )
    )
    readers: list[VenueReader] = []
    if mode.startswith("bybit"):
        readers.append(bybit)
    else:
        pool = shared_binance_evidence_pool(settings)
        readers.append(
            BinanceReader(
                ReadOnlyHttpGetClient(
                    base_url=settings.market_data_futures_base_url,
                    timeout_seconds=timeout,
                    allowed_paths=BINANCE_PATHS,
                    budget=pool.budget,
                    pause=pool.ban_gate,
                    fail_fast_rate_limits=True,
                )
            )
        )
        if settings.perpetual_evidence_secondary_source.strip().lower() == "bybit_usdt_perpetual":
            readers.append(bybit)
    return MarketConditionsFeed(
        readers, refresh_seconds=float(settings.telegram_market_conditions_refresh_seconds)
    )

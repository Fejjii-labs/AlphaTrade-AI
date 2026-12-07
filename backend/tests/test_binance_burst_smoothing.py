"""Binance USD-M burst smoothing: the 00:00 boundary and a startup, simulated offline.

Staging, 7 Dec 2026: 429s in bursts on hour/day boundaries (00:00:38-46,
00:30:41-58, then a 418 at 00:31:38) and right after a redeploy (08:57-08:59).
These tests replay those moments against fake clocks and a simulated exchange
that counts weight per minute for the whole outbound IP. No network.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.market_contracts.adapters.binance_rest_gate import BinanceRestGate
from app.market_contracts.adapters.binance_usdm import BinanceUsdmPerpetualSource
from app.market_contracts.adapters.closed_kline_cache import ClosedKlineCache
from app.market_contracts.adapters.http import ReadOnlyHttpGetClient, UpstreamPause
from app.market_contracts.adapters.public_read_cache import ShortTtlSingleflight
from app.market_contracts.adapters.request_budget import SlidingWeightBudget, request_weight
from app.market_contracts.catalog import catalog_for_symbols
from app.market_contracts.enums import VenueId
from app.market_contracts.errors import (
    FormingCandleError,
    RateLimitedError,
    SettlementGuardError,
    UpstreamBanError,
)
from app.market_contracts.first_slice import first_slice_identity
from app.market_contracts.identity import binance_usdm_perpetual, interval_timedelta
from app.schemas.common import Timeframe

SYMBOLS = ("BTCUSDT", "ETHUSDT", "ZECUSDT", "TAOUSDT", "HYPEUSDT")
MIDNIGHT = datetime(2026, 12, 7, 0, 0, tzinfo=UTC)
# Every watched interval closes at 00:00.
MONITOR_BARS = {Timeframe.M15: 100, Timeframe.H4: 30}
SCAN_BARS = {Timeframe.M30: 256, Timeframe.H1: 256, Timeframe.D1: 256}
IP_LIMIT = 2400


def _rows(timeframe: Timeframe, end_ms: int, limit: int) -> list[list[object]]:
    """``limit`` rows ending with the candle that is forming at ``end_ms``."""

    step = int(interval_timedelta(timeframe).total_seconds() * 1000)
    forming = end_ms // step * step
    rows: list[list[object]] = []
    for index in range(limit):
        start = forming - step * (limit - 1 - index)
        rows.append([start, "100", "101", "99", "100.5", "10", start + step - 1, "1000", 7])
    return rows


_INTERVALS = {"15m": Timeframe.M15, "30m": Timeframe.M30, "1h": Timeframe.H1}
_INTERVALS |= {"4h": Timeframe.H4, "1d": Timeframe.D1}


class _KlineExchange:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str, int]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        weight = request_weight(request.url.path, params)
        self.requests.append((params["symbol"], params["interval"], weight))
        timeframe = _INTERVALS[params["interval"]]
        return httpx.Response(
            200, json=_rows(timeframe, int(params["endTime"]), int(params["limit"]))
        )


def _boundary_round(
    sources: dict[str, BinanceUsdmPerpetualSource], at: datetime, bars: dict[Timeframe, int]
) -> None:
    """One read per symbol and interval, as the monitor and the scans do (fallback incl.)."""

    for symbol, source in sources.items():
        instrument = binance_usdm_perpetual(symbol)
        for timeframe, wanted in bars.items():
            identity = first_slice_identity(
                timeframe=timeframe, replay=False, is_live=True, instrument=instrument
            )
            for min_bars in (wanted, 1):  # the monitor retries a forming read with 1 bar
                try:
                    source.fetch_closed_ohlcv(
                        identity=identity,
                        instrument=instrument,
                        timeframe=timeframe,
                        min_final_bars=min_bars,
                        evaluated_at=at,
                    )
                    break
                except FormingCandleError:
                    continue


def _midnight_sources(
    exchange: _KlineExchange,
) -> dict[str, BinanceUsdmPerpetualSource]:
    shared = {
        "transport": httpx.MockTransport(exchange),
        "closed_kline_cache": ClosedKlineCache(),
        "kline_cache": ShortTtlSingleflight(ttl_seconds=10.0, max_entries=64),
    }
    return {
        symbol: BinanceUsdmPerpetualSource(
            catalog=catalog_for_symbols([symbol], venue=VenueId.BINANCE), **shared
        )
        for symbol in SYMBOLS
    }


@pytest.mark.parametrize("remember_guard", [True, False])
def test_midnight_admission_window_reads_each_close_once(
    remember_guard: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """00:00:00-00:00:59: monitor ticks every 10 s, scans every 15 s, all intervals closed.

    ``remember_guard=False`` replays the code before this change: every read in
    the window was sent, weighed, then dropped by the settlement guard.
    """

    if not remember_guard:
        monkeypatch.setattr(ClosedKlineCache, "settling", lambda *_a, **_k: False)
    exchange = _KlineExchange()
    sources = _midnight_sources(exchange)
    for second in range(0, 60, 10):
        _boundary_round(sources, MIDNIGHT + timedelta(seconds=second), MONITOR_BARS)
    for second in range(0, 60, 15):
        _boundary_round(sources, MIDNIGHT + timedelta(seconds=second), SCAN_BARS)
    in_window = sum(weight for _symbol, _interval, weight in exchange.requests)
    if remember_guard:
        # One read per symbol and interval meets the guard; the rest are refused
        # without a request until the window ends.
        assert len(exchange.requests) == len(SYMBOLS) * 5
        assert in_window == 45
    else:
        # 5 symbols x (6 monitor ticks x 2 intervals + 4 scans x 3 intervals) x
        # (read + 1-bar retry): 240 requests, all of them discarded.
        assert len(exchange.requests) == 240
        assert in_window == 330

    exchange.requests.clear()
    for at in (61, 71, 76, 91):  # after the window: monitor and scans share one read
        _boundary_round(sources, MIDNIGHT + timedelta(seconds=at), MONITOR_BARS | SCAN_BARS)
    for source in sources.values():
        source.close()
    # One confirmed pair per symbol and interval for the whole bar.
    assert len(exchange.requests) == 2 * len(SYMBOLS) * 5
    assert sum(weight for *_rest, weight in exchange.requests) == 90


class _Clock:
    """One fake monotonic clock; the wall clock moves with it."""

    def __init__(self, wall_start: datetime) -> None:
        self.mono = 1000.0
        self._wall0 = wall_start.timestamp()

    def now(self) -> float:
        return self.mono

    def wall(self) -> float:
        return self._wall0 + self.mono - 1000.0

    def sleep(self, seconds: float) -> None:
        self.mono += max(seconds, 0.0)


class _IpExchange:
    """Counts weight per calendar minute for the whole IP, like X-MBX-USED-WEIGHT-1M."""

    def __init__(self, clock: _Clock, foreign: Callable[[float], int]) -> None:
        self._clock = clock
        self._foreign = foreign
        self._ours: dict[int, int] = defaultdict(int)
        self.sent: list[tuple[float, int, int]] = []
        self.status: list[int] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        weight = request_weight(request.url.path, dict(request.url.params))
        wall = self._clock.wall()
        self._ours[int(wall // 60)] += weight
        used = self._foreign(wall) + self._ours[int(wall // 60)]
        self.sent.append((self._clock.now(), weight, used))
        self._clock.mono += 0.05  # round trip
        status = 429 if used > IP_LIMIT else 200
        self.status.append(status)
        return httpx.Response(status, json=[], headers={"X-MBX-USED-WEIGHT-1M": str(used)})


def _client(
    clock: _Clock, exchange: _IpExchange, gate: BinanceRestGate, budget: SlidingWeightBudget
) -> ReadOnlyHttpGetClient:
    return ReadOnlyHttpGetClient(
        base_url="https://fapi.binance.com",
        timeout_seconds=1.0,
        transport=httpx.MockTransport(exchange),
        rest_gate=gate,
        budget=budget,
        sleeper=clock.sleep,
        wall_clock=clock.wall,
        max_retries=0,
    )


def _startup_demand(base_ms: int) -> list[tuple[str, dict[str, str | int]]]:
    """A cold instance: 10 one-minute aggTrades catch-up spans, 5 kline intervals
    (confirmed pairs, 258 rows), funding and open interest, for each of 5 symbols."""

    demand: list[tuple[str, dict[str, str | int]]] = []
    for symbol in SYMBOLS:
        for span in range(10):
            start = base_ms - (10 - span) * 60_000
            window = {"symbol": symbol, "startTime": start, "endTime": start + 59_999}
            demand.append(("/fapi/v1/aggTrades", window | {"limit": 1000}))
        for interval in _INTERVALS:
            kline = {"symbol": symbol, "interval": interval, "limit": 258, "endTime": base_ms}
            demand += [("/fapi/v1/klines", kline), ("/fapi/v1/klines", kline)]
        demand.append(("/fapi/v1/fundingRate", {"symbol": symbol, "limit": 1}))
        demand.append(("/fapi/v1/openInterest", {"symbol": symbol}))
    return demand


def _peak(sent: list[tuple[float, int, int]], width: float, *, until: float | None = None) -> int:
    """Highest weight sent inside any window of ``width`` seconds (starting before ``until``)."""

    best = 0
    for start, _w, _u in sent:
        if until is not None and start >= until:
            break
        best = max(best, sum(w for at, w, _u in sent if start <= at < start + width))
    return best


def _run(
    client: ReadOnlyHttpGetClient,
    demand: list[tuple[str, dict[str, str | int]]],
    clock: _Clock,
) -> list[float]:
    """Send ``demand`` in order; return the wall times of reads refused (fail closed)."""

    refused: list[float] = []
    for path, params in demand:
        try:
            client.get_json(path, params)
        except RateLimitedError:
            refused.append(clock.wall())
    return refused


def test_startup_after_standby_ramps_and_stays_under_the_burst_bound() -> None:
    """Deploy overlap: the old instance, the API and neighbours hold 1 500 weight in this IP minute.

    The new instance opens reads at 08:58:05 after a 3 minute standby (so the
    process-start boot spacing is long gone) and has its whole cold start to read.
    """

    clock = _Clock(datetime(2026, 12, 7, 8, 58, 5, tzinfo=UTC))
    clock.mono += 180.0  # the standby
    reads_open = clock.now()
    old_minute = int(clock.wall() // 60)
    exchange = _IpExchange(clock, lambda wall: 1500 if int(wall // 60) == old_minute else 150)
    gate = BinanceRestGate(clock=clock.now, wall_clock=clock.wall, rng=lambda: 0.0)
    gate._started_at = 1000.0  # the boot ramp counted from process start, before the standby
    budget = SlidingWeightBudget(limit=1200, burst_share=0.3, _clock=clock.now)
    # What the coordinator does when the standby ends (``_reads_opened``).
    gate.restart_boot_ramp()
    budget.start_ramp(60.0, 0.5)
    demand = _startup_demand(int(clock.wall() * 1000))
    refused = _run(_client(clock, exchange, gate, budget), demand, clock)

    assert 429 not in exchange.status
    ramp_end = reads_open + 60.0
    # Ramp: half the 360-per-10-s burst cap and half the 1 200 minute budget.
    assert _peak(exchange.sent, 10.0, until=ramp_end - 10.0) <= 180
    assert sum(w for at, w, _u in exchange.sent if at < ramp_end) <= 600
    assert _peak(exchange.sent, 10.0) <= 360
    assert _peak(exchange.sent, 60.0) <= 1200
    # The IP stayed under the 2 000 soft limit. A read with no headroom left in the
    # old instance's minute failed closed instead of being sent.
    assert max(used for *_rest, used in exchange.sent) < 2000
    next_minute = (old_minute + 1) * 60
    assert all(at < next_minute for at in refused)


def test_startup_before_the_change_drove_the_ip_to_the_soft_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Same overlap, pre-change behaviour: boot spacing spent by the standby, no
    budget ramp, no header pacing. The new instance filled the IP minute within
    seconds; from there one concurrent read or a busier neighbour is a 429."""

    monkeypatch.setattr(BinanceRestGate, "reserve_ip_weight", lambda _self, _w: 0.0)
    clock = _Clock(datetime(2026, 12, 7, 8, 58, 5, tzinfo=UTC))
    old_minute = int(clock.wall() // 60)
    exchange = _IpExchange(clock, lambda wall: 1500 if int(wall // 60) == old_minute else 150)
    gate = BinanceRestGate(
        clock=clock.now, wall_clock=clock.wall, rng=lambda: 0.0, boot_ramp_seconds=0.0
    )
    budget = SlidingWeightBudget(limit=1200, burst_share=0.3, _clock=clock.now)
    _run(_client(clock, exchange, gate, budget), _startup_demand(int(clock.wall() * 1000)), clock)
    first_at = exchange.sent[0][0]
    tripped = next(at for at, _w, used in exchange.sent if used >= 2000)
    assert tripped - first_at < 25.0
    assert _peak(exchange.sent, 10.0) > 180


def test_top_of_hour_crowd_paces_reads_and_never_crosses_the_soft_limit() -> None:
    """00:01:00, after the admission window: the shared IP is already busy.

    Other tenants on the outbound IP hold 1 400 weight at the top of the minute and
    add 12 per second. The scans want 60 aggTrades reads (1 200 weight) at once.
    """

    clock = _Clock(MIDNIGHT + timedelta(minutes=1))
    minute0 = MIDNIGHT.timestamp() + 60

    def crowd(wall: float) -> int:
        return 1400 + int((wall % 60.0) * 12) if wall < minute0 + 60 else 600

    exchange = _IpExchange(clock, crowd)
    gate = BinanceRestGate(
        clock=clock.now, wall_clock=clock.wall, rng=lambda: 0.0, boot_ramp_seconds=0.0
    )
    budget = SlidingWeightBudget(limit=1200, burst_share=0.3, _clock=clock.now)
    client = _client(clock, exchange, gate, budget)
    base = int(minute0 * 1000)
    demand = [
        (
            "/fapi/v1/aggTrades",
            {"symbol": SYMBOLS[i % 5], "startTime": base - 900_000 + i, "endTime": base - 1},
        )
        for i in range(60)
    ]
    refused = _run(client, demand, clock)

    assert 429 not in exchange.status
    # Never sent into a minute it predicted would cross the 2 000 soft limit; the
    # crowd's own growth during the round trip is the only overshoot.
    assert max(used for *_rest, used in exchange.sent) < 2000 + 12 * 6
    # Above 1 500 the sends were spread out, not fired back to back.
    paced = [at for at, _w, used in exchange.sent if used > 1500]
    assert paced and min(b - a for a, b in pairwise(paced)) >= 0.5
    # Reads that found no headroom failed closed (no data, no decision) ...
    assert refused
    # ... and the next minute, with the crowd gone, they go through again.
    clock.mono = max(clock.mono, 1000.0 + 61.5)
    assert _run(client, demand[:5], clock) == []


def test_budget_ramp_halves_caps_then_restores_them() -> None:
    clock = _Clock(MIDNIGHT)
    budget = SlidingWeightBudget(
        limit=100, burst_share=0.5, burst_seconds=10.0, max_wait_seconds=0.0, _clock=clock.now
    )
    budget.start_ramp(60.0, 0.5)
    budget.acquire(25, sleeper=clock.sleep)
    with pytest.raises(RateLimitedError):  # burst cap 50 -> 25 while ramping
        budget.acquire(1, sleeper=clock.sleep)
    clock.mono += 60.0
    budget.acquire(25, sleeper=clock.sleep)
    budget.acquire(25, sleeper=clock.sleep)


def _lease_store() -> sessionmaker:
    from app.db.base import Base

    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)


def test_reads_open_hook_runs_when_the_standby_ends_and_not_before() -> None:
    from app.workers.binance_gate_coordination import BinanceGateCoordinator

    factory = _lease_store()
    clock = _Clock(datetime(2026, 12, 7, 8, 56, tzinfo=UTC))

    def wall() -> datetime:
        return datetime.fromtimestamp(clock.wall(), tz=UTC)

    opened: dict[str, int] = {"old": 0, "new": 0}

    def coordinator(owner: str) -> tuple[BinanceGateCoordinator, BinanceRestGate]:
        gate = BinanceRestGate(clock=clock.now, wall_clock=clock.wall, rng=lambda: 0.0)
        hook = lambda: opened.__setitem__(owner, opened[owner] + 1)  # noqa: E731
        return BinanceGateCoordinator(
            gate, factory, owner=owner, now=wall, monotonic=clock.now, on_reads_open=hook
        ), gate

    old, _ = coordinator("old")
    old._step_lease(starting=True)
    assert opened == {"old": 1, "new": 0}

    new, new_gate = coordinator("new")
    new._step_lease(starting=True)
    assert new_gate.holding and opened["new"] == 0
    for _ in range(5):  # 150 s, past the process-start boot spacing; old keeps renewing
        clock.mono += 30.0
        old.run_once()
        new.run_once()
        assert opened["new"] == 0 and new_gate.holding
    old.stop()
    new.run_once()
    assert opened["new"] == 1 and not new_gate.holding
    # The aggTrades boot spacing counts from now, not from process start.
    assert new_gate.reserve_spacing("/fapi/v1/aggTrades") == 0.0
    assert new_gate.reserve_spacing("/fapi/v1/aggTrades") == 1.0


def test_header_from_the_previous_minute_does_not_pin_the_new_one() -> None:
    """Review of #661: a read sent at 00:00:59.8 that returns at 00:01:00.05 carries
    the old minute's 1 950. Filed under the arrival minute it pinned the new minute
    near the soft limit: 5 s delays, then the gate shut for 61 s and every symbol
    failed over to Bybit at the moment its settled read was due."""

    clock = _Clock(MIDNIGHT + timedelta(seconds=59.8))
    responses: list[httpx.Response] = []

    def exchange(_request: httpx.Request) -> httpx.Response:
        clock.mono += 0.25  # crosses into 00:01
        return responses.pop(0)

    gate = BinanceRestGate(
        clock=clock.now, wall_clock=clock.wall, rng=lambda: 0.0, boot_ramp_seconds=0.0
    )
    budget = SlidingWeightBudget(limit=1200, _clock=clock.now)
    client = ReadOnlyHttpGetClient(
        base_url="https://fapi.binance.com",
        timeout_seconds=1.0,
        transport=httpx.MockTransport(exchange),
        rest_gate=gate,
        budget=budget,
        sleeper=clock.sleep,
        wall_clock=clock.wall,
        max_retries=0,
    )
    window = {"symbol": "BTCUSDT", "startTime": 1, "endTime": 2}
    responses.append(httpx.Response(200, json=[], headers={"X-MBX-USED-WEIGHT-1M": "1950"}))
    client.get_json("/fapi/v1/aggTrades", window)
    assert gate.remaining() is None
    assert gate.reserve_ip_weight(20) == 0.0  # a new minute, nothing predicted

    # Above the soft limit, same crossing: still not a reason to close the new minute.
    clock.mono = 1000.0 + 60.0  # 00:01:59.8
    responses.append(httpx.Response(200, json=[], headers={"X-MBX-USED-WEIGHT-1M": "2100"}))
    client.get_json("/fapi/v1/aggTrades", window)
    assert gate.remaining() is None

    # A 429 for the minute that just ended: the short backoff, not another full minute.
    clock.mono = 1000.0 + 120.0  # 00:02:59.8
    responses.append(httpx.Response(429, json={}))
    with pytest.raises(RateLimitedError):
        client.get_json("/fapi/v1/aggTrades", window)
    closed = gate.remaining()
    assert closed is not None and closed[1] <= 5.0


def test_lower_header_without_a_send_time_starts_a_new_window() -> None:
    clock = _Clock(MIDNIGHT + timedelta(seconds=30))
    gate = BinanceRestGate(clock=clock.now, wall_clock=clock.wall, rng=lambda: 0.0)
    gate.note_used_weight({"x-mbx-used-weight-1m": "1950"})
    gate.note_used_weight({"x-mbx-used-weight-1m": "40"})
    assert gate.reserve_ip_weight(20) == 0.0


def test_refused_ip_reservation_charges_no_budget() -> None:
    clock = _Clock(MIDNIGHT + timedelta(seconds=10))
    gate = BinanceRestGate(clock=clock.now, wall_clock=clock.wall, rng=lambda: 0.0)
    gate.note_success({"x-mbx-used-weight-1m": "1990"}, sent_minute=gate.current_minute())
    budget = SlidingWeightBudget(limit=1200, _clock=clock.now)
    sent: list[httpx.Request] = []
    client = ReadOnlyHttpGetClient(
        base_url="https://fapi.binance.com",
        timeout_seconds=1.0,
        transport=httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(200, json=[])),
        rest_gate=gate,
        budget=budget,
        sleeper=clock.sleep,
        wall_clock=clock.wall,
    )
    with pytest.raises(RateLimitedError):
        client.get_json("/fapi/v1/aggTrades", {"symbol": "BTCUSDT", "startTime": 1, "endTime": 2})
    assert sent == [] and budget.used() == 0
    assert gate.remaining() is not None


def test_a_ban_inside_the_admission_window_is_raised_before_the_settlement_memo() -> None:
    exchange = _KlineExchange()
    pause = UpstreamPause()
    source = BinanceUsdmPerpetualSource(
        catalog=catalog_for_symbols(["BTCUSDT"], venue=VenueId.BINANCE),
        transport=httpx.MockTransport(exchange),
        pause=pause,
    )
    instrument = binance_usdm_perpetual("BTCUSDT")
    identity = first_slice_identity(
        timeframe=Timeframe.M15, replay=False, is_live=True, instrument=instrument
    )

    def read(second: int) -> None:
        source.fetch_closed_ohlcv(
            identity=identity,
            instrument=instrument,
            timeframe=Timeframe.M15,
            min_final_bars=100,
            evaluated_at=MIDNIGHT + timedelta(seconds=second),
        )

    with pytest.raises(SettlementGuardError):
        read(5)  # meets the guard; remembered
    with pytest.raises(SettlementGuardError):
        read(15)  # memo, no request
    assert len(exchange.requests) == 1
    pause.note("ban", 120.0)
    with pytest.raises(UpstreamBanError):  # failover sees the ban at once
        read(25)
    assert len(exchange.requests) == 1
    source.close()

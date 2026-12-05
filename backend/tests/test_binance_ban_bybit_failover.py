"""A Binance ban moves the Watcher's market data to Bybit. Fakes only, no network."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from app.core.config import Settings
from app.evidence_pipeline.watcher_port import assemble_on_one_venue
from app.market_contracts.adapters import request_budget
from app.market_contracts.adapters.binance_rest_gate import BinanceRestGate
from app.market_contracts.adapters.evidence_pool import reset_shared_binance_evidence_pools
from app.market_contracts.adapters.failover import failover_symbols_on_secondary
from app.market_contracts.adapters.request_budget import SlidingWeightBudget
from app.market_contracts.enums import SourceFamily, VenueId
from app.market_contracts.errors import (
    ContractUnavailableError,
    EvidenceSourceSwitchRequiredError,
    RateLimitedError,
)
from app.market_contracts.first_slice import first_slice_identity
from app.market_contracts.identity import bybit_usdt_perpetual
from app.market_contracts.provider_contracts import ContractBook
from app.market_monitor.types import MonitorReason
from app.market_monitor.watcher_gate import watcher_evidence_error_for_monitor
from app.schemas.common import Timeframe
from app.watcher.memory import InMemoryWatcherStore
from app.workers.watcher_activation import provider_state_for
from app.workers.watcher_market import SymbolMarketFactory

T0 = datetime(2026, 12, 5, 19, 0, 30, tzinfo=UTC)
SYMBOL = "BTCUSDT"


def _ms(moment: datetime) -> str:
    return str(int(moment.timestamp() * 1000))


def _print(index: int, moment: datetime) -> dict[str, str]:
    return {
        "execId": f"exec-{index}",
        "symbol": SYMBOL,
        "price": "100",
        "size": "1",
        "side": "Buy",
        "time": _ms(moment),
    }


class _Venues:
    """Bybit answers. Binance answers only when ``binance_up`` and is counted."""

    def __init__(self) -> None:
        self.now = T0
        self.binance_calls: list[str] = []
        self.binance_up = False
        self.page = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.url.host == "fapi.binance.com":
            self.binance_calls.append(path)
            if not self.binance_up:
                return httpx.Response(418, headers={"Retry-After": "2378"})
            if path.endswith("exchangeInfo"):
                row = {
                    "symbol": SYMBOL,
                    "baseAsset": "BTC",
                    "quoteAsset": "USDT",
                    "contractType": "PERPETUAL",
                    "status": "TRADING",
                }
                return httpx.Response(200, json={"futuresType": "U_MARGINED", "symbols": [row]})
            return httpx.Response(200, json={} if path.endswith("ping") else [])
        if path.endswith("instruments-info"):
            row = {
                "symbol": SYMBOL,
                "baseCoin": "BTC",
                "quoteCoin": "USDT",
                "contractType": "LinearPerpetual",
                "status": "Trading",
            }
            result: dict[str, object] = {"category": "linear", "list": [row]}
        elif path.endswith("recent-trade"):
            # Every poll returns prints the previous poll never saw: the buffer rolled.
            self.page += 1
            base = self.page * 100
            rows = [
                _print(base, self.now - timedelta(seconds=12)),
                _print(base + 1, self.now - timedelta(seconds=1)),
            ]
            result = {"category": "linear", "symbol": SYMBOL, "list": rows}
        elif path.endswith("/kline"):
            minutes = int(request.url.params["interval"])
            close = self.now.replace(second=0, microsecond=0)
            close -= timedelta(minutes=close.minute % minutes)
            rows = [
                [_ms(close - timedelta(minutes=minutes * i)), "100", "110", "90", "105", "1", "9"]
                for i in range(1, int(request.url.params["limit"]) + 1)
            ]
            result = {"category": "linear", "symbol": SYMBOL, "list": rows}
        else:
            result = {}
        return httpx.Response(200, json={"retCode": 0, "retMsg": "OK", "result": result})


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        environment="local",
        execution_mode="paper",
        enable_real_trading=False,
        real_trading_enabled=False,
        perpetual_evidence_source="binance_usdm",
        perpetual_evidence_secondary_source="bybit_usdt_perpetual",
        binance_request_max_retries=0,
    )


@pytest.fixture
def banned() -> tuple[SymbolMarketFactory, _Venues, list[float]]:
    """A worker that started inside a Binance ban: the gate is closed before any read."""

    reset_shared_binance_evidence_pools()  # the pool's ban pause is process state
    venues = _Venues()
    clock = [0.0]
    factory = SymbolMarketFactory(_settings(), transport=httpx.MockTransport(venues))
    gate = BinanceRestGate(clock=lambda: clock[0], wall_clock=lambda: clock[0], rng=lambda: 0.0)
    gate.note_failure("ban", 2378.0)
    factory.discovery._gate = gate
    factory.discovery.clock = lambda: clock[0]
    factory.discovery(ContractBook(()), [SYMBOL])
    yield factory, venues, clock
    factory.retain(())
    reset_shared_binance_evidence_pools()


def test_ban_before_the_first_listing_read_still_scans_on_bybit(banned) -> None:
    factory, venues, _clock = banned
    with pytest.raises(ContractUnavailableError):
        factory.discovery.require(SYMBOL, VenueId.BINANCE)  # unreachable for the whole ban

    source, _catalog, monitor, _raw = factory.composition(SYMBOL)
    snapshot = monitor.tick(SYMBOL, now=T0)

    assert snapshot.source_family is SourceFamily.BYBIT_USDT_PERPETUAL_PUBLIC
    assert watcher_evidence_error_for_monitor(snapshot) is None
    assert failover_symbols_on_secondary() == (SYMBOL,)
    instrument = bybit_usdt_perpetual(SYMBOL)
    series = source.fetch_closed_ohlcv(
        identity=first_slice_identity(
            timeframe=Timeframe.M15, replay=False, is_live=True, instrument=instrument
        ),
        instrument=instrument,
        timeframe=Timeframe.M15,
        min_final_bars=20,
        evaluated_at=T0,
    )
    assert series.identity.venue is VenueId.BYBIT
    assert venues.binance_calls == []  # nothing was sent to Binance during the ban


def test_a_lost_bybit_overlap_opens_a_fresh_epoch_and_stays_fresh(banned) -> None:
    factory, venues, _clock = banned
    _source, _catalog, monitor, _raw = factory.composition(SYMBOL)
    first = monitor.tick(SYMBOL, now=T0)

    venues.now = T0 + timedelta(seconds=20)  # one cycle later the buffer holds new prints only
    second = monitor.tick(SYMBOL, now=venues.now)

    assert second.reason is MonitorReason.OK
    assert second.stream.connection_identity != first.stream.connection_identity
    assert watcher_evidence_error_for_monitor(second) is None
    state = provider_state_for(
        availability=second.availability.value,
        reason=second.reason.value,
        is_live=second.is_live,
    )
    assert state == "available"  # the cycle gate no longer answers freshness_fail_closed


def test_a_scan_switches_back_to_binance_and_the_monitor_follows(banned) -> None:
    factory, venues, clock = banned
    source, _catalog, monitor, _raw = factory.composition(SYMBOL)
    monitor.tick(SYMBOL, now=T0)
    assert source.using_secondary

    factory(None, InMemoryWatcherStore(), SYMBOL)
    assert source.using_secondary  # still banned, and Binance does not list the symbol yet

    clock[0] = 3000.0  # the ban ended
    venues.binance_up = True
    factory.discovery(ContractBook(()), [SYMBOL])
    factory(None, InMemoryWatcherStore(), SYMBOL)

    assert not source.using_secondary
    assert failover_symbols_on_secondary() == ()
    venues.now = T0 + timedelta(seconds=3000)
    snapshot = monitor.tick(SYMBOL, now=venues.now)
    assert snapshot.source_family is SourceFamily.BINANCE_USDM_FUTURES_PUBLIC
    assert snapshot.reason is not MonitorReason.WRONG_SOURCE


def test_an_unsupported_binance_contract_is_not_turned_into_a_failover(banned) -> None:
    factory, _venues, _clock = banned
    verdict = factory.discovery.verdicts[(SYMBOL, VenueId.BINANCE)]
    factory.discovery.verdicts[(SYMBOL, VenueId.BINANCE)] = verdict.__class__(
        SYMBOL, VenueId.BINANCE, verdict.state, "unsupported_contract", None
    )
    with pytest.raises(ContractUnavailableError) as refused:
        factory.composition(SYMBOL)
    assert refused.value.reason == "unsupported_contract"


def test_one_assembly_is_rerun_once_on_the_secondary_venue() -> None:
    calls: list[int] = []

    def assemble() -> str:
        calls.append(1)
        if len(calls) == 1:
            raise EvidenceSourceSwitchRequiredError("switch", instrument=None)
        return "bybit evidence"

    assert assemble_on_one_venue(assemble) == "bybit evidence"
    assert len(calls) == 2

    def always_switching() -> str:
        raise EvidenceSourceSwitchRequiredError("switch", instrument=None)

    with pytest.raises(EvidenceSourceSwitchRequiredError):
        assemble_on_one_venue(always_switching)


# --------------------------------------------------------------------------- Telegram


def _publisher(monkeypatch: pytest.MonkeyPatch, *, backup: bool):
    from app.services.market_ban_visibility import MarketBanPublisher

    gate = SimpleNamespace(
        closed_kind=None, until_epoch=None, last_status_code=None, banned=False,
        ban_started_epoch=None,
    )  # fmt: skip
    symbols: list[str] = []
    pages: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "app.market_contracts.adapters.binance_rest_gate.process_binance_rest_gate_state",
        lambda: gate,
    )
    monkeypatch.setattr(
        "app.market_contracts.adapters.failover.failover_symbols_on_secondary",
        lambda: tuple(symbols),
    )
    monkeypatch.setattr(
        "app.persistence.runtime_status.publish_runtime_status", lambda *_a, **_k: None
    )
    monkeypatch.setattr(
        "app.services.worker_heartbeat.raise_prepared_alert",
        lambda _settings, alert, **_kwargs: pages.append((alert.code, alert.message)) or True,
    )
    settings = SimpleNamespace(
        watcher_paper_worker_id="w",
        perpetual_evidence_secondary_source="bybit_usdt_perpetual" if backup else "none",
    )
    return MarketBanPublisher(settings, object()), gate, symbols, pages  # type: ignore[arg-type]


def _ban(gate: SimpleNamespace, now: datetime) -> None:
    gate.closed_kind, gate.banned, gate.last_status_code = "ban", True, 418
    gate.until_epoch = now.timestamp() + 2378
    gate.ban_started_epoch = now.timestamp()


def test_a_ban_pages_the_switch_to_bybit_once_and_the_switch_back_once(monkeypatch) -> None:
    publisher, gate, symbols, pages = _publisher(monkeypatch, backup=True)
    now = datetime(2026, 12, 5, 19, 0, 21, tzinfo=UTC)
    _ban(gate, now)
    symbols.append(SYMBOL)
    for seconds in (0, 20, 40):
        publisher.observe(now=now + timedelta(seconds=seconds))
    assert [code for code, _ in pages] == ["market_source_failover_active"]
    assert "switched to Bybit" in pages[0][1]
    assert "no paper decisions" not in pages[0][1]

    gate.closed_kind, gate.banned, gate.until_epoch = None, False, None
    symbols.clear()
    for seconds in (2400, 2420):
        publisher.observe(now=now + timedelta(seconds=seconds))
    assert [code for code, _ in pages] == [
        "market_source_failover_active",
        "market_source_failover_ended",
    ]
    assert "back from Bybit to Binance" in pages[1][1]


def test_a_rate_limit_failover_is_logged_but_not_paged(monkeypatch) -> None:
    publisher, gate, symbols, pages = _publisher(monkeypatch, backup=True)
    now = datetime(2026, 12, 5, 19, 0, 21, tzinfo=UTC)
    gate.closed_kind = "rate_limit"
    symbols.append(SYMBOL)
    publisher.observe(now=now)
    symbols.clear()
    publisher.observe(now=now + timedelta(seconds=60))
    assert pages == []


def test_a_ban_message_says_what_happens_when_no_backup_takes_over(monkeypatch) -> None:
    publisher, gate, _symbols, pages = _publisher(monkeypatch, backup=False)
    now = datetime(2026, 12, 5, 19, 0, 21, tzinfo=UTC)
    _ban(gate, now)
    publisher.observe(now=now)
    assert [code for code, _ in pages] == ["market_data_banned"]
    assert "No backup source is configured" in pages[0][1]

    publisher, gate, _symbols, pages = _publisher(monkeypatch, backup=True)
    _ban(gate, now)
    publisher.observe(now=now)
    assert pages == []  # the first read after the ban is given time to switch
    publisher.observe(now=now + timedelta(seconds=130))
    publisher.observe(now=now + timedelta(seconds=150))
    assert [code for code, _ in pages] == ["market_data_banned"]
    assert "has not taken over" in pages[0][1]


def test_both_failover_messages_reach_telegram_by_default() -> None:
    from app.services.safety_alerts import TELEGRAM_SAFETY_DEFAULT_CODES

    assert {"market_source_failover_active", "market_source_failover_ended"} <= (
        TELEGRAM_SAFETY_DEFAULT_CODES
    )


# --------------------------------------------------------------------------- weight


def test_the_budget_spreads_a_burst_over_the_minute() -> None:
    clock = [0.0]
    slept: list[float] = []

    def sleeper(seconds: float) -> None:
        slept.append(seconds)
        clock[0] += seconds

    budget = SlidingWeightBudget(limit=1200, burst_share=0.3, _clock=lambda: clock[0])
    for _ in range(18):  # 360 weight: all the first 10 seconds may carry
        budget.acquire(20, sleeper=sleeper)
    assert slept == []
    budget.acquire(20, sleeper=sleeper)
    assert clock[0] == pytest.approx(10.0)  # the next read waits for the short window

    for _ in range(40):  # a top-of-hour burst of 46 scans' quote reads
        budget.acquire(20, sleeper=sleeper)
    assert clock[0] >= 30.0
    assert budget.used() <= 1200


def test_smoothing_is_off_unless_asked_for_and_never_blocks_one_read() -> None:
    plain = SlidingWeightBudget(limit=100, _clock=lambda: 0.0)
    for _ in range(5):
        plain.acquire(20, sleeper=lambda _s: pytest.fail("no wait expected"))
    small = SlidingWeightBudget(limit=20, burst_share=0.3, _clock=lambda: 0.0)
    small.acquire(20, sleeper=lambda _s: pytest.fail("one read always fits"))
    refusing = SlidingWeightBudget(
        limit=40, burst_share=0.5, max_wait_seconds=0.0, _clock=lambda: 0.0
    )
    refusing.acquire(20, sleeper=lambda _s: None)
    with pytest.raises(RateLimitedError):  # a caller that may not wait still fails closed
        refusing.acquire(20, sleeper=lambda _s: None)


def test_own_weight_is_reported_by_endpoint_class(monkeypatch) -> None:
    monkeypatch.setattr(request_budget, "_RECENT", request_budget.deque())
    monkeypatch.setattr(request_budget.time, "monotonic", lambda: 100.0)
    request_budget.record_request(weight=20, path="/fapi/v1/aggTrades")
    request_budget.record_request(weight=2, path="/fapi/v1/klines")
    request_budget.record_request(weight=1, path="/fapi/v1/ping")
    request_budget.record_request(weight=5, path="/v5/market/kline", binance=False)
    assert request_budget.own_weight_last_minute(now=100.0) == {
        "total": 23,
        "agg_trades": 20,
        "klines": 2,
        "other": 1,
    }
    assert request_budget.own_weight_last_minute(now=161.0)["total"] == 0


def test_day_review_reads_ask_for_the_missing_candles_on_the_shared_budget(monkeypatch) -> None:
    from app.market_contracts.adapters import http
    from app.market_contracts.adapters.evidence_pool import shared_binance_evidence_pool
    from app.services.day_review import binance_candle_reader

    seen: dict[str, object] = {}

    class _Client:
        def __init__(self, **kwargs: object) -> None:
            seen["budget"] = kwargs["budget"]

        def get_json(self, _path: str, params: dict[str, object]) -> list[list[object]]:
            seen["limit"] = params["limit"]
            start = int(params["startTime"])  # type: ignore[call-overload]
            return [[start + i * 900_000, "1", "2", "0.5", "1.5"] for i in range(96)]

        def close(self) -> None:
            seen["closed"] = True

    monkeypatch.setattr(http, "ReadOnlyHttpGetClient", _Client)
    settings = _settings()
    day = datetime(2026, 12, 4, tzinfo=UTC)
    candles = binance_candle_reader(settings)(SYMBOL, "15m", day, day + timedelta(days=1))

    assert len(candles) == 96
    assert seen["limit"] == 98  # weight 1, not the 10 a 1500-row page costs
    assert seen["budget"] is shared_binance_evidence_pool(settings).budget
    assert seen["closed"] is True

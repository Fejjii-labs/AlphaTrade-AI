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
from app.market_contracts.adapters.failover import (
    FailoverVenueState,
    failover_symbols_on_secondary,
    failover_venue_states,
)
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


def test_the_venue_states_say_why_and_since_when_a_coin_is_on_bybit(banned) -> None:
    """The Bot page "Price source" status reads these: the reason, the time, the way back."""

    factory, venues, clock = banned
    _source, _catalog, monitor, _raw = factory.composition(SYMBOL)
    before = datetime.now(UTC)
    monitor.tick(SYMBOL, now=T0)
    (state,) = failover_venue_states()
    assert (state.symbol, state.on_secondary, state.reason) == (SYMBOL, True, "banned")
    assert state.since is not None and state.since >= before

    clock[0] = 3000.0  # the ban ended and Binance lists the symbol again
    venues.binance_up = True
    factory.discovery(ContractBook(()), [SYMBOL])
    factory(None, InMemoryWatcherStore(), SYMBOL)
    assert failover_venue_states() == (FailoverVenueState(symbol=SYMBOL, on_secondary=False),)

    factory.retain(())
    assert failover_venue_states() == ()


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


# --------------------------------------------------------------------------- review fixes


def _runtime(factory: SymbolMarketFactory, symbol: str):
    from uuid import uuid4

    from app.signal_fusion.lifecycle import CandidateLifecycleService
    from app.signal_fusion.memory import InMemoryCandidateRepository
    from app.watcher.fusion_evaluation import BoundEvaluationClock
    from app.watcher.memory import FakeClock
    from app.workers.watcher_paper import WatcherPaperRuntime
    from app.workers.watcher_paper_targets import PaperScanTarget
    from app.workers.watcher_watchlist import replace_watchlist

    target = PaperScanTarget(uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "a" * 64, "v1", symbol)
    return WatcherPaperRuntime(
        store=InMemoryWatcherStore(),
        lifecycle=CandidateLifecycleService(
            repository=InMemoryCandidateRepository(), clock=BoundEvaluationClock()
        ),
        clock=FakeClock(T0),
        enabled=True,
        watchlist_mode=True,
        watchlist=replace_watchlist([(symbol, True)]),
        symbols=[symbol],
        evidence_factory=factory,
        history_source=factory,
        contract_discoverer=factory.discovery,
        target_loader=lambda _s: (target,),
        kill_switch_probe=lambda _o: False,
        settings=factory.settings,
    )


def test_a_worker_restarted_inside_a_ban_scans_on_bybit(banned) -> None:
    """B1: the Watcher's own contract gate lets the scan reach the failover source."""

    factory, venues, _clock = banned
    factory._clock = lambda: venues.now
    worker = _runtime(factory, SYMBOL)

    report = worker.run_cycle()

    scan = report.scans[0]
    assert scan.reason_code != "provider_unreachable"
    assert scan.status != "blocked"
    source = factory.composition(SYMBOL)[0]
    assert source.using_secondary
    assert failover_symbols_on_secondary() == (SYMBOL,)
    assert worker.symbol_status.snapshot()[0].market_source == "bybit-usdt-perpetual"
    assert venues.binance_calls == []


def test_a_symbol_never_verified_on_binance_does_not_fail_over() -> None:
    """M3: Bybit lists it, Binance was never read, the catalog does not hold it."""

    reset_shared_binance_evidence_pools()
    symbol = "DOGEUSDT"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("instruments-info"), request.url
        row = {
            "symbol": symbol,
            "baseCoin": "DOGE",
            "quoteCoin": "USDT",
            "contractType": "LinearPerpetual",
            "status": "Trading",
        }
        result = {"category": "linear", "list": [row]}
        return httpx.Response(200, json={"retCode": 0, "retMsg": "OK", "result": result})

    factory = SymbolMarketFactory(_settings(), transport=httpx.MockTransport(handler))
    gate = BinanceRestGate(rng=lambda: 0.0)
    gate.note_failure("ban", 2378.0)
    factory.discovery._gate = gate
    worker = _runtime(factory, symbol)
    try:
        report = worker.run_cycle()
        assert not factory.discovery.binance_listing_known(symbol)
        assert not factory.failover_covers(symbol)
        assert report.scans[0].status == "blocked"
        assert report.scans[0].reason_code == "provider_unreachable"
        with pytest.raises(ContractUnavailableError):
            factory.composition(symbol)
        assert failover_symbols_on_secondary() == ()
    finally:
        factory.retain(())


def test_the_monitor_does_not_return_to_binance_before_it_lists_the_symbol(banned) -> None:
    """L1: Binance answers again, but its listing has not been read yet."""

    factory, venues, clock = banned
    source, _catalog, monitor, _raw = factory.composition(SYMBOL)
    monitor.tick(SYMBOL, now=T0)
    clock[0] = 3000.0
    venues.binance_up = True

    venues.now = T0 + timedelta(seconds=20)
    snapshot = monitor.tick(SYMBOL, now=venues.now)  # must not raise ContractUnavailableError

    assert source.using_secondary
    assert snapshot.source_family is SourceFamily.BYBIT_USDT_PERPETUAL_PUBLIC


def test_a_ban_on_the_quote_read_restarts_the_assembly(monkeypatch) -> None:
    """M1: the switch is not swallowed with the other quote failures."""

    from app.market_contracts.errors import MarketContractError
    from app.strategy_brain import assembly

    def switch(*_a: object, **_k: object) -> None:
        raise EvidenceSourceSwitchRequiredError("switch", instrument=None)

    def outage(*_a: object, **_k: object) -> None:
        raise MarketContractError("no trades in the freshness window")

    arguments = {
        "identity": None,
        "instrument": None,
        "evaluated_at": T0,
        "connection_id": None,
        "replay": False,
    }
    monkeypatch.setattr(assembly, "quote_current_price", outage)
    assert assembly.scan_quote(object(), **arguments) is None
    monkeypatch.setattr(assembly, "quote_current_price", switch)
    runs: list[str] = []

    def assemble() -> str:
        runs.append("run")
        if len(runs) == 1:
            assembly.scan_quote(object(), **arguments)
        return "bybit candles and bybit quote"

    assert assemble_on_one_venue(assemble) == "bybit candles and bybit quote"
    assert len(runs) == 2


def test_the_quote_is_read_before_anything_is_recorded() -> None:
    import inspect

    from app.strategy_brain import assembly
    from app.strategy_brain.dline import runtime as dline

    for body, record in (
        (inspect.getsource(assembly.assemble_ohlcv_family), "record_sfp_scan("),
        (inspect.getsource(dline.assemble_dline), "record_detections("),
    ):
        assert "suppress(MarketContractError)" not in body
        assert body.index("scan_quote(") < body.index(record)


def test_no_rerun_inside_the_admission_window_and_the_refusal_is_recorded() -> None:
    """L7 and L8."""

    refused: list[Exception] = []
    runs: list[int] = []

    def assemble() -> str:
        runs.append(1)
        raise EvidenceSourceSwitchRequiredError("switch", instrument=None)

    with pytest.raises(EvidenceSourceSwitchRequiredError):
        assemble_on_one_venue(assemble, rerun_allowed=lambda: False, on_refused=refused.append)
    assert (len(runs), len(refused)) == (1, 1)  # the next poll scans the new bar on Bybit

    with pytest.raises(EvidenceSourceSwitchRequiredError):
        assemble_on_one_venue(assemble, rerun_allowed=lambda: True, on_refused=refused.append)
    assert (len(runs), len(refused)) == (3, 2)  # the rerun failed too: recorded once


def test_the_factory_refuses_a_rerun_only_while_binance_is_settling() -> None:
    moment = [datetime(2026, 12, 5, 19, 0, 30, tzinfo=UTC)]
    factory = SymbolMarketFactory(_settings(), clock=lambda: moment[0])
    assert factory._same_bar_on_both_venues() is False
    moment[0] = datetime(2026, 12, 5, 19, 1, 5, tzinfo=UTC)
    assert factory._same_bar_on_both_venues() is True


def _switching_first_slice_assembler(monkeypatch: pytest.MonkeyPatch, runs: list[int]):
    from app.evidence_pipeline.assembler import FirstSliceEvidenceAssembler
    from app.market_contracts.adapters.replay import ReplayPerpetualSource

    def switch(**_kwargs: object) -> object:
        runs.append(1)
        raise EvidenceSourceSwitchRequiredError("switch", instrument=None)

    assembler = FirstSliceEvidenceAssembler(ReplayPerpetualSource(), replay=True)
    monkeypatch.setattr(assembler, "_assemble_once", switch)
    return assembler


@pytest.mark.parametrize("allowed,runs_expected", [(False, 1), (True, 2), (None, 2)])
def test_the_first_slice_assembler_reruns_only_when_allowed(
    monkeypatch: pytest.MonkeyPatch, allowed: bool | None, runs_expected: int
) -> None:
    """Follow-up to L8: the first-slice (CVD) assembler has its own rerun after a switch."""

    from tests.support.phase6_fusion import ORG_ID

    runs: list[int] = []
    assembler = _switching_first_slice_assembler(monkeypatch, runs)
    rerun = None if allowed is None else (lambda: allowed)
    with pytest.raises(EvidenceSourceSwitchRequiredError):
        assembler.assemble(organization_id=ORG_ID, rerun_after_switch=rerun)
    assert len(runs) == runs_expected  # no guard (other callers): unchanged, one rerun
    assert any(row.failover_attempted for row in assembler.diagnostics)


@pytest.mark.parametrize("allowed,runs_expected", [(False, 1), (True, 2)])
def test_the_watcher_first_slice_cvd_path_has_the_admission_window_guard(
    monkeypatch: pytest.MonkeyPatch, allowed: bool, runs_expected: int
) -> None:
    from app.evidence_pipeline.watcher_port import AssemblingWatcherScanEvidence
    from app.watcher.errors import WatcherEvidenceUnavailableError
    from tests.support.phase6_fusion import ORG_ID
    from tests.test_live_evidence_pipeline import _evaluation_command, _non_placeholder_executable

    runs: list[int] = []
    executable = _non_placeholder_executable(ORG_ID)
    port = AssemblingWatcherScanEvidence(
        _switching_first_slice_assembler(monkeypatch, runs),
        executable_resolver=lambda _command: executable,
        rerun_after_switch=lambda: allowed,
    )
    with pytest.raises(WatcherEvidenceUnavailableError):
        port.load(_evaluation_command(ORG_ID))
    assert len(runs) == runs_expected
    assert port.last_assembly() is None


def test_the_exit_monitor_source_asks_to_return_to_binance() -> None:
    """L3."""

    from app.services.paper_exit_candles import PaperExitCandleLoader

    asked: list[int] = []
    source = SimpleNamespace(try_recover_primary=lambda: asked.append(1))
    loader = PaperExitCandleLoader(_settings(), {"process:binance_usdm": source})  # type: ignore[dict-item]
    assert loader._source_for("binance_usdm", "process") is source
    assert asked == [1]


def test_aggtrades_leave_room_in_the_short_window_for_candle_reads() -> None:
    """L2."""

    budget = SlidingWeightBudget(
        limit=1200, burst_share=0.3, max_wait_seconds=0.0, _clock=lambda: 0.0
    )
    for _ in range(14):  # 280 of the 288 the trade tape may use in 10 seconds
        budget.acquire(20, sleeper=lambda _s: None, bulk=True)
    with pytest.raises(RateLimitedError):
        budget.acquire(20, sleeper=lambda _s: None, bulk=True)
    for _ in range(40):  # 80 more for candles, up to the full 360
        budget.acquire(2, sleeper=lambda _s: None)


def test_the_api_process_takes_a_small_share_of_the_budget() -> None:
    """L6."""

    from app.market_contracts.adapters.evidence_pool import (
        scope_shared_budget,
        shared_binance_evidence_pool,
    )

    reset_shared_binance_evidence_pools()
    settings = _settings()
    budget = shared_binance_evidence_pool(settings).budget
    assert (budget.limit, settings.binance_api_request_weight_per_minute) == (1200, 300)
    undo = scope_shared_budget(settings, settings.binance_api_request_weight_per_minute)
    assert shared_binance_evidence_pool(settings).budget.limit == 300
    undo()
    assert budget.limit == 1200
    reset_shared_binance_evidence_pools()


# --------------------------------------------------------------------------- Telegram, M2


class _Rows:
    """The runtime-status table, as far as the alert ledgers use it."""

    def __init__(self) -> None:
        self.rows: dict[str, SimpleNamespace] = {}

    def __call__(self) -> _Rows:
        return self

    def __enter__(self) -> _Rows:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def get(self, _model: object, component: str) -> SimpleNamespace | None:
        return self.rows.get(component)

    def write(self, _factory: object, row: object) -> None:
        self.rows[row.component] = SimpleNamespace(  # type: ignore[attr-defined]
            last_error_code=row.last_error_code,  # type: ignore[attr-defined]
            last_delivery_at=getattr(row, "last_delivery_at", None),
        )


def _durable_publisher(monkeypatch: pytest.MonkeyPatch, rows: _Rows):
    """A publisher whose pages go through the real ledgers (cooldown and rows)."""

    from app.services.market_ban_visibility import MarketBanPublisher

    gate = SimpleNamespace(
        closed_kind=None, until_epoch=None, last_status_code=None, banned=False,
        ban_started_epoch=None,
    )  # fmt: skip
    symbols: list[str] = []
    pages: list[str] = []

    def send(_settings: object, alert: object, *, now: datetime, ledger: object) -> bool:
        key = alert.fields["dedup_key"]  # type: ignore[attr-defined]
        if not ledger.should_send(key, now):  # type: ignore[attr-defined]
            return False
        pages.append(alert.code)  # type: ignore[attr-defined]
        ledger.remember(key, now)  # type: ignore[attr-defined]
        return True

    monkeypatch.setattr(
        "app.market_contracts.adapters.binance_rest_gate.process_binance_rest_gate_state",
        lambda: gate,
    )
    monkeypatch.setattr(
        "app.market_contracts.adapters.failover.failover_symbols_on_secondary",
        lambda: tuple(symbols),
    )
    monkeypatch.setattr("app.persistence.runtime_status.publish_runtime_status", rows.write)
    monkeypatch.setattr("app.services.worker_heartbeat.publish_runtime_status", rows.write)
    monkeypatch.setattr(
        "app.persistence.runtime_status.load_runtime_rows", lambda _session: dict(rows.rows)
    )
    monkeypatch.setattr("app.services.worker_heartbeat.raise_prepared_alert", send)
    settings = SimpleNamespace(
        watcher_paper_worker_id="w", perpetual_evidence_secondary_source="bybit_usdt_perpetual"
    )
    return MarketBanPublisher(settings, rows), gate, symbols, pages  # type: ignore[arg-type]


def _unban(gate: SimpleNamespace) -> None:
    gate.closed_kind, gate.banned, gate.until_epoch = None, False, None


def test_every_ban_pages_its_switch_and_its_switch_back(monkeypatch) -> None:
    """A ban that starts right after "back on Binance" is not silent."""

    publisher, gate, symbols, pages = _durable_publisher(monkeypatch, _Rows())
    start = datetime(2026, 12, 5, 19, 0, 21, tzinfo=UTC)
    for offset in (0, 180):  # the second ban starts 3 minutes after the first
        now = start + timedelta(seconds=offset)
        _ban(gate, now)
        symbols[:] = [SYMBOL]
        publisher.observe(now=now)
        publisher.observe(now=now + timedelta(seconds=20))  # no repeat while on Bybit
        _unban(gate)
        symbols.clear()
        publisher.observe(now=now + timedelta(seconds=120))
        publisher.observe(now=now + timedelta(seconds=140))
    assert pages == [
        "market_source_failover_active",
        "market_source_failover_ended",
        "market_source_failover_active",
        "market_source_failover_ended",
    ]


def test_a_second_switch_page_with_no_switch_back_waits_for_the_cooldown(monkeypatch) -> None:
    rows = _Rows()
    publisher, gate, symbols, pages = _durable_publisher(monkeypatch, rows)
    start = datetime(2026, 12, 5, 19, 0, 21, tzinfo=UTC)
    _ban(gate, start)
    symbols[:] = [SYMBOL]
    publisher.observe(now=start)
    assert pages == ["market_source_failover_active"]

    # A process that lost the "paged" state (its first read of the rows failed).
    again, gate, symbols, pages = _durable_publisher(monkeypatch, rows)
    again._failover_paged = False
    _ban(gate, start)
    symbols[:] = [SYMBOL]
    again.observe(now=start + timedelta(minutes=5))
    assert pages == []
    again.observe(now=start + timedelta(minutes=16))
    assert pages == ["market_source_failover_active"]


def test_a_dropped_symbol_leaves_the_tracked_set_without_garbage_collection(banned) -> None:
    import gc

    factory, _venues, _clock = banned
    gc.disable()
    try:
        _source, _catalog, monitor, _raw = factory.composition(SYMBOL)
        monitor.tick(SYMBOL, now=T0)
        assert failover_symbols_on_secondary() == (SYMBOL,)
        factory.retain(())
        assert failover_symbols_on_secondary() == ()
    finally:
        gc.enable()


def test_a_restart_inside_a_ban_keeps_the_pair_of_messages(monkeypatch) -> None:
    rows = _Rows()
    publisher, gate, symbols, pages = _durable_publisher(monkeypatch, rows)
    start = datetime(2026, 12, 5, 20, 1, 5, tzinfo=UTC)
    _ban(gate, start)
    symbols[:] = [SYMBOL]
    publisher.observe(now=start)
    assert pages == ["market_source_failover_active"]

    # Restart 30 minutes into the 78 minute ban: a new publisher, no source switched yet.
    restarted, gate, symbols, pages = _durable_publisher(monkeypatch, rows)
    _ban(gate, start)
    again = start + timedelta(minutes=30)
    restarted.observe(now=again)  # still banned, nothing on Bybit yet: no "answers again"
    symbols[:] = [SYMBOL]
    restarted.observe(now=again + timedelta(seconds=20))
    assert pages == []  # "switched" is not sent a second time

    _unban(gate)
    symbols.clear()
    restarted.observe(now=start + timedelta(minutes=79))
    assert pages == ["market_source_failover_ended"]  # and the switch back is not lost


def test_binance_answers_again_is_never_sent_while_banned(monkeypatch) -> None:
    publisher, gate, symbols, pages = _durable_publisher(monkeypatch, _Rows())
    now = datetime(2026, 12, 5, 19, 0, 21, tzinfo=UTC)
    _ban(gate, now)
    symbols[:] = [SYMBOL]
    publisher.observe(now=now)
    symbols.clear()  # sources dropped (watchlist change) while the ban is still on
    publisher.observe(now=now + timedelta(seconds=30))
    assert pages == ["market_source_failover_active"]

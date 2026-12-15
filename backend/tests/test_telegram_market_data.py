"""Exchange data for Telegram market conditions: venues, failover, budget, monitor, entry.

No real network: every read goes through ``httpx.MockTransport``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import httpx

from app.market_contracts.adapters.binance_rest_gate import BinanceRestGate
from app.market_contracts.adapters.bybit_usdt_perpetual import BYBIT_ALLOWED_HOSTS
from app.market_contracts.adapters.http import ReadOnlyHttpGetClient
from app.market_contracts.adapters.request_budget import SlidingWeightBudget
from app.telegram_trade_instructions.market_conditions import (
    DataCheck,
    MarketCondition,
    MarketConditionKind,
    build_condition,
    check,
)
from app.telegram_trade_instructions.market_data import (
    BINANCE_PATHS,
    BYBIT_NO_FLOW,
    BYBIT_PATHS,
    BinanceReader,
    BybitReader,
    MarketConditionsFeed,
)

D = Decimal
K = MarketConditionKind
NOW = datetime(2026, 12, 7, 12, 0, 30, tzinfo=UTC)
NOW_MS = int(NOW.timestamp() * 1000)
STEP_MS = 5 * 60 * 1000


def _c(kind: K, comparator: str, **fields: object) -> MarketCondition:
    built = build_condition(kind, comparator, **fields)  # type: ignore[arg-type]
    assert isinstance(built, MarketCondition), built
    return built


FUNDING = _c(K.FUNDING, "below", threshold=D(0))
OI = _c(K.OPEN_INTEREST, "rising", threshold=D(1), window_minutes=60)
LS = _c(K.LONG_SHORT, "above", threshold=D("1.2"))
CVD = _c(K.CVD, "rising", candles=3)
ALL = (FUNDING, OI, LS, CVD)


class Binance:
    """Fake fapi.binance.com. ``fail`` maps a path to an HTTP status."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.fail: dict[str, int] = {}
        self.ls_payload: Any = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        if path in self.fail:
            return httpx.Response(self.fail[path], json={"code": -1003, "msg": "slow down"})
        symbol = request.url.params["symbol"]
        if path == "/fapi/v1/premiumIndex":
            return httpx.Response(
                200, json={"symbol": symbol, "lastFundingRate": "-0.00004200", "time": NOW_MS}
            )
        if path == "/futures/data/openInterestHist":
            limit = int(request.url.params["limit"])
            latest = NOW_MS - 30_000
            rows = [
                {
                    "symbol": symbol,
                    "sumOpenInterest": "100" if i < limit - 1 else "101.5",
                    "sumOpenInterestValue": "1",
                    "timestamp": latest - STEP_MS * (limit - 1 - i),
                }
                for i in range(limit)
            ]
            return httpx.Response(200, json=rows)
        if path == "/futures/data/globalLongShortAccountRatio":
            payload = self.ls_payload or [
                {"symbol": symbol, "longShortRatio": "1.4200", "timestamp": NOW_MS - 60_000}
            ]
            return httpx.Response(200, json=payload)
        if path == "/fapi/v1/klines":
            limit = int(request.url.params["limit"])
            last_close = NOW_MS - 30_000
            rows = []
            for i in range(limit):  # the last row is the forming candle
                close = last_close + STEP_MS * (i - limit + 2)
                rows.append(
                    [close - STEP_MS, "1", "1", "1", "1", "10", close - 1, "10", 5, "7", "7", "0"]
                )
            return httpx.Response(200, json=rows)
        return httpx.Response(404)


class Bybit:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.ret_code = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        assert request.url.params["category"] == "linear"
        symbol = request.url.params["symbol"]
        if self.ret_code:
            return httpx.Response(200, json={"retCode": self.ret_code, "result": {}})
        if path == "/v5/market/tickers":
            rows = [{"symbol": symbol, "fundingRate": "0.0001"}]
        elif path == "/v5/market/open-interest":
            limit = int(request.url.params["limit"])
            latest = NOW_MS - 60_000
            rows = [
                {"openInterest": "200", "timestamp": str(latest - STEP_MS * i)}
                for i in range(limit)
            ]
        else:
            rows = [{"symbol": symbol, "buyRatio": "0.55", "sellRatio": "0.45",
                     "timestamp": str(NOW_MS - 60_000)}]  # fmt: skip
        return httpx.Response(200, json={"retCode": 0, "result": {"list": rows}, "time": NOW_MS})


class Monotonic:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(round(seconds, 3))
        self.now += seconds


def _world(
    *, gate: BinanceRestGate | None = None, budget: SlidingWeightBudget | None = None
) -> tuple[MarketConditionsFeed, Binance, Bybit, Monotonic, SlidingWeightBudget]:
    binance, bybit, mono = Binance(), Bybit(), Monotonic()
    budget = budget or SlidingWeightBudget(limit=1200)
    binance_client = ReadOnlyHttpGetClient(
        base_url="https://fapi.binance.com",
        timeout_seconds=1,
        transport=httpx.MockTransport(binance),
        allowed_paths=BINANCE_PATHS,
        budget=budget,
        rest_gate=gate or BinanceRestGate(),
        fail_fast_rate_limits=True,
    )
    bybit_client = ReadOnlyHttpGetClient(
        base_url="https://api.bybit.com",
        timeout_seconds=1,
        transport=httpx.MockTransport(bybit),
        allowed_hosts=BYBIT_ALLOWED_HOSTS,
        allowed_paths=BYBIT_PATHS,
        failure_label="Bybit USDT perpetual",
        fail_fast_rate_limits=True,
    )
    feed = MarketConditionsFeed(
        [BinanceReader(binance_client), BybitReader(bybit_client)],
        clock=lambda: NOW,
        monotonic=mono,
        sleep=mono.sleep,
        min_request_interval=0.5,
    )
    return feed, binance, bybit, mono, budget


def test_binance_snapshot_reads_each_metric_once_per_coin_however_many_instructions() -> None:
    feed, binance, bybit, mono, budget = _world()
    for _ in range(50):
        feed.track(uuid4(), "ETH", ALL)
    for _ in range(20):
        feed.track(uuid4(), "btc", (FUNDING,))
    assert feed.refresh_once() == 2
    # One read per metric per coin: 4 for ETH, 1 for BTC; nothing from Bybit.
    assert sorted(binance.calls) == sorted(
        [
            "/fapi/v1/premiumIndex",
            "/fapi/v1/premiumIndex",
            "/futures/data/openInterestHist",
            "/futures/data/globalLongShortAccountRatio",
            "/fapi/v1/klines",
        ]
    )
    assert bybit.calls == [] and feed.requests == 5
    # Spaced, never a burst: each read after the first waited the interval.
    assert mono.slept == [0.5, 0.5, 0.5, 0.5]
    # Every read was charged to the shared weight budget (all weight 1 here).
    assert sum(weight for _, weight in budget._events) == 5
    eth = feed.check("ETH", ALL)
    assert eth.met, eth.text()
    assert "funding -0.0042%" in eth.text() and "open interest +1.50% over 1h" in eth.text()
    assert "CVD +12 ETH over the last 3 5m candles, takers bought 70%" in eth.text()
    assert "Data: Binance USD-M" in eth.text()
    assert feed.snapshot("ETH").venue == "binance"  # type: ignore[union-attr]
    assert len(feed.snapshot("ETH").open_interest) == 13  # type: ignore[union-attr]


def test_klines_read_stays_at_weight_one() -> None:
    feed, binance, _, _, _ = _world()
    feed.track(uuid4(), "ETH", (_c(K.CVD, "rising", candles=50),))
    feed.refresh_once()
    assert binance.calls == ["/fapi/v1/klines"]  # limit 51 < 100: weight 1


def test_a_rate_limited_primary_switches_the_whole_snapshot_to_bybit() -> None:
    gate = BinanceRestGate()
    feed, binance, _bybit, _, _ = _world(gate=gate)
    feed.track(uuid4(), "ETH", ALL)
    binance.fail["/futures/data/openInterestHist"] = 429
    feed.refresh_once()
    # Binance answered funding, then refused OI: nothing from Binance is kept.
    assert binance.calls == ["/fapi/v1/premiumIndex", "/futures/data/openInterestHist"]
    snap = feed.snapshot("ETH")
    assert snap is not None and snap.venue == "bybit"
    assert snap.funding is not None and snap.funding.value == D("0.0100")  # Bybit's rate
    assert snap.unavailable == {"cvd": BYBIT_NO_FLOW}
    result = feed.check("ETH", (FUNDING, OI, LS))
    assert result.reason == "data_not_met"  # Bybit funding is positive
    assert "Data: Bybit (failover)" in result.text()
    assert feed.check("ETH", (CVD,)).reason == "data_unavailable"
    # The 429 closed the process gate: the next pass sends nothing to Binance.
    assert gate.remaining() is not None
    feed.refresh_once()
    assert len(binance.calls) == 2 and feed.snapshot("ETH").venue == "bybit"  # type: ignore[union-attr]


def test_a_banned_primary_is_never_called_while_the_gate_is_closed() -> None:
    gate = BinanceRestGate()
    gate.note_failure("ban", 600.0)
    feed, binance, bybit, _, _ = _world(gate=gate)
    feed.track(uuid4(), "SOL", (FUNDING, LS))
    feed.refresh_once()
    assert binance.calls == [] and bybit.calls == ["/v5/market/tickers", "/v5/market/account-ratio"]
    assert feed.check("SOL", (LS,)).met


def test_both_venues_down_means_no_fresh_data_and_the_old_snapshot_ages_out() -> None:
    clock = {"now": NOW}
    feed, binance, bybit, _, _ = _world()
    feed._clock = lambda: clock["now"]
    feed.track(uuid4(), "ETH", (FUNDING,))
    feed.refresh_once()
    assert feed.check("ETH", (FUNDING,)).met
    binance.fail["/fapi/v1/premiumIndex"] = 503
    bybit.ret_code = 10001
    clock["now"] = NOW + timedelta(minutes=6)
    assert feed.refresh_coin("ETH", feed.tracked_needs()["ETH"]) is None
    stale = feed.check("ETH", (FUNDING,))
    assert not stale.met and stale.reason == "data_unavailable" and "stale" in stale.text()


def test_an_unreadable_metric_stays_on_the_venue_that_answered() -> None:
    feed, binance, bybit, _, _ = _world()
    binance.ls_payload = [{"symbol": "ETHUSDT", "longShortRatio": "lots"}]
    feed.track(uuid4(), "ETH", (FUNDING, LS))
    feed.refresh_once()
    snap = feed.snapshot("ETH")
    assert snap is not None and snap.venue == "binance" and bybit.calls == []
    assert snap.unavailable == {"long_short_ratio": "the exchange's answer was unreadable"}
    assert feed.check("ETH", (FUNDING,)).met
    assert feed.check("ETH", (FUNDING, LS)).reason == "data_unavailable"


def test_check_now_reuses_a_recent_snapshot_and_reads_once_otherwise() -> None:
    clock = {"now": NOW}
    feed, binance, _, _, _ = _world()
    feed._clock = lambda: clock["now"]
    assert feed.check_now("ETH", (FUNDING,)).met
    clock["now"] = NOW + timedelta(seconds=15)
    for _ in range(10):
        feed.check_now("ETH", (FUNDING,))
    assert binance.calls == ["/fapi/v1/premiumIndex"]
    clock["now"] = NOW + timedelta(seconds=25)
    feed.check_now("ETH", (FUNDING,))
    assert len(binance.calls) == 2
    # A need the cached snapshot does not cover is read at once.
    feed.check_now("ETH", (FUNDING, LS))
    assert binance.calls[-1] == "/futures/data/globalLongShortAccountRatio"


def test_untracked_coins_are_not_read() -> None:
    feed, binance, _, _, _ = _world()
    key = uuid4()
    feed.track(key, "ETH", (FUNDING,))
    feed.untrack(key)
    assert feed.refresh_once() == 0 and binance.calls == []


def test_a_new_instruction_reads_only_its_own_coin_ahead_of_the_cadence() -> None:
    feed, binance, _, _, _ = _world()
    feed.track(uuid4(), "ETH", (FUNDING,))
    assert feed.refresh_once() == 1
    binance.calls.clear()
    feed.track(uuid4(), "BTC", (FUNDING,))
    assert feed.refresh_pending() == 1
    assert len(binance.calls) == 1  # BTC only; ETH keeps its 60 s cadence
    assert feed.refresh_pending() == 0


def test_the_cached_flow_never_holds_the_candle_forming_at_fetch() -> None:
    feed, _, _, _, _ = _world()
    feed.track(uuid4(), "ETH", (CVD,))
    feed.refresh_once()
    snap = feed.snapshot("ETH")
    assert snap is not None
    assert all(k.close_time <= snap.fetched_at for k in snap.flows["5m"])


def test_a_settled_watch_is_untracked_and_its_coin_not_read_again() -> None:
    from app.telegram_trade_instructions.feed import BloFinCandleFeed
    from app.telegram_trade_instructions.monitor import ConditionMonitor
    from tests.test_telegram_trade_instructions_conditions import (
        T0,
        FakeConnection,
        _Clock,
        _push,
        _watched,
    )

    feed_world, binance, _, _, _ = _world()
    clock = _Clock(T0 + timedelta(minutes=27, seconds=1))
    candles = BloFinCandleFeed(
        connect=lambda url: FakeConnection([]), clock=clock, backfill=lambda i, t: []
    )
    candles._set_connection(FakeConnection([]))
    met: list[object] = []
    monitor = ConditionMonitor(
        candles,
        on_met=lambda i, d: met.append(i),
        market=feed_world,
        clock=lambda: NOW,
    )
    candles._on_close = monitor.on_candle_close
    identity = uuid4()
    monitor.watch(identity, "ETH-USDT", _watched(data=(FUNDING,)))
    assert feed_world.refresh_once() == 1
    candles.handle_message(_push(26, "109", confirm="1"))  # level reached, funding -0.0042%
    assert met == [identity]
    binance.calls.clear()
    assert feed_world.refresh_once() == 0 and binance.calls == []
    assert monitor.data_check(identity) is None


def test_build_feed_follows_the_perpetual_evidence_source() -> None:
    from app.core.config import Settings
    from app.telegram_trade_instructions.market_data import build_market_conditions_feed

    replay = Settings(_env_file=None, perpetual_evidence_source="replay")  # type: ignore[call-arg]
    assert build_market_conditions_feed(replay) is None
    live = Settings(  # type: ignore[call-arg]
        _env_file=None,
        perpetual_evidence_source="binance_usdm",
        perpetual_evidence_secondary_source="bybit_usdt_perpetual",
    )
    feed = build_market_conditions_feed(live)
    assert feed is not None and [r.venue for r in feed._readers] == ["binance", "bybit"]
    assert Settings(_env_file=None).telegram_market_conditions_enabled is False  # type: ignore[call-arg]


# ---------------------------------------------------------------- monitor


class FakeMarket:
    def __init__(self) -> None:
        self.tracked: dict[object, tuple[str, tuple[MarketCondition, ...]]] = {}
        self.result: Callable[[], DataCheck] = lambda: check([FUNDING], None, now=NOW)

    def track(self, key: object, coin: str, conditions: tuple[MarketCondition, ...]) -> None:
        self.tracked[key] = (coin, conditions)

    def untrack(self, key: object) -> None:
        self.tracked.pop(key, None)

    def untrack_all(self) -> None:
        self.tracked.clear()

    def check(self, coin: str, conditions: tuple[MarketCondition, ...]) -> DataCheck:
        return self.result()


def test_monitor_holds_a_reached_level_until_the_data_holds_and_tells_once() -> None:
    from app.telegram_trade_instructions.feed import BloFinCandleFeed
    from app.telegram_trade_instructions.monitor import ConditionMonitor
    from tests.test_telegram_trade_instructions_conditions import (
        T0,
        FakeConnection,
        _Clock,
        _push,
        _watched,
    )

    clock = _Clock(T0 + timedelta(minutes=27, seconds=1))
    feed = BloFinCandleFeed(
        connect=lambda url: FakeConnection([]), clock=clock, backfill=lambda i, t: []
    )
    feed._set_connection(FakeConnection([]))
    market = FakeMarket()
    met: list[object] = []
    notes: list[tuple[object, DataCheck]] = []
    now = {"at": T0}
    monitor = ConditionMonitor(
        feed,
        on_met=lambda i, d: met.append(i),
        market=market,  # type: ignore[arg-type]
        on_note=lambda i, c: notes.append((i, c)),
        clock=lambda: now["at"],
    )
    feed._on_close = monitor.on_candle_close
    identity = uuid4()
    monitor.watch(identity, "ETH-USDT", _watched(data=(FUNDING,)))
    assert market.tracked[identity] == ("ETH", (FUNDING,))
    positive = DataCheck(False, "data_not_met", (), "Binance USD-M, read 3 s ago")
    market.result = lambda: positive
    feed.handle_message(_push(25, "107", confirm="1"))  # level not reached: data not read
    assert monitor.last_reason(identity) == "level_not_reached"
    assert monitor.data_check(identity) is None
    feed.handle_message(_push(26, "109", confirm="1"))  # level reached, data says no
    assert met == [] and monitor.last_reason(identity) == "data_not_met"
    assert monitor.data_check(identity) is positive
    now["at"] = T0 + timedelta(minutes=16)
    feed.handle_message(_push(27, "109", confirm="1"))  # 16 min blocked: told once
    feed.handle_message(_push(28, "109", confirm="1"))
    assert [(i, c.reason) for i, c in notes] == [(identity, "data_not_met")]
    market.result = lambda: check([FUNDING], None, now=NOW)  # unavailable: still no entry
    feed.handle_message(_push(29, "109", confirm="1"))
    assert met == [] and monitor.last_reason(identity) == "data_unavailable"
    holds = DataCheck(True, "data_met", (), "Binance USD-M, read 2 s ago")
    market.result = lambda: holds
    feed.handle_message(_push(30, "109", confirm="1"))
    assert met == [identity]
    # Settled: the coin is no longer refreshed and its data state is gone.
    assert identity not in market.tracked and monitor.data_check(identity) is None
    monitor.forget(identity)
    assert identity not in market.tracked and monitor.data_check(identity) is None


def test_monitor_without_a_market_never_passes_data_conditions() -> None:
    from app.telegram_trade_instructions.feed import BloFinCandleFeed
    from app.telegram_trade_instructions.monitor import ConditionMonitor
    from tests.test_telegram_trade_instructions_conditions import (
        T0,
        FakeConnection,
        _Clock,
        _push,
        _watched,
    )

    clock = _Clock(T0 + timedelta(minutes=27, seconds=1))
    feed = BloFinCandleFeed(
        connect=lambda url: FakeConnection([]), clock=clock, backfill=lambda i, t: []
    )
    feed._set_connection(FakeConnection([]))
    met: list[object] = []
    monitor = ConditionMonitor(feed, on_met=lambda i, d: met.append(i))
    feed._on_close = monitor.on_candle_close
    identity = uuid4()
    monitor.watch(identity, "ETH-USDT", _watched(data=(FUNDING,)))
    feed.handle_message(_push(26, "109", confirm="1"))
    assert met == [] and monitor.last_reason(identity) == "data_unavailable"
    assert "switched off" in monitor.data_check(identity).text()  # type: ignore[union-attr]


# ---------------------------------------------------------------- executor


class NowMarket:
    def __init__(self, result: DataCheck) -> None:
        self.result = result
        self.asked: list[tuple[str, tuple[MarketCondition, ...]]] = []

    def check_now(self, coin: str, conditions: tuple[MarketCondition, ...]) -> DataCheck:
        self.asked.append((coin, conditions))
        return self.result


def test_now_entry_checks_the_data_once_and_never_enters_when_it_fails() -> None:
    from app.telegram_trade_instructions.inbound import StageClock
    from tests.test_telegram_trade_instructions_execution import _armed, _world

    _, _, venue, _, executor = _world()
    plan = _armed("long BTC now sl 59400 if funding is negative")
    venue.calls.clear()  # type: ignore[attr-defined]
    off = executor.arm(plan, instruction_id=uuid4(), risk_usd=D("100"), stages=StageClock())
    assert off.state == "refused" and off.reason == "market_conditions_off"
    assert venue.calls == []  # type: ignore[attr-defined]
    failed = check(
        [FUNDING],
        None,
        now=NOW,
        unavailable_reason="no fresh funding rate",
    )
    market = NowMarket(failed)
    executor.attach_market(market)  # type: ignore[arg-type]
    refused = executor.arm(plan, instruction_id=uuid4(), risk_usd=D("100"), stages=StageClock())
    assert refused.state == "refused" and refused.reason == "data_unavailable"
    assert refused.message is not None and "funding is negative: no fresh funding rate" in (
        refused.message
    )
    assert market.asked == [("BTC", (FUNDING,))]
    assert venue.calls == []  # type: ignore[attr-defined]


def test_now_entry_goes_through_the_normal_path_when_the_data_holds() -> None:
    from app.telegram_trade_instructions.inbound import StageClock
    from tests.test_telegram_trade_instructions_execution import _armed, _world

    _, _, venue, _, executor = _world()
    holds = DataCheck(True, "data_met", (), "Binance USD-M, read 1 s ago")
    executor.attach_market(NowMarket(holds))  # type: ignore[arg-type]
    result = executor.arm(
        _armed("long BTC now sl 59400 if funding is negative"),
        instruction_id=uuid4(),
        risk_usd=D("100"),
        stages=StageClock(),
    )
    assert result.state == "entered", result
    assert result.data_note == "Data: Binance USD-M, read 1 s ago"
    assert any(call.startswith("POST") for call in venue.calls)  # type: ignore[attr-defined]


def test_level_with_data_conditions_is_watched_never_rested_on_blofin() -> None:
    from tests.test_telegram_trade_instructions_execution import _armed, _world

    _, _, _, _, executor = _world(
        telegram_trade_venue_triggers_enabled=True, governed_demo_data_mode_enabled=True
    )
    assert executor.venue_route(_armed("long BTC 61000 sl 60500"))
    assert not executor.venue_route(_armed("long BTC 61000 sl 60500 if funding is negative"))


# ---------------------------------------------------------------- owner messages


def test_owner_is_told_the_data_values_on_wait_entry_and_expiry() -> None:
    from app.telegram_trade_instructions.inbound import ArmResult
    from tests.test_telegram_trade_instructions_inbound import NOW as INBOUND_NOW
    from tests.test_telegram_trade_instructions_inbound import FakeExecutor, _send
    from tests.test_telegram_trade_instructions_inbound import _world as inbound_world

    class DataExecutor(FakeExecutor):
        note: str | None = "✗ funding +0.0100% (needed below 0%)\nData: Binance USD-M, read 4 s ago"

        def data_note(self, instruction_id: object) -> str | None:
            return self.note

    world = inbound_world(DataExecutor())
    _send(world, "long ETH @3100 sl 3050 if funding is negative exp 30m")
    (row,) = world.store.rows.values()
    armed_reply = world.replier.sent[-1][0]
    assert "Only if: funding is negative" in armed_reply
    world.inbound.executor_event(
        row.id, ArmResult(state="note", reason="data_not_met", message="Waiting: data"), "x"
    )
    assert world.replier.sent[-1][0].startswith("Waiting: data\nETH long")
    assert row.state == "armed"  # a note never moves the row
    world.clock.now = INBOUND_NOW + timedelta(minutes=31)
    assert world.inbound.sweep_expired() == 1
    expired = world.replier.sent[-1][0]
    assert expired.startswith("Expired, nothing entered: ETH long")
    assert "Last exchange-data check:\n✗ funding +0.0100% (needed below 0%)" in expired

    world2 = inbound_world(DataExecutor())
    _send(world2, "long ETH @3100 sl 3050 if funding is negative")
    (row2,) = world2.store.rows.values()
    world2.executor.note = "✓ funding -0.0042% (needed below 0%)"  # type: ignore[union-attr]
    world2.inbound.executor_event(row2.id, ArmResult(state="entered"), "conditions_met")
    entered = world2.replier.sent[-1][0]
    assert entered.startswith("✅ Entered: ETH long")
    assert entered.endswith("held.\n✓ funding -0.0042% (needed below 0%)")

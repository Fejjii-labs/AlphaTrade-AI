"""Telegram market alerts: phrasings, the create_alert intent, the math and the watcher."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from app.telegram_trade_instructions.alert_eval import (
    AlertParameters,
    LevelSet,
    in_zone,
    nearest_level,
    structure_levels,
    tick_range,
    volume_dry,
    volume_reading,
    volume_spike,
)
from app.telegram_trade_instructions.alert_watch import (
    PHASE_REARM,
    AlertEvent,
    AlertWatcher,
    ArmedAlert,
    LevelBook,
)
from app.telegram_trade_instructions.alerts import (
    ALERT_INTENT,
    AlertArgs,
    AlertKind,
    AlertNeedsInput,
    args_from_payload,
    args_from_tool,
    claims,
    parse_alert_command,
    watch_words,
)
from app.telegram_trade_instructions.conditions import Candle

D = Decimal
NOW = datetime(2026, 12, 7, 14, 30, tzinfo=UTC)


# ---------------------------------------------------------------- phrasings


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("tell me when SOL hits 145", AlertArgs("SOL", AlertKind.PRICE_CROSS, price=D("145"))),
        (
            "alert me if BTC drops below 98k",
            AlertArgs("BTC", AlertKind.PRICE_CROSS, price=D("98000"), direction="below"),
        ),
        (
            "Notify me when ETH goes above $3,250.",
            AlertArgs("ETH", AlertKind.PRICE_CROSS, price=D("3250"), direction="above"),
        ),
        ("notify me when volume spikes on HYPE", AlertArgs("HYPE", AlertKind.VOLUME_SPIKE)),
        ("tell me when HYPE volume dries up", AlertArgs("HYPE", AlertKind.VOLUME_DRY)),
        (
            "ping me when volume picks up on PEPE on 1m",
            AlertArgs("PEPE", AlertKind.VOLUME_SPIKE, timeframe="1m"),
        ),
        (
            "alert me when BTC reaches support",
            AlertArgs("BTC", AlertKind.LEVEL_TOUCH, direction="support"),
        ),
        (
            "alert me when BTC reaches support/resistance on the 4h",
            AlertArgs("BTC", AlertKind.LEVEL_TOUCH, direction="either", timeframe="4h"),
        ),
        (
            "let me know when ETH tests resistance within 0.5%",
            AlertArgs(
                "ETH", AlertKind.LEVEL_TOUCH, direction="resistance", proximity_percent=D("0.5")
            ),
        ),
        (
            "when ETH hits 3180 and volume slows, tell me",
            AlertArgs("ETH", AlertKind.PRICE_CROSS, price=D("3180"), volume_condition="slows"),
        ),
        (
            "tell me every time BTC crosses 100k for a week",
            AlertArgs(
                "BTC", AlertKind.PRICE_CROSS, price=D("100000"), repeat=True, expiry_hours=D(168)
            ),
        ),
        (
            "alert me whenever SOL dips below 140 for 6h",
            AlertArgs(
                "SOL",
                AlertKind.PRICE_CROSS,
                price=D("140"),
                direction="below",
                repeat=True,
                expiry_hours=D(6),
            ),
        ),
    ],
)
def test_phrasings_read_into_typed_alerts(text: str, expected: AlertArgs) -> None:
    assert parse_alert_command(text) == expected
    assert claims(text)


@pytest.mark.parametrize(
    "text",
    [
        "can you tell me when SOL hits 145?",  # a question: chat
        "what is BTC support",  # no ask
        "tell me about SOL",  # no trigger
        "tell me when to long BTC at 98k",  # a side word: never an alert
        "tell me when SOL hits 145 so I can buy",
        "long ETH now sl 3120",  # a trade
        "short BTC 98500 sl 99200",
        "tell me when my favourite coin pumps",
        "tell me when it hits 145",  # no coin
        "list",
        "cancel all",
    ],
)
def test_near_misses_are_not_alerts(text: str) -> None:
    assert parse_alert_command(text) is None
    assert not claims(text)


@pytest.mark.parametrize(
    ("text", "missing"),
    [
        ("notify me when volume spikes on HYPE on 15m", "timeframe"),
        ("alert me when BTC reaches support on 5m", "timeframe"),
        ("tell me when SOL hits 145 on 5m", "timeframe"),
        ("alert me when BTC reaches support within 5%", "proximity"),
    ],
)
def test_alert_shapes_with_a_bad_piece_ask_for_it(text: str, missing: str) -> None:
    outcome = parse_alert_command(text)
    assert isinstance(outcome, AlertNeedsInput) and outcome.missing == missing


def test_intent_is_a_typed_tool_and_round_trips() -> None:
    assert ALERT_INTENT["name"] == "create_alert"
    assert set(ALERT_INTENT["parameters"]["properties"]["kind"]["enum"]) == {
        "price_cross",
        "volume_spike",
        "volume_dry",
        "level_touch",
    }
    args = args_from_tool({"coin": "sol", "kind": "price_cross", "price": 145, "repeat": True})
    assert args == AlertArgs("SOL", AlertKind.PRICE_CROSS, price=D("145"), repeat=True)
    assert args_from_payload(args.to_payload()) == args
    level = args_from_tool({"coin": "BTC", "kind": "level_touch"})
    assert isinstance(level, AlertArgs) and level.direction == "either"
    assert isinstance(args_from_tool({"coin": "BTC", "kind": "pump"}), AlertNeedsInput)
    bad = args_from_tool({"coin": "BTC", "kind": "volume_spike", "price": 1})
    assert isinstance(bad, AlertNeedsInput) and bad.missing == "price"


def test_watch_words_are_plain_and_use_dollars() -> None:
    words = {"volume_timeframe": "5m", "level_timeframe": "1h"}
    args = AlertArgs("BTC", AlertKind.PRICE_CROSS, price=D("98000"), direction="below")
    assert watch_words(args, **words) == "BTC drops to $98,000"
    assert watch_words(AlertArgs("HYPE", AlertKind.VOLUME_SPIKE), **words) == (
        "HYPE volume spike (5m)"
    )
    level = AlertArgs("BTC", AlertKind.LEVEL_TOUCH, direction="either", volume_condition="slows")
    assert watch_words(level, **words) == "BTC near support or resistance (1h) and volume slows"


# ---------------------------------------------------------------- math


def _candle(minute: int, *, close: str = "100", high: str | None = None, low: str | None = None,
            volume: str = "10", step: int = 60) -> Candle:  # fmt: skip
    return Candle(
        open_time=NOW + timedelta(seconds=minute * step),
        open=D(close),
        high=D(high or close),
        low=D(low or close),
        close=D(close),
        volume=D(volume),
    )


def test_volume_spike_is_above_three_times_the_prior_twenty_candle_mean() -> None:
    params = AlertParameters()
    prior = [_candle(i, volume="10") for i in range(20)]
    exactly = volume_reading([*prior, _candle(20, volume="30")], 20)
    assert exactly is not None and exactly.ratio == 3 and not volume_spike(exactly, params)
    spike = volume_reading([*prior, _candle(20, volume="31")], 20)
    assert spike is not None and volume_spike(spike, params) and spike.average == 10
    dry = volume_reading([*prior, _candle(20, volume="4.9")], 20)
    assert dry is not None and volume_dry(dry, params) and not volume_spike(dry, params)
    assert volume_reading(prior, 20) is None  # needs 21 candles
    assert volume_reading([_candle(i, volume="0") for i in range(21)], 20) is None


def test_level_proximity_names_the_nearest_level() -> None:
    levels = LevelSet(supports=(D("96000"), D("97000")), resistances=(D("99000"),))
    near = nearest_level(levels, D("97250"), "support")
    assert near is not None and near.price == D("97000") and near.which == "support"
    assert near.distance_percent < D("0.3")  # 250 / 97000 = 0.26%
    assert in_zone(near, D("0.3"))
    far = nearest_level(levels, D("98000"), "either")
    assert far is not None and far.which == "resistance" and not in_zone(far, D("0.3"))
    assert nearest_level(LevelSet(), D("1"), "either") is None


def test_structure_levels_come_from_the_bots_swing_code() -> None:
    # 15m candles: 4 make one 1h bar; a swing needs two lower highs on each side.
    highs = [100, 101, 105, 101, 100, 99, 100]
    candles = []
    for hour, top in enumerate(highs):
        for quarter in range(4):
            candles.append(
                Candle(
                    open_time=datetime(2026, 12, 7, hour, 15 * quarter, tzinfo=UTC),
                    open=D(top - 2),
                    high=D(top),
                    low=D(top - 5) if hour != 5 else D(80),
                    close=D(top - 1),
                    volume=D(1),
                )
            )
    levels = structure_levels(candles)
    assert D(105) in levels.resistances


def test_tick_range_counts_only_new_extremes_inside_one_minute() -> None:
    first = _candle(0, close="100", high="104", low="96")
    assert tick_range(None, first).high == D("104")
    same = _candle(0, close="101", high="104", low="96")
    tick = tick_range(first, same)
    assert (tick.high, tick.low) == (D("101"), D("101"))  # the old high predates the push
    higher = _candle(0, close="102", high="106", low="96")
    assert tick_range(same, higher).high == D("106")


# ---------------------------------------------------------------- watcher


class FakeFeed:
    def __init__(self) -> None:
        self.live = True
        self.closed: dict[str, list[Candle]] = {}
        self.subscribed: list[tuple[str, str]] = []
        self.unsubscribed: list[tuple[str, str]] = []

    def subscribe(self, instrument: str, timeframe: str = "1m") -> None:
        self.subscribed.append((instrument, timeframe))

    def unsubscribe(self, instrument: str, timeframe: str = "1m") -> None:
        self.unsubscribed.append((instrument, timeframe))

    def closed_candles(self, instrument: str, timeframe: str = "1m") -> tuple[Candle, ...]:
        return tuple(self.closed.get(timeframe, []))

    def is_fresh(self, instrument: str, timeframe: str = "1m") -> bool:
        return self.live

    def reference(self, instrument: str) -> object:
        from types import SimpleNamespace

        return SimpleNamespace(price=D("100"), is_live=self.live)

    def start(self) -> None: ...

    def stop(self) -> None: ...


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def _watcher(
    levels: LevelSet | None = None,
) -> tuple[AlertWatcher, FakeFeed, Clock, list[AlertEvent]]:
    feed, clock, events = FakeFeed(), Clock(), []

    def notify(alert: ArmedAlert, event: AlertEvent) -> bool:
        events.append(event)
        return alert.args.repeat

    book = LevelBook(fetch=lambda *_: [])
    if levels is not None:
        book._cache[("BTC-USDT", "1h")] = (0.0, levels)
    watcher = AlertWatcher(feed, notify=notify, levels=book, params=AlertParameters(), clock=clock)
    return watcher, feed, clock, events


def _armed(args: AlertArgs, **kw: object) -> ArmedAlert:
    return ArmedAlert(
        alert_id=uuid4(), args=args, armed_at=NOW, expires_at=NOW + timedelta(hours=8), **kw
    )  # type: ignore[arg-type]


def _push(watcher: AlertWatcher, coin: str, second: int, close: str, **kw: str) -> None:
    candle = Candle(
        open_time=NOW + timedelta(minutes=second // 60),
        open=D(close),
        high=D(kw.get("high", close)),
        low=D(kw.get("low", close)),
        close=D(close),
        volume=D(1),
    )
    watcher.on_update(f"{coin}-USDT", "1m", candle)


def test_price_cross_fires_on_the_live_push_once() -> None:
    watcher, feed, _, events = _watcher()
    alert = _armed(AlertArgs("SOL", AlertKind.PRICE_CROSS, price=D("145"), direction="above"))
    watcher.watch(alert)
    assert ("SOL-USDT", "1m") in feed.subscribed
    _push(watcher, "SOL", 0, "144")
    assert events == []
    _push(watcher, "SOL", 60, "144.5", high="145.1")  # a wick inside the minute counts
    assert len(events) == 1 and events[0].price == D("144.5")
    assert not watcher.watching(alert.alert_id)  # once: gone before the message
    _push(watcher, "SOL", 120, "146")
    assert len(events) == 1


def test_price_cross_below_and_stale_feed_never_alerts() -> None:
    watcher, feed, _, events = _watcher()
    watcher.watch(
        _armed(AlertArgs("BTC", AlertKind.PRICE_CROSS, price=D("98000"), direction="below"))
    )
    feed.live = False
    _push(watcher, "BTC", 0, "97900")
    assert events == []
    feed.live = True
    _push(watcher, "BTC", 60, "97950")
    assert len(events) == 1


def test_repeat_needs_a_fresh_cross_and_respects_the_cooldown() -> None:
    watcher, _, clock, events = _watcher()
    args = AlertArgs("SOL", AlertKind.PRICE_CROSS, price=D("145"), direction="above", repeat=True)
    alert = _armed(args)
    watcher.watch(alert)
    _push(watcher, "SOL", 0, "146")
    assert len(events) == 1 and alert.phase == PHASE_REARM
    _push(watcher, "SOL", 60, "147")  # still above: no new cross
    clock.now += timedelta(minutes=10)
    _push(watcher, "SOL", 120, "144")  # back below: re-armed
    _push(watcher, "SOL", 180, "145.5")  # crosses again inside the 30 min cooldown
    assert len(events) == 1
    clock.now += timedelta(minutes=25)
    _push(watcher, "SOL", 240, "146")  # still the used-up cross
    assert len(events) == 1
    _push(watcher, "SOL", 300, "143")
    _push(watcher, "SOL", 360, "145")
    assert len(events) == 2 and watcher.watching(alert.alert_id)


def test_already_past_at_arming_waits_for_the_cross_back() -> None:
    watcher, _, _, events = _watcher()
    args = AlertArgs("BTC", AlertKind.PRICE_CROSS, price=D("98000"), direction="below")
    watcher.watch(_armed(args, phase=PHASE_REARM))
    _push(watcher, "BTC", 0, "97500")
    assert events == []
    _push(watcher, "BTC", 60, "98100")
    _push(watcher, "BTC", 120, "97990")
    assert len(events) == 1


def _volume_feed(feed: FakeFeed, timeframe: str, last_volume: str) -> Candle:
    step = 300 if timeframe == "5m" else 60
    candles = [_candle(i, volume="10", step=step) for i in range(20)]
    candles.append(_candle(20, volume=last_volume, step=step))
    feed.closed[timeframe] = candles
    return candles[-1]


def test_volume_spike_alerts_on_the_closed_candle() -> None:
    watcher, feed, _, events = _watcher()
    alert = _armed(AlertArgs("HYPE", AlertKind.VOLUME_SPIKE))
    alert.armed_at = NOW + timedelta(minutes=200)  # armed after these candles closed
    watcher.watch(alert)
    assert ("HYPE-USDT", "5m") in feed.subscribed
    last = _volume_feed(feed, "5m", "45")
    watcher.on_close("HYPE-USDT", "5m", last)
    assert events == []  # the candle closed before arming
    alert.armed_at = NOW
    watcher.on_close("HYPE-USDT", "1m", last)  # wrong timeframe
    assert events == []
    watcher.on_close("HYPE-USDT", "5m", last)
    assert len(events) == 1 and events[0].volume is not None
    assert events[0].volume.ratio == D("4.5")


def test_volume_dry_and_no_spike_stay_quiet() -> None:
    watcher, feed, _, events = _watcher()
    watcher.watch(_armed(AlertArgs("HYPE", AlertKind.VOLUME_DRY)))
    watcher.on_close("HYPE-USDT", "5m", _volume_feed(feed, "5m", "6"))
    assert events == []
    watcher.on_close("HYPE-USDT", "5m", _volume_feed(feed, "5m", "4"))
    assert len(events) == 1


def test_level_alert_fires_inside_the_zone_and_names_the_level() -> None:
    levels = LevelSet(supports=(D("96000"),), resistances=(D("99000"),))
    watcher, _, _, events = _watcher(levels)
    watcher.watch(_armed(AlertArgs("BTC", AlertKind.LEVEL_TOUCH, direction="support")))
    _push(watcher, "BTC", 0, "96400")  # 0.42% away
    assert events == []
    _push(watcher, "BTC", 60, "96250")  # 0.26% away
    assert len(events) == 1 and events[0].level is not None
    assert events[0].level.price == D("96000") and events[0].level.which == "support"


def test_combo_waits_for_volume_to_slow_after_the_touch() -> None:
    watcher, feed, _, events = _watcher()
    args = AlertArgs(
        "ETH", AlertKind.PRICE_CROSS, price=D("3180"), direction="above", volume_condition="slows"
    )
    alert = _armed(args)
    watcher.watch(alert)
    feed.closed["1m"] = [_candle(i, volume="10") for i in range(23)]
    watcher.on_close("ETH-USDT", "1m", feed.closed["1m"][-1])
    assert events == []  # not touched yet
    _push(watcher, "ETH", 0, "3181")
    assert events == [] and alert.latched is not None
    watcher.on_close("ETH-USDT", "1m", feed.closed["1m"][-1])
    assert events == []  # volume steady
    slowing = [_candle(i, volume="10") for i in range(20)] + [
        _candle(20 + i, volume="3") for i in range(3)
    ]
    feed.closed["1m"] = slowing
    watcher.on_close("ETH-USDT", "1m", slowing[-1])
    assert len(events) == 1


def test_expired_and_forgotten_alerts_never_fire() -> None:
    watcher, _, clock, events = _watcher()
    alert = _armed(AlertArgs("SOL", AlertKind.PRICE_CROSS, price=D("145"), direction="above"))
    watcher.watch(alert)
    clock.now = alert.expires_at
    _push(watcher, "SOL", 0, "150")
    assert events == []
    clock.now = NOW
    watcher.forget_all()
    _push(watcher, "SOL", 60, "150")
    assert events == []


def test_channels_are_unsubscribed_only_when_no_alert_needs_them() -> None:
    watcher, feed, _, _ = _watcher()
    price = _armed(AlertArgs("SOL", AlertKind.PRICE_CROSS, price=D("145"), direction="above"))
    volume = _armed(AlertArgs("SOL", AlertKind.VOLUME_SPIKE))  # 1m + 5m
    other = _armed(AlertArgs("BTC", AlertKind.PRICE_CROSS, price=D("98000"), direction="below"))
    for alert in (price, volume, other):
        watcher.watch(alert)
    watcher.forget(price.alert_id)
    assert feed.unsubscribed == []  # the volume alert still needs SOL 1m
    watcher.forget(volume.alert_id)
    assert sorted(feed.unsubscribed) == [("SOL-USDT", "1m"), ("SOL-USDT", "5m")]
    watcher.forget_all()
    assert ("BTC-USDT", "1m") in feed.unsubscribed
    watcher.watch(price)  # resubscribes after a release
    assert feed.subscribed.count(("SOL-USDT", "1m")) == 3


def test_a_fired_one_shot_releases_its_channels_and_shared_ones_are_kept() -> None:
    watcher, feed, _, _ = _watcher()
    watcher._channel_in_use = lambda instrument, tf: (instrument, tf) == ("SOL-USDT", "1m")
    watcher.watch(
        _armed(AlertArgs("SOL", AlertKind.PRICE_CROSS, price=D("145"), direction="above"))
    )
    watcher.watch(
        _armed(AlertArgs("ETH", AlertKind.PRICE_CROSS, price=D("3000"), direction="above"))
    )
    _push(watcher, "SOL", 0, "146")
    _push(watcher, "ETH", 0, "3001")
    assert feed.unsubscribed == [("ETH-USDT", "1m")]  # SOL 1m is the trade watcher's


def test_price_latch_clears_when_the_price_retreats_beyond_the_level() -> None:
    watcher, feed, _, events = _watcher()
    args = AlertArgs(
        "SOL", AlertKind.PRICE_CROSS, price=D("145"), direction="above", volume_condition="slows"
    )
    alert = _armed(args)
    watcher.watch(alert)
    _push(watcher, "SOL", 0, "145.5")
    assert alert.latched == D("145.5")
    _push(watcher, "SOL", 60, "145")  # inside the hysteresis: still latched
    assert alert.latched is not None
    _push(watcher, "SOL", 120, "143")  # well below: stale
    assert alert.latched is None
    feed.closed["1m"] = [_candle(i, volume="10") for i in range(20)] + [
        _candle(20 + i, volume="3") for i in range(3)
    ]
    watcher.on_close("SOL-USDT", "1m", feed.closed["1m"][-1])
    assert events == []  # no combo from the stale touch


def test_first_tick_ignores_the_forming_minutes_range_before_arming() -> None:
    watcher, _, _, events = _watcher()
    alert = _armed(AlertArgs("SOL", AlertKind.PRICE_CROSS, price=D("145"), direction="above"))
    alert.armed_at = NOW + timedelta(seconds=30)
    watcher.watch(alert)
    # The minute opened at NOW (before arming) and wicked to 146 before the alert existed.
    _push(watcher, "SOL", 0, "144", high="146")
    assert events == []
    _push(watcher, "SOL", 60, "144.5", high="145.2")  # a new minute: its range counts
    assert len(events) == 1


# ---------------------------------------------------------------- wiring and safety


def test_composition_builds_alerts_only_behind_their_own_flag() -> None:
    from sqlalchemy.orm import sessionmaker

    from app.telegram_trade_instructions.composition import build_trade_instruction_inbound
    from tests.test_telegram_trade_instructions_inbound import _settings

    def build(**flags: object) -> object:
        return build_trade_instruction_inbound(
            _settings(**flags),
            sessionmaker(),
            organization_id=uuid4(),
            user_id=uuid4(),
            bot_id="bot",
            chat_id="42",
        )

    alerts_only = build(
        telegram_trade_instructions_enabled=False, telegram_market_alerts_enabled=True
    )
    assert alerts_only is not None and alerts_only._alerts is not None  # type: ignore[attr-defined]
    assert alerts_only._executor is None  # type: ignore[attr-defined]
    trades_only = build()
    assert trades_only is not None and trades_only._alerts is None  # type: ignore[attr-defined]
    # TELEGRAM_ALERTS_ENABLED gates outbound delivery; it never turns market alerts on.
    assert build(telegram_trade_instructions_enabled=False, telegram_alerts_enabled=True) is None


def test_alert_modules_have_no_order_path() -> None:
    import ast
    from pathlib import Path

    package = Path(__file__).parents[1] / "src/app/telegram_trade_instructions"
    for name in ("alerts", "alert_eval", "alert_watch", "alert_hook", "alert_store"):
        tree = ast.parse((package / f"{name}.py").read_text())
        imported = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        for module in imported:
            assert "executor" not in module and "providers.exchange" not in module, (name, module)
            assert "owner_plan" not in module and "venue" not in module, (name, module)

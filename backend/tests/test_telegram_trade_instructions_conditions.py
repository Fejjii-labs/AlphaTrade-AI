"""Phase 2: candle conditions, the BloFin demo WebSocket feed and the condition monitor."""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from app.telegram_trade_instructions.conditions import (
    Candle,
    ConditionParameters,
    Decision,
    WatchedInstruction,
    average_true_range,
    evaluate,
    spike_blocks,
    volume_slows,
)
from app.telegram_trade_instructions.contracts import Conditions, Side
from app.telegram_trade_instructions.feed import (
    BloFinCandleFeed,
    CandleBook,
    channel_for,
    parse_candle_row,
    timeframe_for,
)
from app.telegram_trade_instructions.monitor import ConditionMonitor

D = Decimal
T0 = datetime(2026, 12, 6, 14, 0, tzinfo=UTC)
P = ConditionParameters()


def _candle(i: int, close: str, *, volume: str = "100", high: str | None = None,
            low: str | None = None) -> Candle:  # fmt: skip
    c = D(close)
    return Candle(
        open_time=T0 + timedelta(minutes=i),
        open=c,
        high=D(high) if high is not None else c + 1,
        low=D(low) if low is not None else c - 1,
        close=c,
        volume=D(volume),
    )


def _flat(n: int, close: str = "100", volume: str = "100", start: int = 0) -> list[Candle]:
    return [_candle(start + i, close, volume=volume) for i in range(n)]


# ---------------------------------------------------------------- conditions


def test_volume_slows_needs_history_and_uses_the_ratio() -> None:
    assert volume_slows(_flat(22), P) is None
    base = _flat(20, volume="100")
    assert volume_slows(base + _flat(3, volume="59", start=20), P) is True
    assert volume_slows(base + _flat(3, volume="60", start=20), P) is False
    assert volume_slows(_flat(23, volume="0"), P) is None


def test_spike_guard_blocks_a_short_into_a_pump_and_a_long_into_a_dump() -> None:
    calm = _flat(15)  # ATR 2
    pump = calm + [_candle(15 + i, str(100 + 2 * i)) for i in range(1, 6)]
    assert average_true_range(calm, 14) == D("2")
    assert spike_blocks(pump, Side.SHORT, P) is True  # close 110 vs low 101: 9 > 2.5 * ATR
    assert spike_blocks(pump, Side.LONG, P) is False
    dump = calm + [_candle(15 + i, str(100 - 2 * i)) for i in range(1, 6)]
    assert spike_blocks(dump, Side.LONG, P) is True
    assert spike_blocks(calm, Side.SHORT, P) is False
    assert spike_blocks(_flat(10), Side.SHORT, P) is None


def _watched(**conditions: object) -> WatchedInstruction:
    return WatchedInstruction(
        side=Side.SHORT,
        level=D("110"),
        stop=D("114"),
        trigger_direction="rises_to",
        conditions=Conditions(**conditions),  # type: ignore[arg-type]
        armed_at=T0,
    )


def test_level_must_be_reached_after_arming() -> None:
    below = _flat(25, close="105")
    assert evaluate(_watched(), candles=below, feed_fresh=True).reason == "level_not_reached"
    touched = [*below, _candle(25, "109", high="110.5")]
    assert evaluate(_watched(), candles=touched, feed_fresh=True) == Decision(
        True, "conditions_met"
    )
    late_arm = WatchedInstruction(
        side=Side.SHORT,
        level=D("110"),
        stop=D("114"),
        trigger_direction="rises_to",
        conditions=Conditions(),
        armed_at=T0 + timedelta(minutes=30),
    )
    assert evaluate(late_arm, candles=touched, feed_fresh=True).reason == "level_not_reached"


def test_stale_feed_never_triggers() -> None:
    touched = [*_flat(25, close="109"), _candle(25, "109", high="111")]
    assert evaluate(_watched(), candles=touched, feed_fresh=False).reason == "feed_stale"
    assert evaluate(_watched(), candles=(), feed_fresh=True).reason == "no_candles"


def test_no_chasing_and_no_entry_beyond_the_stop() -> None:
    reached = [*_flat(25, close="109"), _candle(25, "109", high="111")]
    dropped = [*reached, _candle(26, "107")]  # 3 below the level, limit 0.5R = 2
    assert evaluate(_watched(), candles=dropped, feed_fresh=True).reason == "moved_away"
    blown = [*reached, _candle(26, "115", high="116")]
    decision = evaluate(_watched(), candles=blown, feed_fresh=True)
    assert (decision.reason, decision.terminal) == ("stop_traded", True)


def test_a_wick_through_the_stop_then_recovery_still_invalidates() -> None:
    """Review D5: any candle since arming through the stop, not only the last close."""

    reached = [*_flat(25, close="109"), _candle(25, "109", high="114.5")]  # wick over 114
    recovered = [*reached, _candle(26, "109.5")]
    decision = evaluate(_watched(), candles=recovered, feed_fresh=True)
    assert (decision.met, decision.reason, decision.terminal) == (False, "stop_traded", True)


def test_slice_through_the_level_skips_a_counter_move_trade() -> None:
    calm = _flat(25, close="108")  # ATR 2
    guarded = _watched(volume_slows=True, no_spike=True)
    # Short at 110 as price rises into it; a candle closes 1 above (> 0.3 ATR): sliced.
    sliced = [*calm, _candle(25, "111", high="111.5", low="109")]
    decision = evaluate(guarded, candles=sliced, feed_fresh=True)
    assert (decision.reason, decision.terminal) == ("sliced_through", True)
    # A wide, heavy candle across the level that closes back below it also slices.
    heavy = [*calm, _candle(25, "109.5", high="111", low="107.5", volume="200")]
    assert evaluate(guarded, candles=heavy, feed_fresh=True).reason == "sliced_through"
    # A plain touch with ordinary volume does not slice (volume must still slow).
    touch = [*calm, _candle(25, "109.5", high="110.2", low="108.5")]
    assert evaluate(guarded, candles=touch, feed_fresh=True).reason == "volume_not_slowing"
    # 'instant' (no guards): no slice rule at all.
    assert evaluate(_watched(), candles=sliced, feed_fresh=True).met


def test_default_guards_only_for_counter_move_levels_and_never_for_instant() -> None:
    from app.telegram_trade_instructions.conditions import counter_move, watch_conditions

    plain = Conditions()
    assert counter_move(Side.SHORT, "rises_to") and counter_move(Side.LONG, "falls_to")
    assert not counter_move(Side.LONG, "rises_to")
    guarded = watch_conditions(plain, side=Side.SHORT, trigger_direction="rises_to")
    assert guarded is not None and guarded.volume_slows and guarded.no_spike
    assert watch_conditions(plain, side=Side.LONG, trigger_direction="rises_to") is None
    raw = Conditions(raw=True)
    assert watch_conditions(raw, side=Side.SHORT, trigger_direction="rises_to") is None
    stated = Conditions(volume_slows=True)
    assert watch_conditions(stated, side=Side.LONG, trigger_direction="rises_to") == stated


def test_instant_keyword_parses_to_a_raw_level_order() -> None:
    from app.telegram_trade_instructions.contracts import TradeInstruction
    from app.telegram_trade_instructions.parser import parse

    trade = parse("short BTC 98500 sl 99200 instant")
    assert isinstance(trade, TradeInstruction) and trade.conditions.raw
    limit = parse("long ETH @3100 sl 3050 limit")
    assert isinstance(limit, TradeInstruction) and limit.conditions.raw
    assert parse("short BTC 98500 sl 99200 instant if vol slows").missing == "conditions"  # type: ignore[union-attr]
    assert parse("long ETH now sl 3100 instant").missing == "entry"  # type: ignore[union-attr]


def test_volume_and_spike_conditions_gate_the_trigger() -> None:
    history = _flat(20, close="109", volume="100")
    slow = history + [_candle(20 + i, "109", volume="40") for i in range(2)]
    slow.append(_candle(22, "109", volume="40", high="110.2"))
    assert evaluate(_watched(volume_slows=True), candles=slow, feed_fresh=True).met
    busy = history + [_candle(20 + i, "109", volume="100", high="110.2") for i in range(3)]
    decision = evaluate(_watched(volume_slows=True), candles=busy, feed_fresh=True)
    assert decision.reason == "volume_not_slowing"
    short_history = [*_flat(5, close="109"), _candle(5, "109", high="110.2")]
    decision = evaluate(_watched(volume_slows=True), candles=short_history, feed_fresh=True)
    assert decision.reason == "volume_history_short"
    pump = _flat(15, close="100") + [_candle(15 + i, str(100 + 2 * i)) for i in range(1, 6)]
    pump.append(_candle(21, "110", high="111"))
    assert evaluate(_watched(no_spike=True), candles=pump, feed_fresh=True).reason == (
        "spike_in_progress"
    )


def test_candle_close_condition_waits_for_its_timeframe() -> None:
    reached = [*_flat(25, close="109"), _candle(25, "109", high="110.5")]
    watched = _watched(close_timeframe="5m", close_direction="below")
    assert evaluate(watched, candles=reached, feed_fresh=True).reason == "close_pending"
    above = [_candle(25, "111")]
    decision = evaluate(watched, candles=reached, close_candles=above, feed_fresh=True)
    assert decision.reason == "close_not_beyond"
    below = [_candle(25, "109")]
    assert evaluate(watched, candles=reached, close_candles=below, feed_fresh=True).met


# ---------------------------------------------------------------- feed


def test_channel_names_round_trip() -> None:
    assert channel_for("1m") == "candle1m"
    assert channel_for("4h") == "candle4H"
    assert timeframe_for("candle1H") == "1h"
    assert timeframe_for("candle7m") is None
    assert timeframe_for("trades") is None
    with pytest.raises(ValueError):
        channel_for("1d")


def _row(minute: int, close: str, *, confirm: str = "0", volume: str = "10") -> list[str]:
    ms = int((T0 + timedelta(minutes=minute)).timestamp() * 1000)
    c = D(close)
    return [str(ms), close, str(c + 1), str(c - 1), close, volume, "1", "1", confirm]


def test_parse_candle_row_rejects_malformed_rows() -> None:
    parsed = parse_candle_row(_row(0, "100", confirm="1"))
    assert parsed is not None and parsed[1] is True and parsed[0].open_time == T0
    assert parse_candle_row(["x"] * 9) is None
    assert parse_candle_row(_row(0, "100")[:5]) is None
    bad = _row(0, "100")
    bad[2] = "50"  # high below close
    assert parse_candle_row(bad) is None


def test_book_closes_on_confirm_or_on_the_next_candle_and_ignores_late_pushes() -> None:
    book = CandleBook()
    first, _ = parse_candle_row(_row(0, "100")) or (None, False)
    assert first is not None
    assert book.apply("ETH-USDT", "1m", first, False) == []
    second, _ = parse_candle_row(_row(1, "101")) or (None, False)
    assert second is not None
    assert book.apply("ETH-USDT", "1m", second, False) == [first]
    confirmed, _ = parse_candle_row(_row(1, "102", confirm="1")) or (None, False)
    assert confirmed is not None
    assert book.apply("ETH-USDT", "1m", confirmed, True) == [confirmed]
    assert book.apply("ETH-USDT", "1m", confirmed, True) == []  # repeated push
    assert [c.close for c in book.closed("ETH-USDT", "1m")] == [D("100"), D("102")]


class _Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class FakeConnection:
    def __init__(self, frames: Iterable[str | Exception]) -> None:
        self.frames = list(frames)
        self.sent: list[str] = []
        self.closed = False

    def send(self, message: str) -> None:
        self.sent.append(message)

    def recv(self, timeout: float | None = None) -> str:
        if not self.frames:
            raise ConnectionError("socket closed")
        frame = self.frames.pop(0)
        if isinstance(frame, Exception):
            raise frame
        return frame

    def close(self) -> None:
        self.closed = True


def _push(minute: int, close: str, *, confirm: str = "0", inst: str = "ETH-USDT") -> str:
    return json.dumps(
        {
            "arg": {"channel": "candle1m", "instId": inst},
            "data": [_row(minute, close, confirm=confirm)],
        }
    )


def test_feed_refuses_a_non_demo_host() -> None:
    with pytest.raises(ValueError):
        BloFinCandleFeed(url="wss://openapi.blofin.com/ws/public")
    with pytest.raises(ValueError):
        BloFinCandleFeed(url="wss://example.com/ws/public")


def test_session_subscribes_pings_and_applies_pushes() -> None:
    clock = _Clock(T0 + timedelta(minutes=2, seconds=1))
    closed: list[tuple[str, str, Candle]] = []
    connection = FakeConnection(
        [
            json.dumps({"event": "subscribe", "arg": {"channel": "candle1m"}}),
            "pong",
            TimeoutError(),
            _push(0, "100"),
            _push(1, "101", confirm="1"),
            "not json",
        ]
    )
    feed = BloFinCandleFeed(
        backfill=lambda instrument, timeframe: [],
        connect=lambda url: connection,
        on_close=lambda *item: closed.append(item),
        clock=clock,
        ping_seconds=0.0,
    )
    feed.subscribe("ETH-USDT")
    with pytest.raises(ConnectionError):
        feed.run_session()
    assert json.loads(connection.sent[0]) == {
        "op": "subscribe",
        "args": [{"channel": "candle1m", "instId": "ETH-USDT"}],
    }
    assert "ping" in connection.sent
    assert [(i, tf, c.close) for i, tf, c in closed] == [
        ("ETH-USDT", "1m", D("100")),
        ("ETH-USDT", "1m", D("101")),
    ]
    # Connected (the session is still marked open by the caller in run()).
    assert feed.is_fresh("ETH-USDT")
    reference = feed.reference("ETH-USDT")
    assert reference.price == D("101") and reference.source == "blofin_demo_ws"
    assert reference.is_live


def test_freshness_goes_stale_without_messages_or_on_disconnect() -> None:
    clock = _Clock(T0 + timedelta(minutes=2, seconds=1))
    feed = BloFinCandleFeed(
        connect=lambda url: FakeConnection([]), clock=clock, backfill=lambda i, t: []
    )
    feed._set_connection(FakeConnection([]))
    feed.handle_message(_push(1, "101", confirm="1"))
    assert feed.is_fresh("ETH-USDT")
    clock.now += timedelta(seconds=11)
    assert not feed.is_fresh("ETH-USDT")  # no message for 11 s
    assert not feed.reference("ETH-USDT").is_live
    clock.now -= timedelta(seconds=11)
    feed._set_connection(None)
    assert not feed.is_fresh("ETH-USDT")
    assert not feed.is_fresh("BTC-USDT")
    with pytest.raises(LookupError):
        feed.reference("BTC-USDT")


def test_last_closed_candle_too_old_is_stale() -> None:
    clock = _Clock(T0 + timedelta(minutes=4))
    feed = BloFinCandleFeed(
        connect=lambda url: FakeConnection([]), clock=clock, backfill=lambda i, t: []
    )
    feed._set_connection(FakeConnection([]))
    feed.handle_message(_push(1, "101", confirm="1"))  # closed at T0+2m, now T0+4m
    assert not feed.is_fresh("ETH-USDT")


def test_run_reconnects_with_backoff_and_resubscribes() -> None:
    connections = [FakeConnection([]), FakeConnection([])]
    waits: list[float] = []
    feed: BloFinCandleFeed

    def connect(url: str) -> FakeConnection:
        if not connections:
            feed.stop()
            raise ConnectionError("down")
        return connections.pop(0)

    feed = BloFinCandleFeed(connect=connect, sleeper=waits.append, backfill=lambda i, t: [])
    feed.subscribe("BTC-USDT", "5m")
    first, second = connections
    feed.run()
    assert feed.reconnects == 2
    assert waits == [1.0, 2.0]
    for connection in (first, second):
        assert json.loads(connection.sent[0])["args"] == [
            {"channel": "candle5m", "instId": "BTC-USDT"}
        ]
    assert not feed.connected
    # Review D6: every dead connection is closed before the next connect.
    assert first.closed and second.closed


def test_reconnect_drops_the_stale_forming_candle_and_backfills() -> None:
    clock = _Clock(T0 + timedelta(minutes=3, seconds=1))
    backfills: list[tuple[str, str]] = []
    rows = [_row(1, "101", confirm="1"), _row(0, "100", confirm="1"), _row(2, "102")]

    def backfill(instrument: str, timeframe: str) -> list[object]:
        backfills.append((instrument, timeframe))
        return list(rows)

    pushes = [_push(1, "100.5")]  # minute 1 still forming when the socket dies
    feed = BloFinCandleFeed(
        connect=lambda url: FakeConnection(list(pushes)), clock=clock, backfill=backfill
    )
    feed.subscribe("ETH-USDT")
    assert [c.close for c in feed.closed_candles("ETH-USDT")] == [D("100"), D("101")]
    with pytest.raises(ConnectionError):
        feed.run_session()
    # Reconnect: the forming minute-1 push is dropped; a newer push must not close it.
    pushes[:] = [_push(2, "102.5")]
    with pytest.raises(ConnectionError):
        feed.run_session()
    assert [c.close for c in feed.closed_candles("ETH-USDT")] == [D("100"), D("101")]
    assert backfills == [("ETH-USDT", "1m")] * 3


def test_dead_socket_is_detected() -> None:
    feed = BloFinCandleFeed(
        connect=lambda url: FakeConnection([TimeoutError()] * 5),
        dead_after_seconds=0.0,
        backfill=lambda i, t: [],
    )
    with pytest.raises(ConnectionError, match="dead-socket"):
        feed.run_session()


# ---------------------------------------------------------------- monitor


def test_monitor_reports_a_terminal_skip_once() -> None:
    clock = _Clock(T0 + timedelta(minutes=27, seconds=1))
    feed = BloFinCandleFeed(
        connect=lambda url: FakeConnection([]), clock=clock, backfill=lambda i, t: []
    )
    feed._set_connection(FakeConnection([]))
    met: list[object] = []
    skipped: list[tuple[object, Decision]] = []
    monitor = ConditionMonitor(
        feed, on_met=lambda i, d: met.append(i), on_skip=lambda i, d: skipped.append((i, d))
    )
    feed._on_close = monitor.on_candle_close
    identity = uuid4()
    monitor.watch(identity, "ETH-USDT", _watched())
    through = _push(26, "113", confirm="1").replace('"114"', '"114.5"')
    feed.handle_message(through)
    feed.handle_message(_push(27, "109", confirm="1"))
    assert met == [] and [(i, d.reason) for i, d in skipped] == [(identity, "stop_traded")]


def test_monitor_fires_once_and_only_on_a_fresh_feed() -> None:
    clock = _Clock(T0 + timedelta(minutes=27, seconds=1))
    feed = BloFinCandleFeed(
        connect=lambda url: FakeConnection([]), clock=clock, backfill=lambda i, t: []
    )
    met: list[tuple[object, Decision]] = []
    monitor = ConditionMonitor(feed, on_met=lambda identity, d: met.append((identity, d)))
    feed._on_close = monitor.on_candle_close
    identity = uuid4()
    monitor.watch(identity, "ETH-USDT", _watched())
    assert ("ETH-USDT", "1m") in feed._subscriptions
    # Stale (not connected): nothing fires.
    feed.handle_message(_push(24, "105", confirm="1"))
    assert met == [] and monitor.last_reason(identity) == "feed_stale"
    feed._set_connection(FakeConnection([]))
    feed.handle_message(_push(25, "107", confirm="1"))  # high 108: level not reached
    assert met == [] and monitor.last_reason(identity) == "level_not_reached"
    feed.handle_message(_push(26, "109", confirm="1"))  # high 110: the level
    assert [m[0] for m in met] == [identity]
    feed.handle_message(_push(27, "109", confirm="1"))
    assert len(met) == 1
    other = uuid4()
    monitor.watch(other, "ETH-USDT", _watched())
    monitor.forget(other)
    feed.handle_message(_push(28, "109", confirm="1"))
    assert len(met) == 1


def test_plain_level_triggers_inside_the_forming_candle() -> None:
    clock = _Clock(T0 + timedelta(minutes=26, seconds=20))
    feed = BloFinCandleFeed(
        connect=lambda url: FakeConnection([]), clock=clock, backfill=lambda i, t: []
    )
    feed._set_connection(FakeConnection([]))
    met: list[object] = []
    monitor = ConditionMonitor(feed, on_met=lambda i, d: met.append(i))
    feed._on_close = monitor.on_candle_close
    feed._on_update = monitor.on_candle_update
    breakout = WatchedInstruction(
        side=Side.LONG,
        level=D("110"),
        stop=D("105"),
        trigger_direction="rises_to",
        conditions=Conditions(),
        armed_at=T0,
    )
    identity = uuid4()
    monitor.watch(identity, "ETH-USDT", breakout)
    feed.handle_message(_push(25, "107", confirm="1"))  # high 108: not yet
    assert met == []
    feed.handle_message(_push(26, "109.5"))  # forming, high 110.5: touched mid-candle
    assert met == [identity]


def test_a_stop_traded_later_in_the_arming_minute_is_seen() -> None:
    """Second review: the minute forming at arming was ignored; new extremes count."""

    clock = _Clock(T0 + timedelta(minutes=25, seconds=40))
    feed = BloFinCandleFeed(
        connect=lambda url: FakeConnection([]), clock=clock, backfill=lambda i, t: []
    )
    feed._set_connection(FakeConnection([]))
    skipped: list[str] = []
    monitor = ConditionMonitor(
        feed, on_met=lambda i, d: None, on_skip=lambda i, d: skipped.append(d.reason)
    )
    feed._on_close = monitor.on_candle_close
    feed._on_update = monitor.on_candle_update
    feed.handle_message(_push(25, "109"))  # forming at arming: high 110, low 108
    armed = WatchedInstruction(
        side=Side.SHORT,
        level=D("111"),
        stop=D("112"),
        trigger_direction="rises_to",
        conditions=Conditions(),
        armed_at=T0 + timedelta(minutes=25, seconds=30),
    )
    monitor.watch(uuid4(), "ETH-USDT", armed)
    # Later in that same minute price spikes through the stop (high 112.5).
    feed.handle_message(_push(25, "111.5"))
    assert skipped == ["stop_traded"]


def test_restart_churn_never_leaves_two_live_feed_threads() -> None:
    """Final re-review M2: a new generation never reuses or clears the old stop event,
    start() does not block, and an old session cannot adopt or close the new socket."""

    import threading
    import time as _time

    release = threading.Event()

    class Blocking(FakeConnection):
        def recv(self, timeout: float | None = None) -> str:
            release.wait(5)
            raise TimeoutError

    sockets: list[Blocking] = []

    def connect(url: str) -> Blocking:
        sockets.append(Blocking([]))
        return sockets[-1]

    feed = BloFinCandleFeed(connect=connect, backfill=lambda i, t: [], sleeper=lambda _: None)
    feed.start()
    deadline = _time.monotonic() + 3
    while not sockets and _time.monotonic() < deadline:
        _time.sleep(0.01)
    first = feed._thread
    feed.stop()
    began = _time.monotonic()
    feed.start()  # the old session is still blocked in recv
    assert _time.monotonic() - began < 0.5
    second = feed._thread
    assert first is not second and first is not None and second is not None
    release.set()
    first.join(timeout=5)
    assert not first.is_alive()  # it exited on its own (set) event
    assert second.is_alive()
    deadline = _time.monotonic() + 3
    while len(sockets) < 2 and _time.monotonic() < deadline:
        _time.sleep(0.01)
    assert feed.connected and not sockets[-1].closed  # the old thread closed only its own
    feed.stop()
    second.join(timeout=5)
    assert not second.is_alive()
    assert all(socket.closed for socket in sockets)

"""Watch armed Telegram alerts on the BloFin demo public candle feed. Never trades.

Price and level alerts are checked on every push of the forming 1m candle (about
once a second), volume alerts and volume conditions on each candle close. A stale
feed never alerts. ``notify`` is called once per event, outside the lock; a
one-shot alert is removed from the watch list before it is called, so it cannot
fire twice, and a repeating alert waits out its cooldown and a fresh cross.

Public market data only (no key, no account, no order), from the allowlisted demo
host (``core/exchange_safety.assert_demo_host``).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Protocol
from uuid import UUID

import structlog

from app.core.exchange_safety import assert_demo_host
from app.telegram_trade_instructions.alert_eval import (
    LEVEL_SOURCE_TIMEFRAME,
    AlertParameters,
    LevelSet,
    NearestLevel,
    TickRange,
    VolumeReading,
    back_across,
    cooled,
    in_zone,
    nearest_level,
    reached,
    structure_levels,
    tick_range,
    volume_dry,
    volume_reading,
    volume_spike,
)
from app.telegram_trade_instructions.alerts import AlertArgs, AlertKind
from app.telegram_trade_instructions.conditions import (
    Candle,
    ConditionParameters,
    volume_slows,
)
from app.telegram_trade_instructions.feed import (
    DEMO_PUBLIC_REST_URL,
    parse_candle_row,
    public_candles,
)

logger = structlog.get_logger(__name__)

LEVEL_CANDLES = 200
PHASE_WAITING = "waiting"  # the next touch alerts
PHASE_REARM = "rearm"  # the price must first go back across (or leave the zone)
# A latched price condition (waiting for volume) clears once the price retreats this
# far beyond the level, so a later volume event cannot fire with a stale price.
LATCH_HYSTERESIS = Decimal("0.001")


class NotifyRetryError(Exception):
    """Raised by ``notify`` when the message could not be sent: the alert stays armed
    and is evaluated again on the next event."""


@dataclass(slots=True)
class ArmedAlert:
    """An armed alert as watched. ``args.direction`` is resolved (above/below) for price."""

    alert_id: UUID
    args: AlertArgs
    armed_at: datetime
    expires_at: datetime
    phase: str = PHASE_WAITING
    last_sent_at: datetime | None = None
    sent: int = 0
    latched: NearestLevel | Decimal | None = None  # primary met, waiting for volume
    previous: Candle | None = field(default=None, repr=False)
    send_failures: int = 0


@dataclass(frozen=True, slots=True)
class AlertEvent:
    price: Decimal
    at: datetime
    level: NearestLevel | None = None
    volume: VolumeReading | None = None


Notify = Callable[[ArmedAlert, AlertEvent], bool]


class AlertFeed(Protocol):
    def subscribe(self, instrument: str, timeframe: str = "1m") -> None: ...

    def unsubscribe(self, instrument: str, timeframe: str = "1m") -> None: ...

    def closed_candles(self, instrument: str, timeframe: str = "1m") -> tuple[Candle, ...]: ...

    def is_fresh(self, instrument: str, timeframe: str = "1m") -> bool: ...

    def reference(self, instrument: str) -> object: ...

    def start(self) -> None: ...

    def stop(self) -> None: ...


FetchCandles = Callable[[str, str, int], list[object]]


class LevelBook:
    """Swing levels per (coin, chart), refreshed off the feed thread (arming, sweep)."""

    def __init__(
        self,
        *,
        fetch: FetchCandles = public_candles,
        ttl_seconds: float = 300.0,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetch = fetch
        self._ttl = ttl_seconds
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._cache: dict[tuple[str, str], tuple[float, LevelSet]] = {}

    def cached(self, instrument: str, timeframe: str) -> LevelSet | None:
        with self._lock:
            entry = self._cache.get((instrument, timeframe))
        return None if entry is None else entry[1]

    def refresh(self, instrument: str, timeframe: str) -> LevelSet | None:
        now = self._monotonic()
        with self._lock:
            entry = self._cache.get((instrument, timeframe))
        if entry is not None and now - entry[0] < self._ttl:
            return entry[1]
        try:
            rows = self._fetch(instrument, LEVEL_SOURCE_TIMEFRAME[timeframe], LEVEL_CANDLES)
        except Exception as exc:
            logger.warning("telegram_alert_levels_unavailable", error_class=type(exc).__name__)
            return None if entry is None else entry[1]
        parsed = [item for item in (parse_candle_row(row) for row in rows) if item is not None]
        closed = sorted((c for c, done in parsed if done), key=lambda c: c.open_time)
        levels = structure_levels(closed)
        with self._lock:
            self._cache[(instrument, timeframe)] = (now, levels)
        return levels


def _retreated(direction: str, level: Decimal, last: Decimal) -> bool:
    margin = level * LATCH_HYSTERESIS
    return last < level - margin if direction == "above" else last > level + margin


class PublicMarket(Protocol):
    def instrument_listed(self, instrument: str) -> bool | None: ...

    def last_price(self, instrument: str) -> Decimal | None: ...


class BloFinDemoPublicMarket:
    """Public demo reads (no key): is the USDT perpetual listed, and its last price."""

    def __init__(self) -> None:
        assert_demo_host(DEMO_PUBLIC_REST_URL)
        self._listed: set[str] = set()

    def _get(self, path: str, instrument: str) -> list[object] | None:
        import httpx

        try:
            response = httpx.get(
                f"{DEMO_PUBLIC_REST_URL}{path}", params={"instId": instrument}, timeout=5.0
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            logger.warning("telegram_alert_market_read_failed", error_class=type(exc).__name__)
            return None
        data = payload.get("data") if isinstance(payload, dict) else None
        return list(data) if isinstance(data, list) else []

    def instrument_listed(self, instrument: str) -> bool | None:
        if instrument in self._listed:
            return True
        rows = self._get("/api/v1/market/instruments", instrument)
        if rows is None:
            return None
        listed = any(isinstance(r, dict) and r.get("instId") == instrument for r in rows)
        if listed:
            self._listed.add(instrument)
        return listed

    def last_price(self, instrument: str) -> Decimal | None:
        rows = self._get("/api/v1/market/tickers", instrument)
        row = rows[0] if rows else None
        try:
            value = Decimal(str(row.get("last"))) if isinstance(row, dict) else None
        except InvalidOperation:
            return None
        return value if value is not None and value.is_finite() and value > 0 else None


class AlertWatcher:
    def __init__(
        self,
        feed: AlertFeed,
        *,
        notify: Notify,
        levels: LevelBook,
        params: AlertParameters,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        channel_in_use: Callable[[str, str], bool] | None = None,
    ) -> None:
        # ``channel_in_use(instrument, timeframe)``: another watcher on a shared feed
        # (the trade-instruction watcher) still needs the channel; never unsubscribe it.
        self._channel_in_use = channel_in_use
        self._feed = feed
        self._notify = notify
        self._levels = levels
        self._params = params
        self._clock = clock
        self._lock = threading.Lock()
        self._alerts: dict[UUID, ArmedAlert] = {}
        self._subscribed: set[tuple[str, str]] = set()

    @property
    def feed(self) -> AlertFeed:
        return self._feed

    @property
    def levels(self) -> LevelBook:
        return self._levels

    def watch(self, alert: ArmedAlert) -> None:
        channels = self._channels(alert.args)
        with self._lock:
            self._alerts[alert.alert_id] = alert
            self._subscribed |= channels
        for instrument, timeframe in sorted(channels):
            self._feed.subscribe(instrument, timeframe)

    def _channels(self, args: AlertArgs) -> set[tuple[str, str]]:
        channels = {(args.instrument, "1m")}
        volume_tf = self.volume_timeframe(args)
        if volume_tf is not None:
            channels.add((args.instrument, volume_tf))
        return channels

    def _release(self, channels: set[tuple[str, str]]) -> None:
        """Unsubscribe the channels no armed alert (and no other watcher) still needs."""

        with self._lock:
            needed = {c for a in self._alerts.values() for c in self._channels(a.args)}
            gone = (channels & self._subscribed) - needed
            self._subscribed -= gone
        for instrument, timeframe in sorted(gone):
            if self._channel_in_use is not None and self._channel_in_use(instrument, timeframe):
                continue
            try:
                self._feed.unsubscribe(instrument, timeframe)
            except Exception:
                logger.warning("telegram_alert_unsubscribe_failed", exc_info=True)

    def volume_timeframe(self, args: AlertArgs) -> str | None:
        if args.kind in {AlertKind.VOLUME_SPIKE, AlertKind.VOLUME_DRY}:
            return args.timeframe or self._params.volume_timeframe
        if args.volume_condition == "spikes":
            return self._params.volume_timeframe
        if args.volume_condition == "slows":
            return "1m"
        return None

    def level_timeframe(self, args: AlertArgs) -> str:
        return args.timeframe or self._params.level_timeframe

    def watching(self, alert_id: UUID) -> bool:
        with self._lock:
            return alert_id in self._alerts

    def watched(self) -> list[ArmedAlert]:
        with self._lock:
            return list(self._alerts.values())

    def forget(self, alert_id: UUID) -> None:
        with self._lock:
            alert = self._alerts.pop(alert_id, None)
        if alert is not None:
            self._release(self._channels(alert.args))

    def forget_all(self) -> None:
        with self._lock:
            self._alerts.clear()
            channels = set(self._subscribed)
        self._release(channels)

    # ------------------------------------------------------------ feed callbacks

    def on_update(self, instrument: str, timeframe: str, candle: Candle) -> None:
        """Every push of the forming 1m candle: price and level alerts."""

        if timeframe != "1m":
            return
        due = self._due(instrument, {AlertKind.PRICE_CROSS, AlertKind.LEVEL_TOUCH})
        if not due:
            return
        try:
            live = bool(getattr(self._feed.reference(instrument), "is_live", False))
        except LookupError:
            live = False
        for alert in due:
            with self._lock:
                previous, alert.previous = alert.previous, candle
            if not live:
                continue
            if previous is None and candle.open_time < alert.armed_at:
                # The forming candle began before arming: its high/low predate the alert.
                tick = TickRange(candle.close, candle.close, candle.close)
            else:
                tick = tick_range(previous, candle)
            if alert.args.kind is AlertKind.PRICE_CROSS:
                self._price_step(alert, tick.high, tick.low, tick.last)
            else:
                self._level_step(alert, tick.last)

    def on_close(self, instrument: str, timeframe: str, candle: Candle) -> None:
        """Each candle close: volume alerts and the volume half of combined alerts."""

        due = [a for a in self._due(instrument, None) if self.volume_timeframe(a.args) == timeframe]
        if not due or not self._feed.is_fresh(instrument, timeframe):
            return
        closed = self._feed.closed_candles(instrument, timeframe)
        reading = volume_reading(closed, self._params.volume_lookback)
        for alert in due:
            if candle.close_time(timeframe) <= alert.armed_at:
                continue
            args = alert.args
            if args.kind in {AlertKind.VOLUME_SPIKE, AlertKind.VOLUME_DRY}:
                if reading is None or reading.candle.open_time != candle.open_time:
                    continue
                hit = (volume_spike if args.kind is AlertKind.VOLUME_SPIKE else volume_dry)(
                    reading, self._params
                )
                if hit:
                    self._fire(alert, AlertEvent(candle.close, self._clock(), volume=reading))
                continue
            latched = alert.latched
            if latched is None:
                continue
            if args.volume_condition == "slows":
                met = volume_slows(closed, ConditionParameters()) is True
            else:
                met = reading is not None and volume_spike(reading, self._params)
            if met:
                level = latched if isinstance(latched, NearestLevel) else None
                self._fire(alert, AlertEvent(candle.close, self._clock(), level=level))

    # ------------------------------------------------------------ steps

    def _due(self, instrument: str, kinds: set[AlertKind] | None) -> list[ArmedAlert]:
        now = self._clock()
        with self._lock:
            return [
                a
                for a in self._alerts.values()
                if a.args.instrument == instrument
                and a.expires_at > now
                and (kinds is None or a.args.kind in kinds)
            ]

    def _price_step(self, alert: ArmedAlert, high: Decimal, low: Decimal, last: Decimal) -> None:
        args = alert.args
        assert args.price is not None and args.direction in {"above", "below"}
        if alert.phase == PHASE_REARM:
            if back_across(args.direction, args.price, last):
                alert.phase = PHASE_WAITING
                alert.latched = None
            return
        if alert.latched is not None and _retreated(args.direction, args.price, last):
            alert.latched = None  # the price left the level: the touch is stale
        if not reached(args.direction, args.price, high=high, low=low):
            return
        if args.volume_condition is not None:
            alert.latched = last
            return
        self._fire(alert, AlertEvent(last, self._clock()))

    def _level_step(self, alert: ArmedAlert, last: Decimal) -> None:
        args = alert.args
        levels = self._levels.cached(args.instrument, self.level_timeframe(args))
        if levels is None:
            return
        nearest = nearest_level(levels, last, args.direction or "either")
        proximity = args.proximity_percent or self._params.proximity_percent
        inside = in_zone(nearest, proximity)
        if alert.phase == PHASE_REARM:
            if not inside:
                alert.phase = PHASE_WAITING
                alert.latched = None
            return
        if not inside or nearest is None:
            return
        if args.volume_condition is not None:
            alert.latched = nearest
            return
        self._fire(alert, AlertEvent(last, self._clock(), level=nearest))

    def _fire(self, alert: ArmedAlert, event: AlertEvent) -> None:
        cooldown = (
            self._params.cooldown
            if alert.args.cooldown_minutes is None
            else timedelta(minutes=alert.args.cooldown_minutes)
        )
        with self._lock:
            if self._alerts.get(alert.alert_id) is not alert:
                return  # cancelled, expired or already sent meanwhile
            before = (alert.phase, alert.latched, alert.last_sent_at, alert.sent)
            alert.latched = None
            if alert.args.kind in {AlertKind.PRICE_CROSS, AlertKind.LEVEL_TOUCH}:
                alert.phase = PHASE_REARM
            if not cooled(alert.last_sent_at, event.at, cooldown):
                return  # inside the cooldown: this cross is used up, no message
            alert.last_sent_at = event.at
            alert.sent += 1
            if not alert.args.repeat:
                del self._alerts[alert.alert_id]
        try:
            kept = self._notify(alert, event)
        except NotifyRetryError:
            # Not sent: back to the state before this event, still armed, evaluated again
            # on the next push or close.
            with self._lock:
                alert.phase, alert.latched, alert.last_sent_at, alert.sent = before
                self._alerts.setdefault(alert.alert_id, alert)
            return
        except Exception:
            logger.error("telegram_alert_notify_failed", exc_info=True)
            self._release(self._channels(alert.args))
            return
        if not kept:
            self.forget(alert.alert_id)
            self._release(self._channels(alert.args))  # a one-shot left the list before

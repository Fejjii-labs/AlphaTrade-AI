"""BloFin DEMO public WebSocket candle feed for standing Telegram instructions.

Public market data only (no key, no account, no order). The URL must be the
allowlisted BloFin demo host (``core/exchange_safety.assert_demo_host``), so the
prices watched are the prices the demo venue fills at. Binance REST evidence
for the strategies is not touched.

One thread per feed: connect, subscribe, read with a 1 s timeout, send
``ping`` every 20 s, reconnect with capped backoff. Freshness is tracked per
coin and timeframe (AT market-data rules: source + freshness): a coin is fresh
only while the socket is connected, a message for it arrived within
``stale_after_seconds`` and its last closed candle is no older than one interval
plus a grace. A stale coin never triggers.

Candle rows (docs.blofin.com, WS Candlesticks Channel): ``[ts, open, high, low,
close, vol, volCurrency, volCurrencyQuote, confirm]``; ``ts`` is the opening
time in ms and ``confirm`` is ``1`` once the candle is complete. A candle also
counts as closed when a newer one starts, except a candle left forming when the
socket dropped: its last push may be missing, so it is discarded on reconnect
and the REST backfill supplies the closed candle instead.

On subscribe and after every (re)connect the last ``BACKFILL_CANDLES`` closed
candles are read once from the demo public REST endpoint
(``GET /api/v1/market/candles``), so volume and ATR conditions work at once.

Order books (fast path for "now" trades): ``subscribe_book`` adds the ``books5``
channel (docs.blofin.com, WS Order Book Channel: 5 levels, a full snapshot on
every push, ``data`` with ``asks``, ``bids`` as ``[price, size]`` and ``ts`` in
ms). ``order_book`` returns the last push in the REST ``/market/books`` shape
with its receive time while the socket is connected; the caller bounds its age.
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Protocol

import structlog

from app.core.exchange_safety import assert_demo_host
from app.telegram_trade_instructions.conditions import TIMEFRAME_SECONDS, Candle
from app.telegram_trade_instructions.validation import MarketReference

logger = structlog.get_logger(__name__)

DEMO_PUBLIC_WS_URL = "wss://demo-trading-openapi.blofin.com/ws/public"
DEMO_PUBLIC_REST_URL = "https://demo-trading-openapi.blofin.com"
BACKFILL_CANDLES = 30
SOURCE = "blofin_demo_ws"
BOOK_CHANNEL = "books5"
_BACKOFF_SECONDS = (1.0, 2.0, 5.0, 10.0, 30.0)
_MAX_CANDLES = 200


class FeedConnection(Protocol):
    def send(self, message: str) -> None: ...

    def recv(self, timeout: float | None = None) -> str | bytes: ...

    def close(self) -> None: ...


Connect = Callable[[str], FeedConnection]
Backfill = Callable[[str, str], list[object]]
OnClose = Callable[[str, str, Candle], None]


def channel_for(timeframe: str) -> str:
    """``1m`` -> ``candle1m``; ``1h`` -> ``candle1H`` (BloFin channel names)."""

    if timeframe not in TIMEFRAME_SECONDS:
        raise ValueError(f"unsupported timeframe {timeframe!r}")
    return "candle" + (timeframe[:-1] + "H" if timeframe.endswith("h") else timeframe)


def timeframe_for(channel: str) -> str | None:
    if not channel.startswith("candle"):
        return None
    raw = channel[len("candle") :]
    timeframe = raw[:-1] + "h" if raw.endswith("H") else raw
    return timeframe if timeframe in TIMEFRAME_SECONDS else None


def parse_candle_row(row: object) -> tuple[Candle, bool] | None:
    """(candle, confirmed) from one push row, or None when the row is malformed."""

    if not isinstance(row, list) or len(row) < 9:
        return None
    try:
        open_ms = int(str(row[0]))
        values = [Decimal(str(value)) for value in row[1:6]]
    except (ValueError, InvalidOperation):
        return None
    if any(not value.is_finite() or value < 0 for value in values) or open_ms <= 0:
        return None
    open_, high, low, close, volume = values
    if low > high or not low <= close <= high or not low <= open_ <= high:
        return None
    candle = Candle(
        open_time=datetime.fromtimestamp(open_ms / 1000, tz=UTC),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=volume,
    )
    return candle, str(row[8]) == "1"


class CandleBook:
    """Closed candles per (instrument, timeframe), plus the one still forming."""

    def __init__(self, *, max_candles: int = _MAX_CANDLES) -> None:
        self._closed: dict[tuple[str, str], deque[Candle]] = {}
        self._forming: dict[tuple[str, str], Candle] = {}
        self._max = max_candles

    def apply(
        self, instrument: str, timeframe: str, candle: Candle, confirmed: bool
    ) -> list[Candle]:
        """Record one push; return the candles it closed (oldest first)."""

        key = (instrument, timeframe)
        closed = self._closed.setdefault(key, deque(maxlen=self._max))
        last_closed = closed[-1].open_time if closed else None
        if last_closed is not None and candle.open_time <= last_closed:
            return []  # a late or repeated push for a candle already closed
        newly: list[Candle] = []
        forming = self._forming.get(key)
        if forming is not None and forming.open_time < candle.open_time:
            closed.append(forming)
            newly.append(forming)
            del self._forming[key]
        if confirmed:
            closed.append(candle)
            newly.append(candle)
            self._forming.pop(key, None)
        else:
            self._forming[key] = candle
        return newly

    def drop_forming(self) -> None:
        """Forget candles left forming when the socket dropped (last push unknown)."""

        self._forming.clear()

    def closed(self, instrument: str, timeframe: str) -> tuple[Candle, ...]:
        return tuple(self._closed.get((instrument, timeframe), ()))

    def latest(self, instrument: str, timeframe: str) -> Candle | None:
        forming = self._forming.get((instrument, timeframe))
        if forming is not None:
            return forming
        closed = self._closed.get((instrument, timeframe))
        return closed[-1] if closed else None


class BloFinCandleFeed:
    def __init__(
        self,
        *,
        url: str = DEMO_PUBLIC_WS_URL,
        connect: Connect | None = None,
        on_close: OnClose | None = None,
        on_update: OnClose | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        ping_seconds: float = 20.0,
        stale_after_seconds: float = 10.0,
        dead_after_seconds: float = 35.0,
        close_grace_seconds: float = 5.0,
        sleeper: Callable[[float], None] | None = None,
        backfill: Backfill | None = None,
    ) -> None:
        assert_demo_host(url)  # public data still comes from the demo venue only
        self._url = url
        self._connect = connect or _websockets_connect
        self._on_close = on_close
        # Every push with the newest candle (forming or closed): plain levels
        # trigger within a push (~1 s) of the touch, not at the candle close.
        self._on_update = on_update
        self._clock = clock
        self._ping = ping_seconds
        self._stale_after = stale_after_seconds
        self._dead_after = dead_after_seconds
        self._grace = close_grace_seconds
        # The current generation's stop event. Each start() makes a new one; an old
        # thread keeps (and exits on) its own, already set, event.
        self._stop = threading.Event()
        self._sleeper = sleeper
        self._backfill = backfill if backfill is not None else _rest_backfill
        self._lock = threading.Lock()
        self._subscriptions: set[tuple[str, str]] = set()
        self._book_subscriptions: set[str] = set()
        self._order_books: dict[str, tuple[dict[str, object], datetime]] = {}
        self._book = CandleBook()
        self._last_seen: dict[tuple[str, str], datetime] = {}
        self._connection: FeedConnection | None = None
        self._connection_owner: threading.Event | None = None
        self._connected = False
        self.reconnects = 0
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------ public API

    def subscribe(self, instrument: str, timeframe: str = "1m") -> None:
        channel = channel_for(timeframe)
        with self._lock:
            if (instrument, timeframe) in self._subscriptions:
                return
            self._subscriptions.add((instrument, timeframe))
            connection = self._connection
        self.backfill(instrument, timeframe)
        if connection is not None:
            self._send(connection, _subscribe_message([(instrument, channel)]))

    def subscribe_book(self, instrument: str) -> None:
        """Keep the top 5 levels of this coin's demo order book (fast path)."""

        with self._lock:
            if instrument in self._book_subscriptions:
                return
            self._book_subscriptions.add(instrument)
            connection = self._connection
        if connection is not None:
            self._send(connection, _subscribe_message([(instrument, BOOK_CHANNEL)]))

    def order_book(self, instrument: str) -> tuple[list[dict[str, object]], datetime] | None:
        """The last ``books5`` push as REST ``/market/books`` rows, with its receive time."""

        with self._lock:
            if not self._connected:
                return None
            stored = self._order_books.get(instrument)
        if stored is None:
            return None
        row, received_at = stored
        return [dict(row)], received_at

    def book_reference(self, instrument: str) -> MarketReference:
        """Mid price of the last ``books5`` push, live while under ``stale_after``."""

        stored = self.order_book(instrument)
        if stored is None:
            raise LookupError(f"no {instrument} order book on the demo feed")
        rows, received_at = stored
        try:
            asks, bids = rows[0]["asks"], rows[0]["bids"]
            ask = Decimal(str(asks[0][0]))  # type: ignore[index]
            bid = Decimal(str(bids[0][0]))  # type: ignore[index]
        except (KeyError, IndexError, TypeError, InvalidOperation) as exc:
            raise LookupError(f"unreadable {instrument} order book") from exc
        live = (self._clock() - received_at).total_seconds() <= self._stale_after
        return MarketReference(
            price=(ask + bid) / 2, observed_at=received_at, source=SOURCE, is_live=live
        )

    def backfill(self, instrument: str, timeframe: str) -> int:
        """Read recent closed candles once over REST; returns how many were added."""

        try:
            rows = self._backfill(instrument, timeframe)
        except Exception as exc:
            logger.warning("blofin_feed_backfill_failed", error_class=type(exc).__name__)
            return 0
        parsed = [item for item in (parse_candle_row(row) for row in rows) if item is not None]
        added = 0
        with self._lock:
            for candle, confirmed in sorted(parsed, key=lambda item: item[0].open_time):
                if confirmed:
                    added += len(self._book.apply(instrument, timeframe, candle, True))
        return added

    def unsubscribe(self, instrument: str, timeframe: str = "1m") -> None:
        with self._lock:
            self._subscriptions.discard((instrument, timeframe))
            connection = self._connection
        if connection is not None:
            message = {"op": "unsubscribe", "args": [_arg(instrument, channel_for(timeframe))]}
            self._send(connection, json.dumps(message))

    def closed_candles(self, instrument: str, timeframe: str = "1m") -> tuple[Candle, ...]:
        with self._lock:
            return self._book.closed(instrument, timeframe)

    def latest_candle(self, instrument: str, timeframe: str = "1m") -> Candle | None:
        """The candle forming now (or the last closed one), as last pushed."""

        with self._lock:
            return self._book.latest(instrument, timeframe)

    def is_fresh(self, instrument: str, timeframe: str = "1m") -> bool:
        now = self._clock()
        with self._lock:
            if not self._connected:
                return False
            seen = self._last_seen.get((instrument, timeframe))
            closed = self._book.closed(instrument, timeframe)
        if seen is None or (now - seen).total_seconds() > self._stale_after:
            return False
        if not closed:
            return False
        interval = TIMEFRAME_SECONDS[timeframe]
        age = (now - closed[-1].close_time(timeframe)).total_seconds()
        return age <= interval + self._grace

    def reference(self, instrument: str) -> MarketReference:
        """Last 1m price with its source and freshness, for validation."""

        with self._lock:
            latest = self._book.latest(instrument, "1m")
            seen = self._last_seen.get((instrument, "1m"))
            connected = self._connected
        if latest is None or seen is None:
            raise LookupError(f"no {instrument} price on the demo feed yet")
        live = connected and (self._clock() - seen).total_seconds() <= self._stale_after
        return MarketReference(price=latest.close, observed_at=seen, source=SOURCE, is_live=live)

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._connected

    def start(self) -> None:
        """Start a new generation (non-blocking). A previous thread still finishing
        exits on its own stop event and cannot adopt or close this one's socket."""

        with self._lock:
            alive = self._thread is not None and self._thread.is_alive()
            if alive and not self._stop.is_set():
                return
            stop = threading.Event()
            self._stop = stop
            thread = threading.Thread(
                target=self.run, args=(stop,), name="blofin-candle-feed", daemon=True
            )
            self._thread = thread
        thread.start()

    def stop(self) -> None:
        with self._lock:
            self._stop.set()
            connection = self._connection
        if connection is not None:
            with contextlib.suppress(Exception):
                connection.close()

    # ------------------------------------------------------------ loop

    def run(self, stop: threading.Event | None = None) -> None:
        stop = self._stop if stop is None else stop
        sleep = self._sleeper if self._sleeper is not None else stop.wait
        attempt = 0
        while not stop.is_set():
            started = time.monotonic()
            try:
                self.run_session(stop)
            except Exception as exc:
                logger.warning("blofin_feed_disconnected", error_class=type(exc).__name__)
            self._close_connection(stop)
            if stop.is_set():
                break
            self.reconnects += 1
            if time.monotonic() - started > 60:
                attempt = 0  # a long healthy session resets the backoff
            sleep(_BACKOFF_SECONDS[min(attempt, len(_BACKOFF_SECONDS) - 1)])
            attempt += 1

    def run_session(self, stop: threading.Event | None = None) -> None:
        """One connection: subscribe, read until it dies or the feed stops."""

        stop = self._stop if stop is None else stop
        connection = self._connect(self._url)
        if not self._adopt(connection, stop):
            with contextlib.suppress(Exception):
                connection.close()  # this generation was stopped or replaced meanwhile
            return
        with self._lock:
            self._book.drop_forming()
            self._order_books.clear()  # a book from the dropped socket is not current
            subscriptions = sorted(self._subscriptions)
            books = sorted(self._book_subscriptions)
        for instrument, timeframe in subscriptions:
            self.backfill(instrument, timeframe)
        pairs = [(instrument, channel_for(tf)) for instrument, tf in subscriptions]
        pairs += [(instrument, BOOK_CHANNEL) for instrument in books]
        if pairs:
            self._send(connection, _subscribe_message(pairs))
        last_ping = time.monotonic()
        last_message = time.monotonic()
        while not stop.is_set():
            try:
                raw = connection.recv(timeout=1.0)
            except TimeoutError:
                raw = None
            now = time.monotonic()
            if raw is not None:
                last_message = now
                self.handle_message(raw)
            if now - last_ping >= self._ping:
                self._send(connection, "ping")
                last_ping = now
            if now - last_message > self._dead_after:
                raise ConnectionError("no message or pong within the dead-socket window")

    def handle_message(self, raw: str | bytes) -> list[tuple[str, str, Candle]]:
        """Apply one frame; return and announce the candles it closed."""

        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        if text == "pong":
            return []
        try:
            message = json.loads(text)
        except json.JSONDecodeError:
            return []
        if not isinstance(message, dict):
            return []
        if "event" in message:
            if message.get("event") == "error":
                logger.warning("blofin_feed_event_error", code=str(message.get("code", ""))[:16])
            return []
        arg = message.get("arg")
        rows = message.get("data")
        if isinstance(arg, dict) and arg.get("channel") == BOOK_CHANNEL:
            self._apply_book(str(arg.get("instId", "")), rows)
            return []
        if not isinstance(arg, dict) or not isinstance(rows, list):
            return []
        instrument = str(arg.get("instId", ""))
        timeframe = timeframe_for(str(arg.get("channel", "")))
        if not instrument or timeframe is None:
            return []
        now = self._clock()
        closed: list[tuple[str, str, Candle]] = []
        newest: Candle | None = None
        with self._lock:
            self._last_seen[(instrument, timeframe)] = now
            for row in rows:
                parsed = parse_candle_row(row)
                if parsed is None:
                    continue
                candle, confirmed = parsed
                newest = candle
                for done in self._book.apply(instrument, timeframe, candle, confirmed):
                    closed.append((instrument, timeframe, done))
        if self._on_close is not None:
            for item in closed:
                try:
                    self._on_close(*item)
                except Exception:
                    logger.warning("blofin_feed_on_close_failed", exc_info=True)
        if self._on_update is not None and newest is not None:
            try:
                self._on_update(instrument, timeframe, newest)
            except Exception:
                logger.warning("blofin_feed_on_update_failed", exc_info=True)
        return closed

    def _apply_book(self, instrument: str, data: object) -> None:
        row = data[0] if isinstance(data, list) and len(data) == 1 else data
        if not instrument or not isinstance(row, dict):
            return
        asks, bids = row.get("asks"), row.get("bids")
        if not isinstance(asks, list) or not isinstance(bids, list):
            return
        book: dict[str, object] = {
            "instId": instrument,
            # [price, size] like the REST book; extra fields, if any, are dropped.
            "asks": [list(level[:2]) for level in asks if isinstance(level, list)],
            "bids": [list(level[:2]) for level in bids if isinstance(level, list)],
            "ts": row.get("ts"),
        }
        with self._lock:
            self._order_books[instrument] = (book, self._clock())

    def _adopt(self, connection: FeedConnection, stop: threading.Event) -> bool:
        """Make this generation's socket the feed's, unless it was stopped or replaced."""

        with self._lock:
            if stop is not self._stop or stop.is_set():
                return False
            self._connection = connection
            self._connection_owner = stop
            self._connected = True
            return True

    def _close_connection(self, stop: threading.Event | None = None) -> None:
        """Close the dead socket before reconnecting, so no socket or thread leaks.
        With ``stop``, only that generation's own socket."""

        with self._lock:
            if stop is not None and self._connection_owner is not stop:
                return
            connection = self._connection
            self._connection = None
            self._connection_owner = None
            self._connected = False
        if connection is not None:
            with contextlib.suppress(Exception):
                connection.close()

    def _set_connection(self, connection: FeedConnection | None) -> None:
        with self._lock:
            self._connection = connection
            self._connection_owner = None if connection is None else self._stop
            self._connected = connection is not None

    def _send(self, connection: FeedConnection, message: str) -> None:
        try:
            connection.send(message)
        except Exception as exc:
            logger.warning("blofin_feed_send_failed", error_class=type(exc).__name__)


def _arg(instrument: str, channel: str) -> dict[str, str]:
    return {"channel": channel, "instId": instrument}


def _subscribe_message(pairs: list[tuple[str, str]]) -> str:
    return json.dumps({"op": "subscribe", "args": [_arg(i, c) for i, c in pairs]})


def _rest_backfill(instrument: str, timeframe: str) -> list[object]:
    """Public candles from the demo host (no key). One GET per subscription."""

    return public_candles(instrument, timeframe, BACKFILL_CANDLES)


def public_candles(instrument: str, timeframe: str, limit: int) -> list[object]:
    """``GET /api/v1/market/candles`` on the demo host; rows newest first."""

    import httpx

    assert_demo_host(DEMO_PUBLIC_REST_URL)
    bar = channel_for(timeframe)[len("candle") :]
    response = httpx.get(
        f"{DEMO_PUBLIC_REST_URL}/api/v1/market/candles",
        params={"instId": instrument, "bar": bar, "limit": str(limit)},
        timeout=5.0,
    )
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") if isinstance(payload, dict) else None
    return list(data) if isinstance(data, list) else []


def _websockets_connect(url: str) -> FeedConnection:
    from websockets.sync.client import connect

    assert_demo_host(url)
    return connect(url, open_timeout=10, close_timeout=2, ping_interval=None)

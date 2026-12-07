"""Watch armed conditional instructions on the demo candle feed.

On each closed 1m candle (and each close of an instruction's own close
timeframe) the instruction is evaluated (``conditions.evaluate``) on the feed's
thread, within a second or two of the close. ``on_met`` is called once per
instruction, after it is removed from the watch list, so a met condition can
never fire twice. Entering the trade is the executor's job (phase 1b); this
module never places an order.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

import structlog

from app.telegram_trade_instructions.conditions import (
    ArmingExtremes,
    Candle,
    ConditionParameters,
    Decision,
    WatchedInstruction,
    evaluate,
)
from app.telegram_trade_instructions.feed import BloFinCandleFeed

logger = structlog.get_logger(__name__)

OnMet = Callable[[UUID, Decision], None]
OnSkip = Callable[[UUID, Decision], None]


@dataclass(frozen=True, slots=True)
class _Watch:
    instrument: str
    watched: WatchedInstruction


class ConditionMonitor:
    def __init__(
        self,
        feed: BloFinCandleFeed,
        *,
        on_met: OnMet,
        on_skip: OnSkip | None = None,
        params: ConditionParameters | None = None,
    ) -> None:
        self._feed = feed
        self._on_met = on_met
        self._on_skip = on_skip
        self._params = params or ConditionParameters()
        self._lock = threading.Lock()
        self._watches: dict[UUID, _Watch] = {}
        self._last: dict[UUID, str] = {}
        # The candle forming at arming (its high/low then) and any new extreme made
        # after arming inside it: that minute's own high/low mix pre-arm prices.
        self._arming: dict[UUID, tuple[Candle, ArmingExtremes]] = {}

    @property
    def feed(self) -> BloFinCandleFeed:
        return self._feed

    def watch(self, instruction_id: UUID, instrument: str, watched: WatchedInstruction) -> None:
        forming = self._feed.latest_candle(instrument, "1m")
        with self._lock:
            self._watches[instruction_id] = _Watch(instrument, watched)
            if forming is not None and forming.open_time < watched.armed_at:
                self._arming[instruction_id] = (forming, ArmingExtremes())
        self._feed.subscribe(instrument, "1m")
        close_tf = watched.conditions.close_timeframe
        if close_tf is not None and close_tf != "1m":
            self._feed.subscribe(instrument, close_tf)

    def forget(self, instruction_id: UUID) -> None:
        with self._lock:
            self._watches.pop(instruction_id, None)
            self._last.pop(instruction_id, None)
            self._arming.pop(instruction_id, None)

    def forget_all(self) -> None:
        """Stop watching everything (lease lost, kill switch, shutdown)."""

        with self._lock:
            self._watches.clear()
            self._last.clear()
            self._arming.clear()

    def last_reason(self, instruction_id: UUID) -> str | None:
        with self._lock:
            return self._last.get(instruction_id)

    def on_candle_close(self, instrument: str, timeframe: str, candle: Candle) -> None:
        """Feed callback (``BloFinCandleFeed(on_close=...)``)."""

        if timeframe == "1m":
            self.note_arming_minute(instrument, candle)
        with self._lock:
            due = [
                (identity, watch)
                for identity, watch in self._watches.items()
                if watch.instrument == instrument
                and timeframe in {"1m", watch.watched.conditions.close_timeframe}
            ]
        self._settle(instrument, due, forming=None)

    def on_candle_update(self, instrument: str, timeframe: str, candle: Candle) -> None:
        """Feed callback on every push (``on_update``): plain levels only.

        A level with no condition triggers on the touch itself, inside the
        forming candle, within about one push (~1 s). Conditional levels wait
        for the candle close (``on_candle_close``).
        """

        if timeframe != "1m":
            return
        self.note_arming_minute(instrument, candle)
        with self._lock:
            due = [
                (identity, watch)
                for identity, watch in self._watches.items()
                if watch.instrument == instrument and not watch.watched.conditions.any
            ]
        if due:
            self._settle(instrument, due, forming=candle)

    def _settle(
        self, instrument: str, due: list[tuple[UUID, _Watch]], *, forming: Candle | None
    ) -> None:
        for identity, watch in due:
            decision = self._decide(identity, watch, forming=forming)
            with self._lock:
                if identity not in self._watches:
                    continue  # cancelled or met on another close meanwhile
                self._last[identity] = decision.reason
                if not decision.met and not decision.terminal:
                    continue
                del self._watches[identity]
            callback = self._on_met if decision.met else self._on_skip
            logger.info(
                "telegram_instruction_condition_decided",
                instrument=instrument,
                reason=decision.reason,
            )
            if callback is None:
                continue
            try:
                callback(identity, decision)
            except Exception:
                logger.error("telegram_instruction_condition_callback_failed", exc_info=True)

    def note_arming_minute(self, instrument: str, candle: Candle) -> None:
        """Record highs/lows beyond what the arming-minute candle had when armed."""

        with self._lock:
            for identity, (base, seen) in list(self._arming.items()):
                watch = self._watches.get(identity)
                if watch is None or watch.instrument != instrument:
                    continue
                if candle.open_time != base.open_time:
                    continue
                high, low = seen.high, seen.low
                if candle.high > base.high:
                    high = candle.high if high is None else max(high, candle.high)
                if candle.low < base.low:
                    low = candle.low if low is None else min(low, candle.low)
                self._arming[identity] = (base, ArmingExtremes(high=high, low=low))

    def _decide(self, identity: UUID, watch: _Watch, *, forming: Candle | None = None) -> Decision:
        close_tf = watch.watched.conditions.close_timeframe
        closed = self._feed.closed_candles(watch.instrument, "1m")
        if forming is not None:
            try:
                fresh = self._feed.reference(watch.instrument).is_live
            except LookupError:
                fresh = False
            candles = (*closed, forming)
        else:
            fresh = self._feed.is_fresh(watch.instrument, "1m") and (
                close_tf is None or self._feed.is_fresh(watch.instrument, close_tf)
            )
            candles = closed
        with self._lock:
            arming = self._arming.get(identity)
        return evaluate(
            watch.watched,
            arming=None if arming is None else arming[1],
            candles=candles,
            close_candles=()
            if close_tf is None
            else self._feed.closed_candles(watch.instrument, close_tf),
            feed_fresh=fresh,
            params=self._params,
        )

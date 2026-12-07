"""Sliding request-weight budget for public Binance USD-M reads.

Weights follow the USD-M REQUEST_WEIGHT schedule used by the allowlisted
paths. The budget fails closed when a wait would exceed the configured bound.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from app.market_contracts.errors import RateLimitedError
from app.market_contracts.request_progress import notify_market_request_progress

AGGTRADE_REQUEST_WEIGHT = 20
# Audit M-5: trade-tape (aggTrades) reads are bulk and poll every coin every few
# seconds. They may fill only this share of the window, so candle reads (what the
# scans need) always find room instead of waiting up to a minute behind them.
BULK_SHARE_OF_BUDGET = 0.8
BULK_PATHS = frozenset({"/fapi/v1/aggTrades"})
_PROGRESS_CHUNK_SECONDS = 5.0


def request_weight(path: str, params: Mapping[str, str | int] | None) -> int:
    """Return the USD-M request weight for one allowlisted GET."""

    if path == "/fapi/v1/aggTrades":
        return AGGTRADE_REQUEST_WEIGHT
    if path == "/fapi/v1/depth":
        limit = int((params or {}).get("limit", 500))
        if limit not in {5, 10, 20, 50, 100, 500, 1000}:
            raise ValueError("Uncontracted Binance depth limit.")
        return 2 if limit <= 50 else 5 if limit == 100 else 10 if limit == 500 else 20
    if path == "/fapi/v1/klines":
        raw_limit = (params or {}).get("limit", 500)
        limit = int(raw_limit)
        if limit < 100:
            return 1
        if limit < 500:
            return 2
        if limit <= 1000:
            return 5
        return 10
    return 1


@dataclass
class RequestMetrics:
    """Process-local counters. They do not include URLs or secrets."""

    requests: int = 0
    weight_used: int = 0
    retries: int = 0
    rate_limited: int = 0
    cache_hits: int = 0


@dataclass
class MarketRequestSnapshot:
    """Copy of the counters safe to publish on a status row."""

    requests: int
    weight_used: int
    retries: int
    rate_limited: int
    cache_hits: int


_METRICS = RequestMetrics()
_METRICS_LOCK = threading.Lock()

# Audit M-5: when the budget keeps refusing reads, scans fail closed (no trading on
# stale candles) but nobody was told. Track how long refusals have run without a
# successful reservation in between; the market-gate publisher pages on it.
_STARVED_SINCE: float | None = None


def note_budget_exhausted(now: float | None = None) -> None:
    global _STARVED_SINCE
    with _METRICS_LOCK:
        if _STARVED_SINCE is None:
            _STARVED_SINCE = time.time() if now is None else now


def note_budget_ok() -> None:
    global _STARVED_SINCE
    if _STARVED_SINCE is None:
        return
    with _METRICS_LOCK:
        _STARVED_SINCE = None


def budget_starved_since() -> float | None:
    """Epoch seconds since reads have only been refused by the budget, else None."""

    with _METRICS_LOCK:
        return _STARVED_SINCE


def market_request_metrics() -> MarketRequestSnapshot:
    with _METRICS_LOCK:
        return MarketRequestSnapshot(
            requests=_METRICS.requests,
            weight_used=_METRICS.weight_used,
            retries=_METRICS.retries,
            rate_limited=_METRICS.rate_limited,
            cache_hits=_METRICS.cache_hits,
        )


def record_cache_hit() -> None:
    with _METRICS_LOCK:
        _METRICS.cache_hits += 1


# Weight this process sent in the last minute, by endpoint class. Logged next to
# Binance's per-IP ``X-MBX-USED-WEIGHT-1M`` so traffic that is not ours shows up.
_RECENT_WINDOW_SECONDS = 60.0
_RECENT: deque[tuple[float, int, str]] = deque()


def _path_class(path: str | None) -> str:
    if path == "/fapi/v1/aggTrades":
        return "agg_trades"
    return "klines" if path == "/fapi/v1/klines" else "other"


def _evict_recent(now: float) -> None:
    while _RECENT and _RECENT[0][0] <= now - _RECENT_WINDOW_SECONDS:
        _RECENT.popleft()


def own_weight_last_minute(now: float | None = None) -> dict[str, int]:
    """``{"total", "agg_trades", "klines", "other"}`` sent by this process in 60 s."""

    current = time.monotonic() if now is None else now
    totals = {"total": 0, "agg_trades": 0, "klines": 0, "other": 0}
    with _METRICS_LOCK:
        _evict_recent(current)
        for _stamp, weight, kind in _RECENT:
            totals[kind] += weight
            totals["total"] += weight
    return totals


def record_request(
    *,
    weight: int,
    rate_limited: bool = False,
    retry: bool = False,
    path: str | None = None,
    binance: bool = True,
) -> None:
    with _METRICS_LOCK:
        if binance:
            stamp = time.monotonic()
            _evict_recent(stamp)
            _RECENT.append((stamp, weight, _path_class(path)))
        _METRICS.requests += 1
        _METRICS.weight_used += weight
        if rate_limited:
            _METRICS.rate_limited += 1
        if retry:
            _METRICS.retries += 1


@dataclass
class SlidingWeightBudget:
    """At most ``limit`` weight inside ``window_seconds``. Clock is monotonic."""

    limit: int
    window_seconds: float = 60.0
    max_wait_seconds: float = 60.0
    # Smoothing: at most ``burst_share`` of the minute budget inside any
    # ``burst_seconds``. 0 turns it off. A bar close (15m, 30m and 1h together at
    # the top of the hour) or a restart catch-up then spreads over the minute
    # instead of landing in its first seconds.
    burst_share: float = 0.0
    burst_seconds: float = 10.0
    _events: deque[tuple[float, int]] = field(default_factory=deque)
    _clock: Callable[[], float] = time.monotonic
    _lock: threading.Lock = field(default_factory=threading.Lock)
    # Startup ramp: only ``_ramp_share`` of the minute and burst caps until
    # ``_ramp_until``. The IP's minute window still holds what the previous
    # instance sent; a fresh budget does not know that (7 Dec 2026 redeploy).
    _ramp_until: float | None = None
    _ramp_share: float = 1.0

    def start_ramp(self, seconds: float, share: float) -> None:
        """Cap the budget at ``share`` of its limits for the next ``seconds``."""

        with self._lock:
            self._ramp_until = self._clock() + max(seconds, 0.0)
            self._ramp_share = min(max(share, 0.05), 1.0)

    def _scale(self, now: float) -> float:
        if self._ramp_until is None or now >= self._ramp_until:
            return 1.0
        return self._ramp_share

    def used(self, now: float | None = None) -> int:
        with self._lock:
            return self._used_unlocked(now)

    def acquire(
        self,
        weight: int,
        *,
        sleeper: Callable[[float], None],
        bulk: bool = False,
    ) -> None:
        """Reserve ``weight`` or raise once the bounded wait is exhausted.

        ``bulk`` reads may only fill ``BULK_SHARE_OF_BUDGET`` of the window, leaving
        the rest for priority reads (candles).
        """

        if weight < 1:
            raise ValueError("request weight must be >= 1")
        if weight > self.limit:
            raise RateLimitedError(
                "A single read exceeds the Binance request-weight budget.",
                retry_after_seconds=self.window_seconds,
            )
        waited = 0.0
        while True:
            with self._lock:
                now = self._clock()
                self._evict(now)
                limit = self.limit * self._scale(now)
                ceiling = max(weight, int(limit * BULK_SHARE_OF_BUDGET) if bulk else int(limit))
                burst_wait = self._burst_wait(now, weight, bulk=bulk)
                if self._used_unlocked(now) + weight <= ceiling and burst_wait is None:
                    self._events.append((now, weight))
                    note_budget_ok()
                    return
                delay = self._wait_step(now) if burst_wait is None else burst_wait
            if waited + delay > self.max_wait_seconds:
                note_budget_exhausted()
                raise RateLimitedError(
                    "Binance request-weight budget is exhausted.",
                    retry_after_seconds=max(delay, 0.0),
                )
            sleep_with_progress(delay, sleeper=sleeper)
            waited += delay

    def _used_unlocked(self, now: float | None = None) -> int:
        current = self._clock() if now is None else now
        self._evict(current)
        return sum(weight for _stamp, weight in self._events)

    def _burst_wait(self, now: float, weight: int, *, bulk: bool = False) -> float | None:
        """Seconds until ``weight`` fits the short window, or None when it fits now.

        Bulk reads (aggTrades) may fill only ``BULK_SHARE_OF_BUDGET`` of the short
        window too, so candle reads for exits and trade management never queue
        behind the trade tape.
        """

        if self.burst_share <= 0 or self.burst_seconds <= 0:
            return None
        cap = int(self.limit * self.burst_share * self._scale(now))
        cap = max(weight, int(cap * BULK_SHARE_OF_BUDGET) if bulk else cap)
        recent = [(stamp, used) for stamp, used in self._events if stamp > now - self.burst_seconds]
        if sum(used for _stamp, used in recent) + weight <= cap:
            return None
        wait = self.burst_seconds - (now - recent[0][0])
        return min(max(wait, 0.05), _PROGRESS_CHUNK_SECONDS)

    def _wait_step(self, now: float) -> float:
        if not self._events:
            return _PROGRESS_CHUNK_SECONDS
        oldest = self._events[0][0]
        remaining = self.window_seconds - (now - oldest)
        if remaining <= 0:
            return 0.05
        return min(max(remaining, 0.05), _PROGRESS_CHUNK_SECONDS)

    def _evict(self, now: float) -> None:
        cutoff = now - self.window_seconds
        while self._events and self._events[0][0] <= cutoff:
            self._events.popleft()


def bounded_backoff_seconds(
    *,
    attempt: int,
    retry_after_seconds: float | None,
    max_backoff_seconds: float,
) -> float:
    """Honor Retry-After when present, otherwise a short exponential delay."""

    cap = max(max_backoff_seconds, 0.0)
    if retry_after_seconds is not None and retry_after_seconds >= 0:
        return min(retry_after_seconds, cap)
    growth = min(2**attempt, 8)
    return min(float(growth), cap)


def sleep_with_progress(seconds: float, *, sleeper: Callable[[float], None]) -> None:
    """Sleep in short slices so a lease heartbeat can run during backoff."""

    remaining = max(seconds, 0.0)
    if remaining == 0:
        notify_market_request_progress()
        return
    while remaining > 0:
        step = min(_PROGRESS_CHUNK_SECONDS, remaining)
        notify_market_request_progress()
        sleeper(step)
        remaining -= step

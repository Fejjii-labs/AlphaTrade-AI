"""One Binance evidence budget and aggTrade cache per process configuration.

Canonical API reads must not construct a new budget or cache on each HTTP
request. The pool is in-memory: a process restart starts empty.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass

from app.core.config import Settings
from app.market_contracts.adapters.aggtrade_cache import ClosedAggTradeCache, TtlValueCache
from app.market_contracts.adapters.closed_kline_cache import ClosedKlineCache
from app.market_contracts.adapters.http import UpstreamPause
from app.market_contracts.adapters.observation_cache import CausalObservationCache
from app.market_contracts.adapters.public_read_cache import (
    PUBLIC_READ_TTL_SECONDS,
    ShortTtlSingleflight,
)
from app.market_contracts.adapters.request_budget import SlidingWeightBudget

AGGTRADES_REQUEST_TTL_SECONDS = 15.0


@dataclass(frozen=True, slots=True)
class _PoolKey:
    base_url: str
    weight_per_minute: int
    burst_share: float
    max_backoff_seconds: float
    cache_entries: int
    cache_ttl_seconds: float
    cache_max_rows: int


class BinanceEvidencePool:
    """Shared request-weight budget and closed-window cache."""

    def __init__(self, key: _PoolKey) -> None:
        self.observations = CausalObservationCache()
        self.budget = SlidingWeightBudget(
            limit=key.weight_per_minute,
            max_wait_seconds=max(key.max_backoff_seconds, 60.0),
            burst_share=key.burst_share,
        )
        self.cache = ClosedAggTradeCache(
            max_entries=key.cache_entries,
            ttl_seconds=key.cache_ttl_seconds,
            max_rows=key.cache_max_rows,
        )
        self.reduced = TtlValueCache(
            max_entries=key.cache_entries,
            ttl_seconds=key.cache_ttl_seconds,
        )
        self.ban_gate = UpstreamPause()
        self.kline_cache = ShortTtlSingleflight(
            ttl_seconds=PUBLIC_READ_TTL_SECONDS,
            max_entries=64,
        )
        self.closed_klines = ClosedKlineCache(max_entries=64)
        # Identical closed-window aggTrades GETs inside one scan cycle share
        # one request. Open windows (live quotes, paper fills) never match.
        self.aggtrades_requests = ShortTtlSingleflight(
            ttl_seconds=AGGTRADES_REQUEST_TTL_SECONDS,
            max_entries=128,
        )
        self.quote_cache = ShortTtlSingleflight(
            ttl_seconds=PUBLIC_READ_TTL_SECONDS,
            max_entries=32,
        )


_POOLS: dict[_PoolKey, BinanceEvidencePool] = {}
_POOLS_GUARD = threading.Lock()


def shared_binance_evidence_pool(settings: Settings) -> BinanceEvidencePool:
    """Return the process pool for this Binance evidence configuration."""

    key = _PoolKey(
        base_url=settings.market_data_futures_base_url.rstrip("/"),
        weight_per_minute=settings.binance_request_weight_per_minute,
        burst_share=float(getattr(settings, "binance_request_weight_burst_share", 0.0)),
        max_backoff_seconds=settings.binance_request_max_backoff_seconds,
        cache_entries=settings.binance_evidence_cache_entries,
        cache_ttl_seconds=settings.binance_evidence_cache_ttl_seconds,
        cache_max_rows=settings.binance_evidence_cache_max_rows,
    )
    with _POOLS_GUARD:
        pool = _POOLS.get(key)
        if pool is None:
            pool = BinanceEvidencePool(key)
            _POOLS[key] = pool
        return pool


def scope_shared_budget(settings: Settings, limit: int) -> Callable[[], None]:
    """Lower this process's shared Binance budget to ``limit``. Returns the undo.

    The API serves a few chat, status and chart reads; the paper worker owns the
    sustained polling. Both leave through the same outbound IPs, so the API takes
    a small budget and the two together stay well under the exchange cap.
    """

    budget = shared_binance_evidence_pool(settings).budget
    previous = budget.limit
    budget.limit = max(20, min(previous, int(limit)))

    def undo() -> None:
        budget.limit = previous

    return undo


def reset_shared_binance_evidence_pools() -> None:
    """Drop process pools. Tests use this to simulate a restart."""

    with _POOLS_GUARD:
        _POOLS.clear()

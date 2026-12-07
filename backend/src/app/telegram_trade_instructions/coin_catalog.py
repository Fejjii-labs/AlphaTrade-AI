"""Every coin a Telegram instruction may name: BloFin's live USDT perpetuals (A1).

Plan: docs/plans/2026-12-07-telegram-control-gate.md, A1. Behind
``TELEGRAM_TRADE_ANY_COIN_ENABLED`` (off: the fixed ``TELEGRAM_TRADE_COINS`` only).

One public read, ``GET /api/v1/market/instruments`` on the allowlisted BloFin **demo**
host (no key, no account), cached for ``ttl_seconds``. A coin is listed only when its
row is a live linear USDT swap (``instType`` SWAP, ``contractType`` linear, quote USDT,
``state`` live, instId ``<BASE>-USDT``). A failed refresh keeps the last good list; a
catalog never read successfully adds nothing, so the bot falls back to its own list.
The governed send reads the instrument again (contract terms, tiers), so a coin
delisted since the last read is still refused there.

A lower-case word counts as a coin only when it is one of the everyday coin names the
owner lists (``TELEGRAM_TRADE_LOWERCASE_COINS``: btc, eth, link ...) or carries a pair
suffix (``linkusdt``, ``not-perp``); every other ticker needs capitals (``NOT``, ``ONE``),
or a digit in it (``1000pepe``), so "not now" never becomes an order on NOT.

The update loop never waits on BloFin: an expired list is served as it was while one
background thread refreshes it (a never-read list is warmed when the runtime activates).
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable, Iterable

import structlog

from app.core.exchange_safety import assert_demo_host
from app.telegram_trade_instructions.feed import DEMO_PUBLIC_REST_URL

logger = structlog.get_logger(__name__)

FetchInstruments = Callable[[], list[object]]
Spawn = Callable[[Callable[[], None]], None]


def _thread_spawn(job: Callable[[], None]) -> None:
    threading.Thread(target=job, name="telegram-coin-catalog", daemon=True).start()


_SUFFIXED = re.compile(
    r"^(?P<base>[a-z0-9]{1,12})(?:usdt-perp|usdtperp|-usdt|/usdt|usdt|-perp|perp|\.p)$"
)
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9./-]*")


def public_instruments() -> list[object]:
    """``GET /api/v1/market/instruments`` on the demo host (public, no key)."""

    import httpx

    assert_demo_host(DEMO_PUBLIC_REST_URL)
    response = httpx.get(f"{DEMO_PUBLIC_REST_URL}/api/v1/market/instruments", timeout=5.0)
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") if isinstance(payload, dict) else None
    return list(data) if isinstance(data, list) else []


def live_usdt_perpetual_coins(rows: Iterable[object]) -> frozenset[str]:
    """Base coins of live linear USDT swaps, from instrument rows."""

    coins: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        inst_id = str(row.get("instId") or "")
        base = str(row.get("baseCurrency") or "").upper()
        if (
            not base
            or not base.isalnum()
            or len(base) > 12
            or inst_id.upper() != f"{base}-USDT"
            or str(row.get("quoteCurrency") or "").upper() != "USDT"
            or str(row.get("instType") or "").upper() != "SWAP"
            or str(row.get("contractType") or "").lower() != "linear"
            or str(row.get("state") or "").lower() != "live"
        ):
            continue
        coins.add(base)
    return frozenset(coins)


class BloFinCoinCatalog:
    """BloFin's live USDT perpetual coins, cached; thread-safe."""

    def __init__(
        self,
        *,
        fetch: FetchInstruments = public_instruments,
        ttl_seconds: float = 600.0,
        retry_seconds: float = 30.0,
        monotonic: Callable[[], float] = time.monotonic,
        spawn: Spawn = _thread_spawn,
    ) -> None:
        self._spawn = spawn
        self._fetch = fetch
        self._ttl = ttl_seconds
        self._retry = retry_seconds
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._coins: frozenset[str] = frozenset()
        self._read_at: float | None = None
        self._next_try: float | None = None

    @property
    def loaded(self) -> bool:
        return self._read_at is not None

    def coins(self) -> frozenset[str]:
        """The cached coins; never waits on BloFin. Older than the TTL (or never read), one
        background refresh starts (a failure waits ``retry_seconds``) and this call still
        returns the last good list (empty if never read)."""

        now = self._monotonic()
        with self._lock:
            fresh = self._read_at is not None and now - self._read_at < self._ttl
            waiting = self._next_try is not None and now < self._next_try
            if fresh or waiting:
                return self._coins
            self._next_try = now + self._retry
        try:
            self._spawn(self._refresh_job)
        except Exception:
            logger.warning("telegram_coin_catalog_spawn_failed", exc_info=True)
        with self._lock:
            return self._coins  # the refresh may already be done (an inline spawn)

    def _refresh_job(self) -> None:
        self.refresh()

    def refresh(self) -> bool:
        """Read the instruments now. False (last good list kept) when the read fails."""

        try:
            coins = live_usdt_perpetual_coins(self._fetch())
        except Exception as exc:
            logger.warning("telegram_coin_catalog_unreadable", error_class=type(exc).__name__)
            return False
        if not coins:
            logger.warning("telegram_coin_catalog_empty")
            return False
        with self._lock:
            self._coins = coins
            self._read_at = self._monotonic()
            self._next_try = None
        logger.info("telegram_coin_catalog_loaded", coins=len(coins))
        return True

    def tradable(self, coin: str) -> bool:
        return coin.upper() in self.coins()

    def coins_for(
        self, text: str, configured: frozenset[str], lowercase_ok: frozenset[str] = frozenset()
    ) -> frozenset[str]:
        """The coins one message may name: the bot's own list, plus every catalog coin the
        message writes as a coin: in capitals, with a pair suffix, with a digit in it, or
        (lower case) when it is in ``lowercase_ok``. A word like ``not`` is never one."""

        catalog = self.coins()
        if not catalog:
            return configured
        allowed = set(configured)
        for word in _WORD.findall(text):
            upper = word.upper()
            suffixed = _SUFFIXED.match(word.lower())
            base = suffixed.group("base").upper() if suffixed else upper
            if base not in catalog or base in allowed:
                continue
            if (
                suffixed
                or word == upper
                or any(ch.isdigit() for ch in word)
                or word.lower() in lowercase_ok
            ):
                allowed.add(base)
        return frozenset(allowed)

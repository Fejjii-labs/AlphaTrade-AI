"""Watchlist changes from the owner's Telegram chat, applied at once (no confirmation).

The change goes through the same store and validation as Settings > Watchlist
(``WatcherWatchlistRepository.replace``: canonical USDT perpetual symbols, no
duplicates, at most five slots, optimistic revision). Each new coin must first be
a trading USDT perpetual on Binance USD-M and on Bybit (market data and its
failover) and on BloFin (instrument read with the demo client; reads only).

Every change writes an audit row with the slots before and after. The reply
carries an Undo button whose callback names that row and is signed (HMAC, key
derived from the app signing secret); Undo restores the earlier slots only while
the watchlist is still at the revision this change produced.

Removing a coin only stops the watcher looking for new entries on it. Open bot
trades are managed per execution command (``reconcile_pending``, the partial-exit
ladder, BloFin mark price), never per watched coin, so they keep being managed.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID, uuid4

import structlog
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError
from app.db.models import AuditLog
from app.market_contracts.adapters.bybit_usdt_perpetual import (
    BYBIT_ALLOWED_HOSTS,
    BYBIT_ALLOWED_PATHS,
    BYBIT_CATEGORY,
)
from app.market_contracts.adapters.http import ReadOnlyHttpGetClient
from app.market_contracts.errors import WrongInstrumentError
from app.market_contracts.identity import require_linear_usdt_symbol
from app.workers.watcher_watchlist import (
    MAX_WATCHLIST_SLOTS,
    WatchlistConfiguration,
    WatchlistValidationError,
)

logger = structlog.get_logger(__name__)

UNDO_PREFIX = "tw1:"
_UNDO = "u"
_SIGNATURE_HEX = 16
AUDIT_RESOURCE = "telegram_watchlist_change"


# --------------------------------------------------------------------------- #
# Planning (pure)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class WatchlistPlan:
    before: tuple[tuple[str, bool], ...]
    after: tuple[tuple[str, bool], ...]
    removed: tuple[str, ...]
    added: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WatchlistRefusal:
    reason: str


def watched(slots: Sequence[tuple[str, bool]]) -> tuple[str, ...]:
    """Watched base coins, in slot order."""

    return tuple(base(symbol) for symbol, enabled in slots if enabled)


def base(symbol: str) -> str:
    return symbol[:-4] if symbol.endswith("USDT") else symbol


def config_slots(config: WatchlistConfiguration) -> tuple[tuple[str, bool], ...]:
    return tuple((slot.symbol, slot.enabled) for slot in config.slots)


def plan_change(
    slots: Sequence[tuple[str, bool]],
    *,
    coins_out: Sequence[str],
    coins_in: Sequence[str],
    max_watched: int,
) -> WatchlistPlan | WatchlistRefusal:
    """The new slots: a removed coin's slot is switched off (or reused by a new coin);
    a new coin takes its own switched-off slot, a freed slot, any switched-off slot,
    then a new slot, in that order."""

    current = [(symbol, enabled) for symbol, enabled in slots]
    now = watched(current)
    limit = min(MAX_WATCHLIST_SLOTS, max_watched)
    for coin in coins_out:
        if coin not in now:
            return WatchlistRefusal(f"I'm not watching {coin}. Watching: {_words(now)}.")
    for coin in coins_in:
        if coin in now and coin not in coins_out:
            return WatchlistRefusal(f"I'm already watching {coin}.")
    freed: list[int] = []
    for coin in coins_out:
        index = next(i for i, (s, on) in enumerate(current) if on and base(s) == coin)
        current[index] = (current[index][0], False)
        freed.append(index)
    for coin in coins_in:
        symbol = f"{coin}USDT"
        own = next((i for i, (s, _) in enumerate(current) if s == symbol), None)
        if own is not None:
            current[own] = (symbol, True)
            if own in freed:
                freed.remove(own)
            continue
        spare = [i for i in freed if not current[i][1]] or [
            i for i, (_, on) in enumerate(current) if not on
        ]
        if spare:
            index = spare[0]
            if index in freed:
                freed.remove(index)
            current[index] = (symbol, True)
        elif len(current) < MAX_WATCHLIST_SLOTS:
            current.append((symbol, True))
        else:
            return WatchlistRefusal(
                f"all {MAX_WATCHLIST_SLOTS} slots are in use. Say 'replace <coin> with {coin}'."
            )
    if len(watched(current)) > limit:
        return WatchlistRefusal(
            f"the watcher watches at most {limit} coins. Say 'replace <coin> with "
            f"{coins_in[0] if coins_in else '<coin>'}'."
        )
    return WatchlistPlan(
        before=tuple(slots),
        after=tuple(current),
        removed=tuple(coins_out),
        added=tuple(coins_in),
    )


def _words(coins: Sequence[str]) -> str:
    return ", ".join(coins) if coins else "nothing"


# --------------------------------------------------------------------------- #
# Venue checks for a new coin (reads only)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class CoinCheck:
    ok: bool
    reason: str | None = None


class CoinChecker(Protocol):
    def check(self, coin: str) -> CoinCheck: ...

    def is_known(self, coin: str) -> bool:
        """Is this a coin the venue catalogs already read name? No network call."""
        ...


VenueRead = Callable[[str], CoinCheck]
_CATALOG_TTL_SECONDS = 600.0
_BYBIT_COOLDOWN_SECONDS = 300.0


class VenueCoinChecker:
    """Binance USD-M, Bybit linear (market data and its failover) and BloFin (demo client).

    Each venue answers listed, not listed, or could not be reached; only "listed on
    all three" passes. Public GETs only. Binance and BloFin are read as one catalog
    each and kept for ten minutes. Bybit goes through the market-data HTTP client
    (host and path allowlist, request budget, no retries); when Bybit is blocked or
    rate limited the checker refuses without asking again for five minutes.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        reads: Sequence[VenueRead] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._reads = (
            tuple(reads) if reads is not None else (self._binance, self._bybit, self._blofin)
        )
        self._monotonic = monotonic
        self._binance_book: tuple[float, dict[str, object]] | None = None
        self._binance_coins: frozenset[str] = frozenset()
        self._blofin_book: tuple[float, dict[str, object]] | None = None
        self._blofin_provider: Any = None
        self._bybit_http: ReadOnlyHttpGetClient | None = None
        self._bybit_down_until = 0.0

    def check(self, coin: str) -> CoinCheck:
        try:
            require_linear_usdt_symbol(f"{coin}USDT")
        except WrongInstrumentError:
            return CoinCheck(False, f"{coin} isn't a coin name I can read.")
        for read in self._reads:
            result = read(coin)
            if not result.ok:
                return result
        return CoinCheck(True)

    def is_known(self, coin: str) -> bool:
        """Listed in a catalog this checker already holds (never reads the network)."""

        if coin in self._binance_coins:
            return True
        book = self._blofin_book
        return book is not None and coin in book[1]

    def close(self) -> None:
        if self._bybit_http is not None:
            self._bybit_http.close()
            self._bybit_http = None

    def _binance(self, coin: str) -> CoinCheck:
        from app.market_contracts.adapters.binance_rest_gate import process_binance_rest_gate
        from app.market_contracts.contract_discovery import fetch_binance_usdm_exchange_info
        from app.market_contracts.provider_contracts import (
            ContractProviderUnreachableError,
            contract_from_binance_exchange_info,
        )

        cached = self._binance_book
        if cached is None or self._monotonic() - cached[0] > _CATALOG_TTL_SECONDS:
            try:
                payload = fetch_binance_usdm_exchange_info(rest_gate=process_binance_rest_gate())
            except ContractProviderUnreachableError:
                return CoinCheck(False, f"I couldn't reach Binance to check {coin}.")
            cached = self._binance_book = (self._monotonic(), payload)
            self._binance_coins = _binance_coins(payload)
        try:
            contract_from_binance_exchange_info(cached[1], requested_symbol=f"{coin}USDT")
        except Exception:
            return CoinCheck(False, f"{coin} isn't a trading USDT perpetual on Binance.")
        return CoinCheck(True)

    def _bybit(self, coin: str) -> CoinCheck:
        from app.market_contracts.provider_contracts import contract_from_bybit_instruments

        unreachable = CoinCheck(False, f"I couldn't reach Bybit to check {coin}.")
        if self._monotonic() < self._bybit_down_until:
            return unreachable
        try:
            payload = self._bybit_client().get_json(
                "/v5/market/instruments-info",
                {"category": BYBIT_CATEGORY, "symbol": f"{coin}USDT"},
            )
        except Exception as exc:  # 403/451, 429/418, network, budget: all fail closed
            self._bybit_down_until = self._monotonic() + _BYBIT_COOLDOWN_SECONDS
            logger.info("telegram_watchlist_bybit_read_failed", error_class=type(exc).__name__)
            return unreachable
        if not isinstance(payload, dict) or str(payload.get("retCode", "")) != "0":
            self._bybit_down_until = self._monotonic() + _BYBIT_COOLDOWN_SECONDS
            return unreachable
        try:
            contract_from_bybit_instruments(payload, requested_symbol=f"{coin}USDT")
        except Exception:
            return CoinCheck(False, f"{coin} isn't a trading USDT perpetual on Bybit.")
        return CoinCheck(True)

    def _bybit_client(self) -> ReadOnlyHttpGetClient:
        if self._bybit_http is None:
            self._bybit_http = ReadOnlyHttpGetClient(
                base_url=self._settings.bybit_perpetual_base_url,
                timeout_seconds=8.0,
                allowed_hosts=BYBIT_ALLOWED_HOSTS,
                allowed_paths=BYBIT_ALLOWED_PATHS,
                failure_label="Bybit USDT perpetual",
                max_retries=0,
                fail_fast_rate_limits=True,
                weight_per_minute=240,
            )
        return self._bybit_http

    def _blofin(self, coin: str) -> CoinCheck:
        try:
            listed = self._blofin_listing()
        except Exception as exc:
            logger.info("telegram_watchlist_blofin_read_failed", error_class=type(exc).__name__)
            return CoinCheck(False, f"I couldn't read {coin} on BloFin.")
        if coin not in listed:
            return CoinCheck(False, f"{coin} isn't a USDT perpetual on BloFin.")
        return CoinCheck(True)

    def _blofin_listing(self) -> dict[str, object]:
        """Live linear USDT perpetuals on BloFin (base coin -> instrument), one public read.

        One demo client serves every read (it opens and closes its own connection per
        request), and the instrument list is kept for ten minutes."""

        cached = self._blofin_book
        if cached is not None and self._monotonic() - cached[0] <= _CATALOG_TTL_SECONDS:
            return cached[1]
        if self._blofin_provider is None:
            from app.providers.exchange.blofin_account import BloFinAccountProvider
            from app.providers.exchange.factory import build_blofin_client

            self._blofin_provider = BloFinAccountProvider(build_blofin_client(self._settings))
        listed: dict[str, object] = {}
        for item in self._blofin_provider.get_instruments():
            if (
                item.active
                and item.quote_currency == "USDT"
                and item.instrument_type in {"SWAP", "PERPETUAL"}
                and item.inst_id == f"{item.base_currency}-USDT"
            ):
                listed[item.base_currency] = item
        self._blofin_book = (self._monotonic(), listed)
        return listed


def _binance_coins(payload: dict[str, object]) -> frozenset[str]:
    rows = payload.get("symbols")
    if not isinstance(rows, list):
        return frozenset()
    return frozenset(
        str(row["baseAsset"])
        for row in rows
        if isinstance(row, dict)
        and row.get("status") == "TRADING"
        and row.get("contractType") == "PERPETUAL"
        and row.get("quoteAsset") == "USDT"
        and row.get("baseAsset")
    )


# --------------------------------------------------------------------------- #
# Undo callback (signed)
# --------------------------------------------------------------------------- #


def _undo_key(settings: Settings) -> bytes:
    return hashlib.sha256(b"telegram-watchlist-undo:" + settings.jwt_secret.encode()).digest()


def _signature(settings: Settings, organization_id: UUID, change_id: UUID) -> str:
    message = f"{organization_id.hex}:{change_id.hex}".encode()
    return hmac.new(_undo_key(settings), message, hashlib.sha256).hexdigest()[:_SIGNATURE_HEX]


def undo_callback_data(settings: Settings, organization_id: UUID, change_id: UUID) -> str:
    signature = _signature(settings, organization_id, change_id)
    return f"{UNDO_PREFIX}{_UNDO}:{change_id.hex}:{signature}"


def parse_undo_callback(settings: Settings, organization_id: UUID, data: str | None) -> UUID | None:
    """The change id of a correctly signed Undo for this organization, else None."""

    if not data or not data.startswith(UNDO_PREFIX):
        return None
    parts = data[len(UNDO_PREFIX) :].split(":")
    if len(parts) != 3 or parts[0] != _UNDO:
        return None
    try:
        change_id = UUID(hex=parts[1])
    except ValueError:
        return None
    expected = _signature(settings, organization_id, change_id)
    return change_id if hmac.compare_digest(expected, parts[2]) else None


def undo_keyboard(settings: Settings, organization_id: UUID, change_id: UUID) -> dict[str, object]:
    data = undo_callback_data(settings, organization_id, change_id)
    return {"inline_keyboard": [[{"text": "Undo", "callback_data": data}]]}


# --------------------------------------------------------------------------- #
# Store
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class AppliedChange:
    change_id: UUID
    before: tuple[tuple[str, bool], ...]
    after: tuple[tuple[str, bool], ...]
    revision: int


@dataclass(slots=True)
class UndoOutcome:
    state: str  # "undone" | "changed_since" | "not_found"
    before: tuple[tuple[str, bool], ...] = field(default_factory=tuple)
    after: tuple[tuple[str, bool], ...] = field(default_factory=tuple)


class WatchlistControlStore:
    """Reads and writes the organization's watchlist through the Settings repository."""

    def __init__(
        self,
        session: Session,
        *,
        organization_id: UUID,
        user_id: UUID,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        from app.repositories.watcher_watchlist import WatcherWatchlistRepository

        self._session = session
        self._repo = WatcherWatchlistRepository(session)
        self._organization_id = organization_id
        self._user_id = user_id
        self._clock = clock

    def load(self) -> WatchlistConfiguration:
        return self._repo.load(self._organization_id)

    def apply(
        self, plan: WatchlistPlan, *, expected_revision: int, action: str = "change"
    ) -> AppliedChange:
        """Save the new slots (raises ``ConflictError`` / ``WatchlistValidationError``)."""

        config = self._repo.replace(
            self._organization_id, list(plan.after), expected_revision=expected_revision
        )
        change_id = uuid4()
        self._audit(
            change_id, plan, before_revision=expected_revision, config=config, action=action
        )
        self._session.commit()
        return AppliedChange(change_id, plan.before, config_slots(config), config.revision)

    def _undo_target(
        self, change_id: UUID
    ) -> tuple[UndoOutcome, None] | tuple[None, tuple[tuple[str, bool], ...]]:
        """The slots an undo would restore, or the outcome that already stops it."""

        row = self._session.get(AuditLog, change_id)
        if (
            row is None
            or row.organization_id != self._organization_id
            or row.resource_type != AUDIT_RESOURCE
            or not isinstance(row.before, dict)
            or not isinstance(row.after, dict)
        ):
            return UndoOutcome("not_found"), None
        if self.load().revision != row.after.get("revision"):
            return UndoOutcome("changed_since"), None
        return None, tuple((str(s), bool(e)) for s, e in row.before.get("slots", []))

    def undo_readds(self, change_id: UUID) -> UndoOutcome | tuple[str, ...]:
        """Coins an undo would watch again that are not watched now (they need the same
        venue check as a forward change), or the outcome that already stops the undo."""

        stopped, restore = self._undo_target(change_id)
        if stopped is not None or restore is None:
            return stopped or UndoOutcome("not_found")
        now = watched(config_slots(self.load()))
        return tuple(coin for coin in watched(restore) if coin not in now)

    def undo(self, change_id: UUID) -> UndoOutcome:
        stopped, restore = self._undo_target(change_id)
        if stopped is not None or restore is None:
            return stopped or UndoOutcome("not_found")
        current = self.load()
        plan = WatchlistPlan(before=config_slots(current), after=restore, removed=(), added=())
        try:
            applied = self.apply(plan, expected_revision=current.revision, action="undo")
        except (ConflictError, WatchlistValidationError):
            self._session.rollback()
            return UndoOutcome("changed_since")
        return UndoOutcome("undone", before=applied.before, after=applied.after)

    def _audit(
        self,
        change_id: UUID,
        plan: WatchlistPlan,
        *,
        before_revision: int,
        config: WatchlistConfiguration,
        action: str,
    ) -> None:
        from app.schemas.common import ActorType, AuditEventType

        self._session.add(
            AuditLog(
                id=change_id,
                organization_id=self._organization_id,
                user_id=self._user_id,
                actor="telegram_owner_chat",
                actor_type=ActorType.USER,
                action=AuditEventType.WATCHLIST_UPDATED,
                resource_type=AUDIT_RESOURCE,
                resource_id=change_id.hex,
                redacted_metadata={"source": "telegram", "action": action},
                before={"revision": before_revision, "slots": [list(s) for s in plan.before]},
                after={
                    "revision": config.revision,
                    "slots": [list(s) for s in config_slots(config)],
                },
                event_at=self._clock(),
            )
        )
        self._session.flush()

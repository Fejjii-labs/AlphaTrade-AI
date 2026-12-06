"""Pre-warmed governed demo state so a Telegram "now" trade sends one POST (fast path).

A background thread keeps the reads ``GovernedBloFinDemoProvider.snapshot``
would make, on its own client (its throttle never delays the order client):

- account (positions, pending orders and TP/SL, USDT balance): every
  ``account_interval`` seconds (default 1.5 s, 4 GETs), usable while younger
  than ``ACCOUNT_MAX_AGE`` (2 s);
- settings (permissions, NET mode, margin mode): every 15 s, usable for 30 s;
- instrument terms, leverage-info and position tiers per listed coin: every
  120 s, usable for 300 s.

Freshness is measured on a monotonic clock from the end of each read. A group
older than its bound, or a failed read, makes ``snapshot`` return ``None`` and
the executor takes the full read path; so does any check that fails on the warm
reads, so the refusal the owner sees always comes from a fresh full read. The
order book comes from the demo WebSocket (``books5``) when it is under
``BOOK_MAX_AGE`` (2 s) old and deep enough for the risk-sized quantity, else
from one REST read. A keep-warm GET on the order client every 20 s keeps its
pooled connection open, so the POST does not pay a new TLS handshake.

Nothing here sends an order or writes to the account.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from functools import partial
from typing import Any

import structlog

from app.providers.exchange.governed_blofin import DemoVenueSnapshot, GovernedBloFinDemoProvider
from app.providers.exchange.governed_blofin_warm import (
    WarmAccount,
    WarmInstrument,
    WarmSettings,
    assemble_snapshot,
    read_account,
    read_instrument,
    read_settings,
)
from app.schemas.trade_plan import EntrySide

logger = structlog.get_logger(__name__)

ACCOUNT_MAX_AGE = 2.0
SETTINGS_MAX_AGE = 30.0
INSTRUMENT_MAX_AGE = 300.0
BOOK_MAX_AGE = 2.0
_SETTINGS_INTERVAL = 15.0
_INSTRUMENT_INTERVAL = 120.0
_KEEP_WARM_INTERVAL = 20.0

BookRows = tuple[list[dict[str, Any]], datetime]
"""REST-shaped order book rows and when they were received."""


@dataclass(frozen=True, slots=True)
class _Stamped:
    value: Any
    at: float  # monotonic time the read finished


@dataclass(frozen=True, slots=True)
class WarmSnapshot:
    snapshot: DemoVenueSnapshot
    book_source: str  # "ws" | "rest"


class WarmDemoState:
    def __init__(
        self,
        *,
        provider_factory: Callable[[], GovernedBloFinDemoProvider],
        instruments: tuple[str, ...],
        flat_per_instrument: bool = False,
        account_interval: float = 1.5,
        keep_warm: Callable[[], None] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._provider_factory = provider_factory
        self._provider: GovernedBloFinDemoProvider | None = None
        self._instruments = instruments
        self._flat_per_instrument = flat_per_instrument
        self._account_interval = account_interval
        self._keep_warm = keep_warm
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._settings: _Stamped | None = None
        self._account: _Stamped | None = None
        self._instrument: dict[str, _Stamped] = {}
        self._kept_warm_at: float | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.refreshes = 0

    # ------------------------------------------------------------ refresh

    def refresh(self) -> None:
        """One pass: settings and instruments when due, then the account, then keep-warm.

        Each read is stamped with the monotonic time it started, so its age counts
        the time the read itself took.
        """

        now = self._monotonic()
        settings = self._fresh(self._settings, _SETTINGS_INTERVAL, now)
        if settings is None:
            started = self._monotonic()
            settings = self._read("settings", read_settings)
            with self._lock:
                previous = None if self._settings is None else self._settings.value
                self._settings = None if settings is None else _Stamped(settings, started)
                if settings is None or (
                    previous is not None and previous.margin_mode != settings.margin_mode
                ):
                    # Leverage-info and tiers were read in the old margin mode.
                    self._instrument.clear()
        if settings is not None:
            for instrument in self._instruments:
                with self._lock:
                    stamped = self._instrument.get(instrument)
                if self._fresh(stamped, _INSTRUMENT_INTERVAL, now) is not None:
                    continue
                symbol, mode = instrument.replace("-", ""), settings.margin_mode
                started = self._monotonic()
                rules = self._read(
                    "instrument", partial(read_instrument, symbol=symbol, margin_mode=mode)
                )
                with self._lock:
                    if rules is None:
                        self._instrument.pop(instrument, None)
                    else:
                        self._instrument[instrument] = _Stamped(rules, started)
        started = self._monotonic()
        account = self._read("account", read_account)
        with self._lock:
            self._account = None if account is None else _Stamped(account, started)
        self._keep_order_client_warm()
        self.refreshes += 1

    def _read(self, group: str, read: Callable[[GovernedBloFinDemoProvider], Any]) -> Any:
        try:
            if self._provider is None:
                self._provider = self._provider_factory()
            return read(self._provider)
        except Exception as exc:
            logger.info("telegram_warm_read_failed", group=group, error_class=type(exc).__name__)
            return None

    def _keep_order_client_warm(self) -> None:
        if self._keep_warm is None:
            return
        now = self._monotonic()
        if self._kept_warm_at is not None and now - self._kept_warm_at < _KEEP_WARM_INTERVAL:
            return
        self._kept_warm_at = now
        try:
            self._keep_warm()
        except Exception as exc:
            logger.info("telegram_keep_warm_failed", error_class=type(exc).__name__)

    @staticmethod
    def _fresh(stamped: _Stamped | None, max_age: float, now: float) -> Any:
        if stamped is None or now - stamped.at > max_age:
            return None
        return stamped.value

    # ------------------------------------------------------------ thread

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="telegram-warm-state", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            started = self._monotonic()
            self.refresh()
            self._stop.wait(max(0.1, self._account_interval - (self._monotonic() - started)))

    # ------------------------------------------------------------ use

    def equity(self) -> Decimal | None:
        """Venue equity (with unrealized P&L) from an account read under 2 s old."""

        account = self._usable_account()
        if account is None:
            return None
        equity = account.balance.equity
        return equity if isinstance(equity, Decimal) else None

    def contract_multiplier(self, instrument: str) -> Decimal | None:
        with self._lock:
            stamped = self._instrument.get(instrument)
        return None if stamped is None else stamped.value.multiplier

    def ages(self) -> dict[str, float | None]:
        now = self._monotonic()
        with self._lock:
            account, settings = self._account, self._settings
        return {
            "account": None if account is None else round(now - account.at, 3),
            "settings": None if settings is None else round(now - settings.at, 3),
        }

    def snapshot(
        self,
        *,
        instrument: str,
        side: EntrySide,
        required_leverage: Decimal | None,
        margin_mode: str | None,
        ws_book: BookRows | None,
        rest_book: Callable[[], BookRows],
        needed_contracts: Decimal | None,
        now: datetime,
    ) -> WarmSnapshot | None:
        """A snapshot from warm reads, or ``None`` for the full read path."""

        current = self._monotonic()
        with self._lock:
            settings: WarmSettings | None = self._fresh(self._settings, SETTINGS_MAX_AGE, current)
            account: WarmAccount | None = self._fresh(self._account, ACCOUNT_MAX_AGE, current)
            rules: WarmInstrument | None = self._fresh(
                self._instrument.get(instrument), INSTRUMENT_MAX_AGE, current
            )
        if settings is None or account is None or rules is None:
            return None
        book, source = ws_book, "ws"
        if book is not None and not _usable_ws_book(book, side, needed_contracts, now):
            book = None
        if book is None:
            try:
                book, source = rest_book(), "rest"
            except Exception as exc:
                logger.info("telegram_fast_book_failed", error_class=type(exc).__name__)
                return None
        rows, received_at = book
        try:
            snapshot = assemble_snapshot(
                settings=settings,
                instrument=rules,
                account=account,
                book=rows,
                received_at=received_at,
                side=side,
                required_leverage=required_leverage,
                margin_mode=margin_mode,
                flat_per_instrument=self._flat_per_instrument,
            )
        except Exception as exc:
            # The full read path re-checks and gives the refusal with diagnostics.
            logger.info("telegram_fast_snapshot_refused", error_class=type(exc).__name__)
            return None
        return WarmSnapshot(snapshot, source)

    def _usable_account(self) -> WarmAccount | None:
        with self._lock:
            account: WarmAccount | None = self._fresh(
                self._account, ACCOUNT_MAX_AGE, self._monotonic()
            )
        return account


def _usable_ws_book(book: BookRows, side: EntrySide, needed: Decimal | None, now: datetime) -> bool:
    """Under ``BOOK_MAX_AGE`` and, on the side taken, deep enough for the sized quantity
    (the WebSocket sends 5 levels; a thin top of book would shrink the size)."""

    rows, received_at = book
    if not 0 <= (now - received_at).total_seconds() <= BOOK_MAX_AGE:
        return False
    if needed is None:
        return True
    try:
        levels = rows[0]["asks" if side is EntrySide.BUY else "bids"]
        depth = sum((Decimal(str(level[1])) for level in levels), Decimal(0))
    except (KeyError, IndexError, TypeError, ArithmeticError, ValueError):
        return False
    return depth >= needed

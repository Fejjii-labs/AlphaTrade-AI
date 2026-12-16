"""Pre-warmed governed demo state so a Telegram "now" trade sends one POST (fast path).

A background thread keeps the reads ``GovernedBloFinDemoProvider.snapshot``
would make, on its own client (its throttle never delays the order client):

- account, every ``account_interval`` seconds (default 1.5 s): key permissions,
  NET mode, margin mode, leverage-info for every listed coin (one batch GET),
  positions, pending orders and TP/SL, USDT balance (8 GETs, 7 of them
  concurrent). Usable while younger than ``ACCOUNT_MAX_AGE`` (2.5 s, counted
  from the start of the reads; the send's own reuse rule is 3 s). Anything an
  operator can change out of band (leverage, margin mode, positions) is in
  this group;
- public contract terms and position tiers per coin, in the account's margin
  mode: every 120 s, usable for 300 s, read again at once when the margin
  mode changes.

A group older than its bound, or a failed read, makes ``snapshot`` return
``None`` and the executor takes the full read path; so does any check that fails
on the warm reads, so the refusal the owner sees always comes from a fresh full
read. A rate-limit (429) or authentication error backs off exponentially (2 s
doubling to 60 s) and drops the warm state, so the fast path falls back to the
full path until a read succeeds again.

The order book comes from the demo WebSocket (``books5``) when it is under
``BOOK_MAX_AGE`` (2 s) old and deep enough for the risk-sized quantity, else
from one REST read. A keep-warm GET on the order client every 20 s keeps its
pooled connection open, so the POST does not pay a new TLS handshake.

Started and stopped with the executor (Telegram runtime, lease held, kill switch
off). Nothing here sends an order or writes to the account.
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

from app.providers.exchange.errors import ExchangeAuthError, ExchangeRateLimitError
from app.providers.exchange.governed_blofin import DemoVenueSnapshot, GovernedBloFinDemoProvider
from app.providers.exchange.governed_blofin_warm import (
    WarmAccount,
    WarmInstrument,
    assemble_snapshot,
    read_account,
    read_instrument,
)
from app.schemas.trade_plan import EntrySide

logger = structlog.get_logger(__name__)

ACCOUNT_MAX_AGE = 2.5
INSTRUMENT_MAX_AGE = 300.0
BOOK_MAX_AGE = 2.0
BACKOFF_FIRST = 2.0
BACKOFF_CAP = 60.0
_INSTRUMENT_INTERVAL = 120.0
_KEEP_WARM_INTERVAL = 20.0

BookRows = tuple[list[dict[str, Any]], datetime]
"""REST-shaped order book rows and when they were received."""


class _BackOffError(Exception):
    """A rate-limit or authentication error: stop reading for a while."""


@dataclass(frozen=True, slots=True)
class _Stamped:
    value: Any
    at: float  # monotonic time the read started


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
        self._account: _Stamped | None = None
        self._instrument: dict[str, _Stamped] = {}
        self._kept_warm_at: float | None = None
        self._backoff_until: float | None = None
        self._backoff_delay = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.refreshes = 0

    # ------------------------------------------------------------ refresh

    def refresh(self, generation: threading.Event | None = None) -> None:
        """One pass: the account group, then contract terms when due, then keep-warm.

        Each read is stamped with the monotonic time it started, so its age counts
        the time the read itself took. Skipped while backing off. With
        ``generation`` (the thread's own stop event), nothing is stored once that
        generation was stopped or replaced: a read that outlived its thread is
        dropped.
        """

        if self.backing_off:
            return
        try:
            started = self._monotonic()
            account = self._read(
                "account", partial(read_account, instruments=self._instruments), generation
            )
            with self._lock:
                if not self._current(generation):
                    return
                previous = None if self._account is None else self._account.value
                self._account = None if account is None else _Stamped(account, started)
                if account is None or (
                    previous is not None and previous.margin_mode != account.margin_mode
                ):
                    # Position tiers were read in the old margin mode.
                    self._instrument.clear()
            if account is not None:
                self._refresh_instruments(account.margin_mode, generation)
                self._backoff_delay = 0.0
        except _BackOffError:
            return
        self._keep_order_client_warm()
        self.refreshes += 1

    def _current(self, generation: threading.Event | None) -> bool:
        """Under ``self._lock``: may this generation still store what it read?"""

        return generation is None or (generation is self._stop and not generation.is_set())

    def _refresh_instruments(
        self, margin_mode: str, generation: threading.Event | None = None
    ) -> None:
        now = self._monotonic()
        for instrument in self._instruments:
            with self._lock:
                stamped = self._instrument.get(instrument)
            if self._fresh(stamped, _INSTRUMENT_INTERVAL, now) is not None:
                continue
            started = self._monotonic()
            rules = self._read(
                "instrument",
                partial(
                    read_instrument, symbol=instrument.replace("-", ""), margin_mode=margin_mode
                ),
                generation,
            )
            with self._lock:
                if not self._current(generation):
                    return
                if rules is None:
                    self._instrument.pop(instrument, None)
                else:
                    self._instrument[instrument] = _Stamped(rules, started)

    def _read(
        self,
        group: str,
        read: Callable[[GovernedBloFinDemoProvider], Any],
        generation: threading.Event | None = None,
    ) -> Any:
        try:
            if self._provider is None:
                self._provider = self._provider_factory()
            return read(self._provider)
        except (ExchangeRateLimitError, ExchangeAuthError) as exc:
            self._back_off(group, exc, generation)
            raise _BackOffError from exc
        except Exception as exc:
            logger.info("telegram_warm_read_failed", group=group, error_class=type(exc).__name__)
            return None

    def _back_off(
        self, group: str, exc: Exception, generation: threading.Event | None = None
    ) -> None:
        with self._lock:
            if not self._current(generation):
                return
            delay = BACKOFF_FIRST if self._backoff_delay <= 0 else self._backoff_delay * 2
            self._backoff_delay = min(delay, BACKOFF_CAP)
            self._backoff_until = self._monotonic() + self._backoff_delay
            self._account = None  # the fast path falls back while backing off
        logger.warning(
            "telegram_warm_backoff",
            group=group,
            error_class=type(exc).__name__,
            seconds=self._backoff_delay,
        )

    @property
    def backing_off(self) -> bool:
        until = self._backoff_until
        return until is not None and self._monotonic() < until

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
        """Start a new generation (non-blocking). A thread still inside a slow read
        keeps its own, already set, stop event: it stores nothing and exits."""

        with self._lock:
            alive = self._thread is not None and self._thread.is_alive()
            if alive and not self._stop.is_set():
                return
            stop = threading.Event()
            self._stop = stop
            thread = threading.Thread(
                target=self._run, args=(stop,), name="telegram-warm-state", daemon=True
            )
            self._thread = thread
        thread.start()

    def stop(self) -> None:
        """Stop reading and drop everything read (nothing stale survives a restart)."""

        with self._lock:
            self._stop.set()
            self._account = None
            self._instrument.clear()

    def _run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            started = self._monotonic()
            self.refresh(stop)
            wait = self._account_interval - (self._monotonic() - started)
            if self._backoff_until is not None:
                wait = max(wait, self._backoff_until - self._monotonic())
            stop.wait(max(0.1, wait))

    # ------------------------------------------------------------ use

    def equity(self) -> Decimal | None:
        """Venue equity (with unrealized P&L) from an account read under the bound."""

        account = self._usable_account()
        if account is None:
            return None
        equity = account.balance.equity
        return equity if isinstance(equity, Decimal) else None

    def tick_size(self, instrument: str) -> Decimal | None:
        with self._lock:
            stamped = self._instrument.get(instrument)
        return None if stamped is None else stamped.value.tick

    def contract_multiplier(self, instrument: str) -> Decimal | None:
        with self._lock:
            stamped = self._instrument.get(instrument)
        return None if stamped is None else stamped.value.multiplier

    def ages(self) -> dict[str, float | None]:
        now = self._monotonic()
        with self._lock:
            account = self._account
        return {"account": None if account is None else round(now - account.at, 3)}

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

        if self.backing_off:
            return None
        current = self._monotonic()
        with self._lock:
            account: WarmAccount | None = self._fresh(self._account, ACCOUNT_MAX_AGE, current)
            rules: WarmInstrument | None = self._fresh(
                self._instrument.get(instrument), INSTRUMENT_MAX_AGE, current
            )
        if account is None or rules is None:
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
                account=account,
                instrument=rules,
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
        if self.backing_off:
            return None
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

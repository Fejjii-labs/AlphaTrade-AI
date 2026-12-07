"""Primary/secondary perpetual evidence selection.

A failure of the primary source switches the whole active identity. It does
not copy a secondary price into a primary observation.
"""

from __future__ import annotations

import threading
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import NoReturn
from uuid import UUID

import structlog

from app.market_contracts.adapters.protocol import PerpetualMarketSource
from app.market_contracts.cursor import TradeStreamSnapshot
from app.market_contracts.derivatives import DerivativeMetric, DerivativeObservation
from app.market_contracts.errors import (
    EvidenceSourceSwitchRequiredError,
    RateLimitedError,
    RegionalProviderFailureError,
    UpstreamBanError,
    WrongSourceError,
)
from app.market_contracts.identity import EvidenceMarketIdentity, InstrumentIdentity
from app.market_contracts.ohlcv import ClosedOhlcvSeries
from app.market_contracts.order_book import OrderBookObservation, order_book_observation
from app.market_contracts.trade_reduction import build_released_trade_snapshot
from app.market_contracts.trades import OrderedTradeBatch
from app.providers.base import ProviderHealth, ProviderKind, ProviderStatus
from app.schemas.common import Timeframe
from app.schemas.nested_continuation import EvidenceAvailability

_SWITCH_ERRORS = (UpstreamBanError, RegionalProviderFailureError, RateLimitedError)

logger = structlog.get_logger(__name__)

# Tracked sources that are on their secondary venue right now. The paper worker
# reads this once per cycle to log and page a failover (market_ban_visibility).
# Weak references: a source that is dropped without ``close`` cannot pin "active".
_ON_SECONDARY: weakref.WeakSet[FailoverPerpetualSource] = weakref.WeakSet()
# Every tracked source, on either venue (the Bot page "Price source" status).
_TRACKED: weakref.WeakSet[FailoverPerpetualSource] = weakref.WeakSet()
_ON_SECONDARY_GUARD = threading.Lock()


@dataclass(frozen=True, slots=True)
class FailoverVenueState:
    """One tracked symbol: which venue it reads, and why and since when on the secondary.

    ``reason`` is ``banned`` (HTTP 418), ``rate_limited`` (HTTP 429 or a closed
    request gate) or ``unreachable`` (regional failure); empty on the primary.
    """

    symbol: str
    on_secondary: bool
    reason: str = ""
    since: datetime | None = None


def failover_symbols_on_secondary() -> tuple[str, ...]:
    """Provider symbols of tracked sources that currently read the secondary venue."""

    with _ON_SECONDARY_GUARD:
        return tuple(sorted({item.secondary_symbol for item in _ON_SECONDARY}))


def failover_venue_states() -> tuple[FailoverVenueState, ...]:
    """One state per tracked symbol, sorted. A symbol is on the secondary when any
    of its tracked sources is; its reason and time are the earliest switch's."""

    with _ON_SECONDARY_GUARD:
        sources = list(_TRACKED)
    by_symbol: dict[str, FailoverVenueState] = {}
    for source in sources:
        symbol = source.secondary_symbol
        state = FailoverVenueState(
            symbol=symbol,
            on_secondary=source.using_secondary,
            reason=source.switch_reason if source.using_secondary else "",
            since=source.switched_at if source.using_secondary else None,
        )
        known = by_symbol.get(symbol)
        if known is None or _earlier_switch(state, known):
            by_symbol[symbol] = state
    return tuple(by_symbol[symbol] for symbol in sorted(by_symbol))


def _earlier_switch(state: FailoverVenueState, known: FailoverVenueState) -> bool:
    if state.on_secondary != known.on_secondary:
        return state.on_secondary
    if state.since is None or known.since is None:
        return False
    return state.since < known.since


def _switch_reason(exc: Exception) -> str:
    if isinstance(exc, UpstreamBanError):
        return "banned"
    if isinstance(exc, RateLimitedError):
        return "rate_limited"
    return "unreachable"


def _require_market_data_kind(primary_kind: ProviderKind, secondary_kind: ProviderKind) -> None:
    """Refuse a failover pair that is not one shared market-data capability."""

    if primary_kind is ProviderKind.MARKET_DATA and secondary_kind is ProviderKind.MARKET_DATA:
        return
    raise WrongSourceError(
        "Primary and secondary perpetual sources must both report the market_data provider kind."
    )


class FailoverPerpetualSource:
    """One active venue at a time. Secondary is used only after an explicit switch.

    ``kind`` is the provider capability of the active source, not the venue name.
    Perpetual evidence is market data. Construction refuses a pair unless both
    sources report :attr:`ProviderKind.MARKET_DATA`, so a switch cannot change
    the category the provider registry records at startup.
    """

    def __init__(
        self,
        primary: PerpetualMarketSource,
        secondary: PerpetualMarketSource,
        *,
        primary_instrument: InstrumentIdentity,
        secondary_instrument: InstrumentIdentity,
    ) -> None:
        if primary_instrument.instrument_id == secondary_instrument.instrument_id:
            raise WrongSourceError("Primary and secondary evidence must be different instruments.")
        if primary_instrument.venue is secondary_instrument.venue:
            raise WrongSourceError("Primary and secondary evidence must not share a venue.")
        _require_market_data_kind(primary.kind, secondary.kind)
        self._primary = primary
        self._secondary = secondary
        self._primary_instrument = primary_instrument
        self._secondary_instrument = secondary_instrument
        self._using_secondary = False
        self._tracked = False
        self._switched_at: datetime | None = None
        self._switch_reason = ""
        # Optional veto on the way back (the Watcher: Binance lists the symbol).
        self.primary_ready: Callable[[], bool] | None = None
        self.name = primary.name
        self.kind = primary.kind

    @property
    def secondary_symbol(self) -> str:
        return self._secondary_instrument.provider_symbol

    @property
    def switched_at(self) -> datetime | None:
        """When this source last moved to the secondary venue (None on the primary)."""

        return self._switched_at

    @property
    def switch_reason(self) -> str:
        """Why it moved: ``banned``, ``rate_limited`` or ``unreachable`` (empty on the primary)."""

        return self._switch_reason

    @property
    def trade_history_is_tail_only(self) -> bool:
        """True while the active venue serves only its newest prints (Bybit)."""

        return bool(getattr(self.active_source, "trade_history_is_tail_only", False))

    def track_failover(self) -> None:
        """Count this source in ``failover_symbols_on_secondary`` (worker scans only)."""

        self._tracked = True
        with _ON_SECONDARY_GUARD:
            _TRACKED.add(self)
        self._note_venue()

    def untrack_failover(self) -> None:
        """Leave the tracked set now (the owner dropped this source)."""

        self._tracked = False
        with _ON_SECONDARY_GUARD:
            _ON_SECONDARY.discard(self)
            _TRACKED.discard(self)

    def _note_venue(self) -> None:
        if not self._tracked:
            return
        with _ON_SECONDARY_GUARD:
            if self._using_secondary:
                _ON_SECONDARY.add(self)
            else:
                _ON_SECONDARY.discard(self)

    @property
    def using_secondary(self) -> bool:
        return self._using_secondary

    @property
    def active_source(self) -> PerpetualMarketSource:
        if self._using_secondary:
            return self._secondary
        return self._primary

    def active_instrument(self) -> InstrumentIdentity:
        if self._using_secondary:
            return self._secondary_instrument
        return self._primary_instrument

    def fetch_derivative_observation(
        self,
        *,
        identity: EvidenceMarketIdentity,
        instrument: InstrumentIdentity,
        metric: DerivativeMetric,
        observed_at: datetime,
    ) -> DerivativeObservation:
        self._require_active_identity(identity, instrument)
        try:
            return self.active_source.fetch_derivative_observation(
                identity=identity,
                instrument=instrument,
                metric=metric,
                observed_at=observed_at,
            )
        except _SWITCH_ERRORS as exc:
            self._switch(exc)

    def fetch_closed_ohlcv(
        self,
        *,
        identity: EvidenceMarketIdentity,
        instrument: InstrumentIdentity,
        timeframe: Timeframe,
        min_final_bars: int,
        evaluated_at: datetime,
        use_public_kline_cache: bool = True,
    ) -> ClosedOhlcvSeries:
        self._require_active_identity(identity, instrument)
        # Omit the flag when True so doubles that predate the cache still match.
        extra: dict[str, bool] = {}
        if not use_public_kline_cache:
            extra["use_public_kline_cache"] = False
        try:
            return self.active_source.fetch_closed_ohlcv(
                identity=identity,
                instrument=instrument,
                timeframe=timeframe,
                min_final_bars=min_final_bars,
                evaluated_at=evaluated_at,
                **extra,
            )
        except _SWITCH_ERRORS as exc:
            self._switch(exc)

    def fetch_order_book_observation(
        self,
        *,
        identity: EvidenceMarketIdentity,
        instrument: InstrumentIdentity,
        observed_at: datetime,
    ) -> OrderBookObservation:
        self._require_active_identity(identity, instrument)
        fetch = getattr(self.active_source, "fetch_order_book_observation", None)
        if not callable(fetch):
            return order_book_observation(
                identity=identity,
                observed_at=observed_at,
                availability=EvidenceAvailability.UNSUPPORTED,
                reason="provider_has_no_resting_book_contract",
            )
        try:
            item = fetch(identity=identity, instrument=instrument, observed_at=observed_at)
            if not isinstance(item, OrderBookObservation):
                raise WrongSourceError("Active source returned an invalid resting snapshot.")
            return item
        except _SWITCH_ERRORS as exc:
            self._switch(exc)

    def fetch_ordered_trades(
        self,
        *,
        identity: EvidenceMarketIdentity,
        instrument: InstrumentIdentity,
        start: datetime,
        end: datetime,
        source_connection_id: UUID,
        receive_at: datetime,
    ) -> OrderedTradeBatch:
        self._require_active_identity(identity, instrument)
        try:
            return self.active_source.fetch_ordered_trades(
                identity=identity,
                instrument=instrument,
                start=start,
                end=end,
                source_connection_id=source_connection_id,
                receive_at=receive_at,
            )
        except _SWITCH_ERRORS as exc:
            self._switch(exc)

    def reduce_ordered_trades(
        self,
        *,
        identity: EvidenceMarketIdentity,
        instrument: InstrumentIdentity,
        start: datetime,
        end: datetime,
        source_connection_id: UUID,
        receive_at: datetime,
    ) -> TradeStreamSnapshot:
        """Reduce on the active source. A source without reduce is released after fetch."""

        self._require_active_identity(identity, instrument)
        try:
            reduce = getattr(self.active_source, "reduce_ordered_trades", None)
            if callable(reduce):
                reduced = reduce(
                    identity=identity,
                    instrument=instrument,
                    start=start,
                    end=end,
                    source_connection_id=source_connection_id,
                    receive_at=receive_at,
                )
                if not isinstance(reduced, TradeStreamSnapshot):
                    raise WrongSourceError("Trade reduction did not return a snapshot.")
                return reduced
            batch = self.active_source.fetch_ordered_trades(
                identity=identity,
                instrument=instrument,
                start=start,
                end=end,
                source_connection_id=source_connection_id,
                receive_at=receive_at,
            )
            return build_released_trade_snapshot(
                batch.trades,
                identity=identity,
                lineage_id=source_connection_id,
                window_start=start,
                window_end=end,
                observed_at=receive_at,
            )
        except _SWITCH_ERRORS as exc:
            self._switch(exc)

    def fetch_order_flow_snapshot(
        self,
        *,
        identity: EvidenceMarketIdentity,
        instrument: InstrumentIdentity,
        start: datetime,
        end: datetime,
        source_connection_id: UUID,
        receive_at: datetime,
    ) -> TradeStreamSnapshot:
        self._require_active_identity(identity, instrument)
        try:
            fetch = getattr(self.active_source, "fetch_order_flow_snapshot", None)
            if not callable(fetch):
                raise WrongSourceError("Active provider has no verified order-flow contract.")
            snapshot = fetch(
                identity=identity,
                instrument=instrument,
                start=start,
                end=end,
                source_connection_id=source_connection_id,
                receive_at=receive_at,
            )
            if not isinstance(snapshot, TradeStreamSnapshot):
                raise WrongSourceError("Active source returned an invalid order-flow snapshot.")
            return snapshot
        except _SWITCH_ERRORS as exc:
            self._switch(exc)

    def status(self) -> ProviderStatus:
        if self._primary_ban_remaining() is not None:
            # A health read must not ping the banned primary or the secondary.
            if self._using_secondary:
                detail = (
                    "Primary Binance USD-M is temporarily banned; no spot fallback. "
                    f"Active source is {self._secondary.name}. Secondary was not probed."
                )
            else:
                detail = (
                    "Primary Binance USD-M is temporarily banned; no spot fallback. "
                    "Secondary was not called."
                )
            return ProviderStatus(
                name=self.name,
                kind=self.kind,
                health=ProviderHealth.DEGRADED,
                using_fallback=False,
                is_mock=False,
                detail=detail[:300],
                error_message="HTTP 418",
            )
        return self.active_source.status()

    def close(self) -> None:
        """Close both venues' HTTP clients. Each source closes only what it owns."""

        with _ON_SECONDARY_GUARD:
            _ON_SECONDARY.discard(self)
            _TRACKED.discard(self)
        for source in (self._primary, self._secondary):
            close = getattr(source, "close", None)
            if callable(close):
                close()

    def try_recover_primary(self) -> InstrumentIdentity | None:
        """Return the primary instrument when it is healthy again. Do not publish yet."""

        if not self._using_secondary:
            return None
        if self._primary_ban_remaining() is not None:
            return None
        if self.primary_ready is not None and not self.primary_ready():
            return None
        report = self._primary.status()
        if report.health is not ProviderHealth.HEALTHY or report.using_fallback or report.is_mock:
            return None
        self._using_secondary = False
        self._switched_at = None
        self._switch_reason = ""
        self.name = self._primary.name
        self.kind = self._primary.kind
        self._note_venue()
        logger.info(
            "market_source_switched",
            symbol=self.secondary_symbol,
            active=self._primary.name,
            reason="primary_healthy",
        )
        return self._primary_instrument

    def _primary_ban_remaining(self) -> float | None:
        probe = getattr(self._primary, "upstream_ban_remaining_seconds", None)
        if not callable(probe):
            return None
        remaining = probe()
        if isinstance(remaining, bool) or not isinstance(remaining, int | float):
            return None
        if remaining <= 0:
            return None
        return float(remaining)

    def _require_active_identity(
        self,
        identity: EvidenceMarketIdentity,
        instrument: InstrumentIdentity,
    ) -> None:
        active = self.active_instrument()
        if identity.venue is active.venue and instrument.instrument_id == active.instrument_id:
            return
        if self._using_secondary:
            raise EvidenceSourceSwitchRequiredError(
                "Previous venue identity cannot label the secondary source.",
                instrument=active,
            )
        raise WrongSourceError("Evidence identity does not match the active perpetual source.")

    def _switch(self, exc: Exception) -> NoReturn:
        if self._using_secondary:
            raise exc
        self._using_secondary = True
        self._switched_at = datetime.now(UTC)
        self._switch_reason = _switch_reason(exc)
        self.name = self._secondary.name
        self.kind = self._secondary.kind
        self._note_venue()
        logger.warning(
            "market_source_switched",
            symbol=self.secondary_symbol,
            active=self._secondary.name,
            reason=type(exc).__name__,
        )
        raise EvidenceSourceSwitchRequiredError(
            "Primary perpetual source failed. The primary payload was not published.",
            instrument=self._secondary_instrument,
        ) from exc

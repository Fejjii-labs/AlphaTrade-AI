"""Bounded symbol-specific, read-only production market composition.

Discovery proves listing eligibility only. A probe fetches fresh closed candles;
it is not strategy evidence, current-price authority or a Candidate producer.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic

import httpx
import structlog
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.shutdown import sleep
from app.evidence_pipeline.assembler import FirstSliceEvidenceAssembler
from app.evidence_pipeline.setup_lifetime import SetupLifetimeStore
from app.evidence_pipeline.watcher_port import AssemblingWatcherScanEvidence
from app.market_contracts.adapters.binance_rest_gate import (
    BinanceRestGate,
    process_binance_rest_gate,
)
from app.market_contracts.adapters.binance_usdm import (
    BINANCE_REST_SETTLEMENT_GRACE,
    BinanceUsdmPerpetualSource,
)
from app.market_contracts.adapters.factory import (
    perpetual_source_is_replay,
    resolve_perpetual_evidence_source,
)
from app.market_contracts.adapters.failover import FailoverPerpetualSource
from app.market_contracts.catalog import catalog_for_symbols, instrument_for_source
from app.market_contracts.contract_discovery import fetch_binance_usdm_exchange_info
from app.market_contracts.enums import VenueId
from app.market_contracts.errors import (
    ContractUnavailableError,
    EvidenceSourceSwitchRequiredError,
    RateLimitedError,
    StaleEvidenceError,
    UpstreamBanError,
    WrongInstrumentError,
    WrongMarketError,
)
from app.market_contracts.first_slice import first_slice_identity
from app.market_contracts.identity import require_instrument
from app.market_contracts.provider_contracts import (
    ContractBook,
    ContractCheck,
    ContractProviderUnreachableError,
    ContractVerdict,
    apply_binance_exchange_info,
    contract_from_bybit_instruments,
    default_contract_book,
    venue_for_evidence_source,
)
from app.market_monitor.factory import build_perpetual_market_monitor
from app.market_monitor.types import SymbolMonitorSnapshot
from app.market_monitor.watcher_port import MarketMonitorWatcherPort
from app.persistence.setup_lifetime import SqlAlchemySetupLifetimeStore
from app.schemas.common import Timeframe
from app.watcher.ports import WatcherStore

logger = structlog.get_logger("watcher_market")


@dataclass(frozen=True)
class MarketProbeResult:
    symbol: str
    provider: str
    freshness: str
    observed_at: datetime


class WatchlistContractDiscovery:
    """Bounded cache with retry after TTL, separate from market acquisition."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = monotonic,
        rest_gate: BinanceRestGate | None = None,
    ) -> None:
        self.settings = settings
        self.transport = transport
        self.clock = clock
        self._gate = rest_gate
        self.book = ContractBook(())
        self.verdicts: dict[tuple[str, VenueId], ContractVerdict] = {}
        self._cache: OrderedDict[tuple[str, VenueId], tuple[float, ContractVerdict]] = OrderedDict()
        self._binance: tuple[float, dict | None] | None = None
        # Symbols this process has seen listed on Binance USD-M.
        self._binance_seen: set[str] = set()

    def binance_listing_known(self, symbol: str) -> bool:
        """A Binance USD-M listing on record for this symbol.

        Either this process verified it against exchangeInfo, or it is one of the
        rows of the in-repo catalog (``default_contract_book``, AT-ADR-077). A
        symbol in neither has never been proven on the primary venue, so an
        unreachable Binance is not a reason to read it from the secondary.
        """

        token = symbol.strip().upper()
        return token in self._binance_seen or default_contract_book().supports(
            token, VenueId.BINANCE
        )

    def __call__(self, book: ContractBook, symbols: Sequence[str]) -> ContractBook:
        if perpetual_source_is_replay(self.settings):
            self.book = default_contract_book()
            self.verdicts = {}
            return self.book
        venues = [venue_for_evidence_source(self.settings.perpetual_evidence_source)]
        if (
            self.settings.perpetual_evidence_secondary_source == "bybit_usdt_perpetual"
            and VenueId.BYBIT not in venues
        ):
            venues.append(VenueId.BYBIT)
        now = self.clock()
        result = ContractBook(())
        verdicts = {}
        with httpx.Client(
            transport=self.transport,
            timeout=self.settings.perpetual_evidence_timeout_seconds,
            follow_redirects=False,
        ) as http:
            for symbol in symbols[:5]:
                for venue in venues:
                    key = (symbol, venue)
                    cached = self._cache.get(key)
                    if cached is not None and 0 <= now - cached[0] < 60:
                        verdict = cached[1]
                    else:
                        verdict = self._fetch(http, symbol, venue, now)
                        self._cache[key] = (now, verdict)
                    self._cache.move_to_end(key)
                    while len(self._cache) > 10:
                        self._cache.popitem(last=False)
                    verdicts[key] = verdict
                    if venue is VenueId.BINANCE and verdict.state is ContractCheck.VERIFIED:
                        self._binance_seen.add(symbol.strip().upper())
                    if verdict.contract is not None and verdict.state is ContractCheck.VERIFIED:
                        result = result.with_contract(verdict.contract)
        self.book, self.verdicts = result, verdicts
        return result

    def _fetch(
        self, http: httpx.Client, symbol: str, venue: VenueId, now: float
    ) -> ContractVerdict:
        try:
            if venue is VenueId.BINANCE:
                gate = self._rest_gate()
                if gate is not None and gate.remaining() is not None:
                    # A call during a 418/429 window extends the ban. Keep the
                    # last listing; evidence reads stay blocked by the gate.
                    payload = None if self._binance is None else self._binance[1]
                elif self._binance is None or not 0 <= now - self._binance[0] < 60:
                    try:
                        payload = fetch_binance_usdm_exchange_info(client=http, rest_gate=gate)
                    except ContractProviderUnreachableError:
                        payload = None
                    self._binance = (now, payload)
                    payload = self._binance[1]
                else:
                    payload = self._binance[1]
                if payload is None:
                    raise ContractProviderUnreachableError("provider_unreachable")
                _, verdicts = apply_binance_exchange_info(ContractBook(()), payload, [symbol])
                return verdicts[0]
            response = http.get(
                "https://api.bybit.com/v5/market/instruments-info",
                params={"category": "linear", "symbol": symbol},
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or payload.get("retCode") != 0:
                raise ContractProviderUnreachableError("provider_unreachable")
            contract = contract_from_bybit_instruments(payload, requested_symbol=symbol)
            return ContractVerdict(symbol, venue, ContractCheck.VERIFIED, "verified", contract)
        except (WrongInstrumentError, WrongMarketError):
            return ContractVerdict(symbol, venue, ContractCheck.UNSUPPORTED, "unsupported_contract")
        except (httpx.HTTPError, ValueError, ContractProviderUnreachableError):
            return ContractVerdict(symbol, venue, ContractCheck.UNREACHABLE, "provider_unreachable")

    def _rest_gate(self) -> BinanceRestGate | None:
        """Real network discovery shares the process Binance gate; injected transports opt in."""

        if self._gate is not None:
            return self._gate
        return process_binance_rest_gate() if self.transport is None else None

    def require(self, symbol: str, venue: VenueId) -> None:
        if perpetual_source_is_replay(self.settings):
            if symbol != "BTCUSDT":
                raise ContractUnavailableError("replay_symbol_unavailable")
            return
        verdict = self.verdicts.get((symbol, venue))
        if verdict is None:
            raise ContractUnavailableError("awaiting_contract_check")
        if verdict.state is not ContractCheck.VERIFIED or not self.book.supports(symbol, venue):
            raise ContractUnavailableError(verdict.reason)


class _EligibleSource:
    """Recheck the selected venue before every acquisition, including failover."""

    def __init__(
        self, source: object, check: Callable[[], None], on_read: Callable[[], None]
    ) -> None:
        self.source, self.check, self.on_read = source, check, on_read

    def __getattr__(self, name: str):
        value = getattr(self.source, name)
        if name == "reduce_ordered_trades":

            def guarded(**kwargs):
                self.check()
                return value(**kwargs)

            return guarded
        return value

    def fetch_closed_ohlcv(self, **kwargs):
        self.check()
        result = self.source.fetch_closed_ohlcv(**kwargs)
        self.on_read()
        return result

    def fetch_ordered_trades(self, **kwargs):
        self.check()
        return self.source.fetch_ordered_trades(**kwargs)


def _active_rest_source(source: object) -> object:
    """Return the adapter a probe will read, under the eligibility wrapper.

    ``_EligibleSource.__getattr__`` raises for names the inner adapter lacks, so
    ``getattr(source, "active_source", source)`` cannot see through it.
    """

    current = source
    if isinstance(current, FailoverPerpetualSource):
        current = current.active_source
    if isinstance(current, _EligibleSource):
        current = current.source
    return current


def _wait_past_configured_boundary(
    evaluated_at: datetime,
    delay: timedelta,
    *,
    now: Callable[[], datetime] | None = None,
    sleeper: Callable[[float], None] | None = None,
) -> bool:
    """Pause until ``evaluated_at`` is at least ``delay`` past the last M15 close."""

    pause = sleeper or sleep
    close = evaluated_at.replace(second=0, microsecond=0) - timedelta(
        minutes=evaluated_at.minute % 15
    )
    remaining = (close + delay) - evaluated_at
    if remaining <= timedelta(0) or remaining > delay + timedelta(minutes=15):
        return False
    pause(remaining.total_seconds())
    return True


# The single worker loop also runs exit monitoring, so it never sleeps longer
# than this for Binance settlement. The rest of the 60 s admission window is
# "not yet due": scans stay on the previous bar and the next poll retries.
BINANCE_SETTLEMENT_MAX_SLEEP = timedelta(seconds=5)


def _binance_settling(evaluated_at: datetime) -> bool:
    """True while the newest M15 close is inside Binance's admission window."""

    since_close = timedelta(minutes=evaluated_at.minute % 15, seconds=evaluated_at.second)
    since_close += timedelta(microseconds=evaluated_at.microsecond)
    return since_close < BINANCE_REST_SETTLEMENT_GRACE


def _wait_for_binance_rest_settlement(
    evaluated_at: datetime,
    *,
    now: Callable[[], datetime] | None = None,
    sleeper: Callable[[float], None] | None = None,
) -> bool:
    """Pause through the last few seconds of Binance's post-close admission window.

    The adapter rejects a candle whose close is still inside that window. Only
    the final ``BINANCE_SETTLEMENT_MAX_SLEEP`` is slept; earlier in the window
    this returns at once and the caller treats the new bar as not yet due.
    ``now`` and ``sleeper`` default to the wall clock and ``time.sleep``.
    """

    clock = now or (lambda: datetime.now(UTC))
    pause = sleeper or sleep
    close = evaluated_at.replace(second=0, microsecond=0) - timedelta(
        minutes=evaluated_at.minute % 15
    )
    remaining = (close + BINANCE_REST_SETTLEMENT_GRACE) - clock()
    if remaining <= timedelta(0) or remaining > BINANCE_SETTLEMENT_MAX_SLEEP:
        return False
    pause(remaining.total_seconds())
    return True


class SymbolMarketFactory:
    """At most five independent sources/monitors; no tenant data is cached here."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], datetime] | None = None,
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        self.settings = settings
        self.transport = transport
        self._clock = clock
        self._sleeper = sleeper
        self.discovery = WatchlistContractDiscovery(settings, transport=transport)
        self._entries: OrderedDict[str, tuple] = OrderedDict()
        self._replay = perpetual_source_is_replay(settings)
        self._reads: dict[str, int] = {}
        self._assembler_contract_book: ContractBook | None = None
        # Best-effort publisher so the API reads monitor state instead of ticking.
        self.snapshot_sink: Callable[[SymbolMonitorSnapshot], None] | None = None

    def retain(self, symbols: Sequence[str]) -> None:
        for symbol in list(self._entries):
            if symbol not in symbols:
                self._dispose(self._entries.pop(symbol))
                self._reads.pop(symbol, None)

    def provider_for(self, symbol: str) -> str | None:
        entry = self._entries.get(symbol)
        return None if entry is None else entry[0].name

    def read_count(self, symbol: str) -> int:
        return self._reads.get(symbol, 0)

    def _read(self, symbol: str) -> None:
        self._reads[symbol] = self.read_count(symbol) + 1

    @staticmethod
    def _dispose(entry: tuple) -> None:
        # A symbol dropped while on Bybit must stop counting as "on the backup"
        # at once, not when the wrapper is garbage-collected.
        untrack = getattr(entry[0], "untrack_failover", None)
        if callable(untrack):
            untrack()
        for source in entry[3]:
            close = getattr(source, "close", None)
            if callable(close):
                close()

    def _has_bybit_secondary(self) -> bool:
        return self.settings.perpetual_evidence_secondary_source == "bybit_usdt_perpetual"

    def _require_listed(self, symbol: str, venue: VenueId) -> None:
        """The primary listing, or the verified Bybit listing while the primary is unreachable.

        A Binance ban or standby that starts before the first listing read leaves
        Binance "provider_unreachable" for the whole pause. With the Bybit secondary
        configured that must not stop the symbol: each read still rechecks its own venue.
        """

        try:
            self.discovery.require(symbol, venue)
        except ContractUnavailableError as exc:
            if (
                exc.reason != "provider_unreachable"
                or venue is VenueId.BYBIT
                or not self._may_fail_over(symbol)
            ):
                raise
            self.discovery.require(symbol, VenueId.BYBIT)

    def _binance_paused(self) -> tuple[str, float] | None:
        gate = self.discovery._rest_gate()
        return None if gate is None else gate.remaining()

    def _may_fail_over(self, symbol: str) -> bool:
        """Whether an unreachable Binance listing may be answered by the Bybit secondary.

        Only for a symbol with a Binance listing on record, and only while the
        Binance REST gate is closed or the symbol's source is already on Bybit
        (the listing cache can lag the reopened gate by a minute). A symbol never
        verified on Binance stays a refusal.
        """

        if not self._has_bybit_secondary() or not self.discovery.binance_listing_known(symbol):
            return False
        entry = self._entries.get(symbol)
        on_secondary = entry is not None and bool(getattr(entry[0], "using_secondary", False))
        return on_secondary or self._binance_paused() is not None

    def failover_covers(self, symbol: str) -> bool:
        """True when a scan of ``symbol`` may go ahead although Binance is unreachable."""

        if not self._may_fail_over(symbol):
            return False
        try:
            self.discovery.require(symbol, VenueId.BYBIT)
        except ContractUnavailableError:
            return False
        return True

    def _primary_listed(self, symbol: str) -> bool:
        listed = self.discovery.verdicts.get((symbol, VenueId.BINANCE))
        return listed is not None and listed.state is ContractCheck.VERIFIED

    def _same_bar_on_both_venues(self) -> bool:
        """False inside Binance's post-close admission window.

        There Binance still evaluates the previous bar while Bybit already admits
        the new one. A rerun on Bybit would evaluate the new bar under the previous
        bar's idempotency key, and the next poll would evaluate it again under its own.
        """

        now = self._clock() if self._clock is not None else datetime.now(UTC)
        return not _binance_settling(now)

    def _require_primary_listing(self, symbol: str) -> None:
        """Binance eligibility before a primary read.

        While the Binance REST gate is closed (418 ban, 429 pause, startup standby)
        an unreachable listing is that same pause, so it is raised as the pause.
        The failover wrapper then switches the whole source to Bybit. Any other
        refusal (unsupported or unverified contract) stays a refusal.
        """

        try:
            self.discovery.require(symbol, VenueId.BINANCE)
        except ContractUnavailableError as exc:
            closed = self._binance_paused()
            if (
                exc.reason != "provider_unreachable"
                or closed is None
                or not self.discovery.binance_listing_known(symbol)
            ):
                raise
            kind, left = closed
            error = UpstreamBanError if kind == "ban" else RateLimitedError
            raise error(
                "Binance USD-M REST is paused for this process.", retry_after_seconds=left
            ) from exc

    def composition(self, symbol: str) -> tuple:
        venue = venue_for_evidence_source(self.settings.perpetual_evidence_source)
        self._require_listed(symbol, venue)
        entry = self._entries.get(symbol)
        if entry is not None:
            self._entries.move_to_end(symbol)
            return entry
        catalog = catalog_for_symbols([symbol], venue=venue)
        source = resolve_perpetual_evidence_source(
            self.settings, catalog=catalog, symbol=symbol, transport=self.transport, shared=True
        )
        if isinstance(source, FailoverPerpetualSource):
            raw = [source._primary, source._secondary]
            source._primary = _EligibleSource(
                raw[0],
                lambda: self._require_primary_listing(symbol),
                lambda: self._read(symbol),
            )
            source._secondary = _EligibleSource(
                raw[1],
                lambda: self.discovery.require(symbol, VenueId.BYBIT),
                lambda: self._read(symbol),
            )
            source.primary_ready = lambda: self._primary_listed(symbol)
            source.track_failover()
        else:
            raw = [source]
            source = _EligibleSource(
                source, lambda: self.discovery.require(symbol, venue), lambda: self._read(symbol)
            )
        monitor = build_perpetual_market_monitor(self.settings, source=source, catalog=catalog)
        entry = (source, catalog, monitor, raw)
        self._entries[symbol] = entry
        while len(self._entries) > 5:
            old_symbol, old_entry = self._entries.popitem(last=False)
            self._dispose(old_entry)
            self._reads.pop(old_symbol, None)
        return entry

    def _contract_book_for_assembler(self) -> ContractBook:
        # Prefer the latest non-empty discovery book; the first one may predate a
        # listing. An empty refresh keeps the last good book (or the verified defaults).
        book = self.discovery.book
        if book.contracts:
            self._assembler_contract_book = book
        elif self._assembler_contract_book is None:
            self._assembler_contract_book = default_contract_book()
        return self._assembler_contract_book

    def __call__(self, session: Session | None, store: WatcherStore, symbol: str):
        source, catalog, monitor, _ = self.composition(symbol)
        if isinstance(source, FailoverPerpetualSource) and source.using_secondary:
            # Scopes without a monitor tick (projected ones) would stay on Bybit
            # for good. Ask before this scan reads anything; the monitor follows.
            # ``primary_ready`` holds it back until Binance lists the symbol again.
            source.try_recover_primary()
        lifetime = (
            SqlAlchemySetupLifetimeStore(session) if session is not None else SetupLifetimeStore()
        )
        return AssemblingWatcherScanEvidence(
            FirstSliceEvidenceAssembler(
                source,
                replay=self._replay,
                catalog=catalog,
                lifetime=lifetime,
                contract_book=self._contract_book_for_assembler(),
            ),
            session=session,
            watcher_store=store,
            symbol=symbol,
            monitor=MarketMonitorWatcherPort(monitor),
            market_projection=self.settings.watcher_apply_strategies_to_watchlist,
            rerun_after_switch=self._same_bar_on_both_venues,
        )

    def poll_monitor(self, symbol: str) -> None:
        """Keep the live stream current even when the bar's evaluation is replayed."""

        if not self._replay:
            _, _, monitor, _ = self.composition(symbol)
            snapshot = monitor.snapshot(symbol)
            sink = self.snapshot_sink
            if sink is not None:
                try:
                    sink(snapshot)
                except Exception:
                    logger.warning(
                        "market_monitor_snapshot_sink_failed", symbol=symbol, exc_info=True
                    )

    def ensure_bar_close_ready(self, symbol: str) -> bool:
        """Block until the just-closed M15 bar may be evaluated. Never admits forming rows."""

        if self._replay:
            return False
        now = self._clock() if self._clock is not None else datetime.now(UTC)
        slept = False
        configured = timedelta(seconds=float(self.settings.watcher_paper_bar_close_delay_seconds))
        if configured > timedelta(0):
            slept = _wait_past_configured_boundary(
                now, configured, now=self._clock, sleeper=self._sleeper
            )
            now = self._clock() if self._clock is not None else datetime.now(UTC)
        source, _, _, _ = self.composition(symbol)
        if isinstance(_active_rest_source(source), BinanceUsdmPerpetualSource) and (
            _wait_for_binance_rest_settlement(now, now=self._clock, sleeper=self._sleeper)
        ):
            slept = True
        return slept

    def bar_close_settle_delay(
        self, symbol: str, timeframe: Timeframe = Timeframe.M15
    ) -> timedelta:
        """How long after a close the new bar is due: Binance REST's admission window."""

        if self._replay:
            return timedelta(0)
        source, _, _, _ = self.composition(symbol)
        active = _active_rest_source(source)
        if isinstance(active, BinanceUsdmPerpetualSource):
            return active.settlement_grace_for(timeframe)
        return timedelta(0)

    def probe(self, symbol: str) -> MarketProbeResult:
        if self._replay:
            raise ContractUnavailableError("live_probe_unavailable_in_replay")
        source, catalog, _, _ = self.composition(symbol)
        # Two final M15 bars (provider request bounded to four rows). Never a
        # current-price quote, full trade/CVD window, strategy or candidate.
        now = self._clock() if self._clock is not None else datetime.now(UTC)
        # Binance withholds the just-closed candle for its admission window. Bybit
        # and the other adapters admit that candle immediately, so they must not
        # sleep. Inside the window the probe checks the previous, settled close.
        if isinstance(_active_rest_source(source), BinanceUsdmPerpetualSource):
            if _wait_for_binance_rest_settlement(now, now=self._clock, sleeper=self._sleeper):
                now = self._clock() if self._clock is not None else datetime.now(UTC)
            if _binance_settling(now):
                now -= BINANCE_REST_SETTLEMENT_GRACE
        for attempt in range(2):
            instrument = instrument_for_source(source, catalog, symbol)
            self.discovery.require(symbol, instrument.venue)
            identity = first_slice_identity(
                timeframe=Timeframe.M15, replay=False, is_live=True, instrument=instrument
            )
            try:
                series = source.fetch_closed_ohlcv(
                    identity=identity,
                    instrument=instrument,
                    timeframe=Timeframe.M15,
                    min_final_bars=2,
                    evaluated_at=now,
                    use_public_kline_cache=False,
                )
            except EvidenceSourceSwitchRequiredError:
                if attempt:
                    raise
                continue
            require_instrument(series.identity, instrument)
            latest = max(bar.interval_end for bar in series.bars)
            expected = now.replace(second=0, microsecond=0) - timedelta(minutes=now.minute % 15)
            if latest != expected:
                raise StaleEvidenceError("Probe did not return the latest fully closed candle.")
            return MarketProbeResult(
                symbol, series.identity.source.provider_name, "fresh_closed_candle", now
            )
        raise ContractUnavailableError("provider_unreachable")

    def release_symbol_history(self, symbol: str) -> None:
        entry = self._entries.get(symbol)
        if entry is None:
            return
        for source in entry[3]:
            release = getattr(source, "release_symbol_history", None)
            if callable(release):
                release(symbol)

    def memory_counts(self) -> dict[str, int]:
        """Cardinalities only, sampled by the owning Watcher thread after cleanup."""

        counts = dict.fromkeys(
            (
                "market_compositions",
                "monitor_trades",
                "monitor_ohlcv_bars",
                "raw_cache_entries",
                "raw_cache_rows",
                "reduced_cache_entries",
                "cache_locks",
                "bybit_lineages",
                "bybit_proven_prints",
                "bybit_ranks",
            ),
            0,
        )
        counts["market_compositions"] = len(self._entries)
        seen_caches: set[int] = set()
        for _, _, monitor, sources in self._entries.values():
            for runtime in monitor._runtimes.values():
                counts["monitor_trades"] += len(runtime._assembler._ordered)
                for series in (runtime._series_15m, runtime._series_4h):
                    counts["monitor_ohlcv_bars"] += len(series.bars) if series else 0
            for source in sources:
                for attr in ("_trade_cache", "_reduced_cache"):
                    cache = getattr(source, attr, None)
                    if cache is None or id(cache) in seen_caches:
                        continue
                    seen_caches.add(id(cache))
                    with cache._guard:
                        if attr == "_trade_cache":
                            counts["raw_cache_entries"] += len(cache._entries)
                            counts["raw_cache_rows"] += sum(
                                len(entry.rows) for entry in cache._entries.values()
                            )
                            counts["cache_locks"] += len(cache._locks)
                        else:
                            counts["reduced_cache_entries"] += len(cache._entries)
                lineages = getattr(source, "_lineages", {})
                counts["bybit_lineages"] += len(lineages)
                counts["bybit_proven_prints"] += sum(len(p.proven) for p in lineages.values())
                counts["bybit_ranks"] += len(getattr(source, "_rank_by_exec", {}))
        return counts

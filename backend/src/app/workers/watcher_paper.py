"""Continuous paper-only Watcher runtime.

Approved compiled strategy → read-only market evidence → WatcherOrchestrator
scan → evaluate_canonical_strategy → Candidate only on CONFIRMED_SETUP.

A confirmed Candidate may continue through the existing paper authorities to
an internal paper fill or the separately armed governed BloFin demo entry.
Real trading stays disabled. Local paper monitoring stays opt-in. Staging scans
only after the paper-activation preflight clears; existing demo effects retain
read reconciliation during scanning refusal. Production stays dark. Candidate
persistence still requires persisted approved compiled authority.
"""

from __future__ import annotations

import signal
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from math import ceil
from types import FrameType
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import structlog
from sqlalchemy.orm import Session, sessionmaker

from app.candidate_alerts.nested import NestedAlertSummary
from app.candidate_alerts.sfp import SfpAlertSummary
from app.core.config import Environment, ExecutionMode, Settings
from app.core.shutdown import ShutdownRequestedError, interruptible_reads
from app.guardrails.redaction import redact_text
from app.market_contracts.enums import VenueId
from app.market_contracts.evidence_diagnostics import DiagnosticReason
from app.market_contracts.provider_contracts import (
    ContractBook,
    ContractProviderUnreachableError,
    ContractVerdict,
    availability_for_symbol,
    default_contract_book,
)
from app.runtime_safety.paper_actions import (
    automated_paper_actions_blocked,
    read_kill_switch_active,
)
from app.schemas.nested_continuation import NESTED_KIND
from app.signal_fusion.lifecycle import CandidateLifecycleService
from app.watcher.contracts import (
    EvaluationMode,
    ScanRequest,
    WatcherPolicyIdentity,
    WatcherPolicyVersion,
    WatcherRuntimeConfig,
    WorkerCycleResult,
    WorkerCycleStatus,
)
from app.watcher.fusion_evaluation import (
    BoundEvaluationClock,
    CandidatePersistenceFence,
    EvaluationOutcomeObserver,
    WatcherDiscussionSnapshot,
    WatcherFusionEvaluationService,
    WatcherScanEvidencePort,
    build_fusion_evaluation_service,
)
from app.watcher.hashing import policy_content_hash
from app.watcher.memory import SideEffectProbe
from app.watcher.orchestrator import WatcherOrchestrator
from app.watcher.paper_metrics import (
    observe_bar_close_wait,
    observe_candidates,
    observe_cycle,
    observe_forming_candle_retry,
    observe_scan,
    set_runtime_active,
)
from app.watcher.ports import Clock, SideEffectPorts, WatcherStore
from app.workers.watcher_paper_targets import (
    FIRST_SLICE_SYMBOL,
    PaperScanTarget,
    list_paper_scan_targets,
    load_watchlist_scan_targets,
    normalize_paper_symbols,
)
from app.workers.watcher_watchlist import (
    FileWatchlistStore,
    MemoryWatchlistStore,
    SymbolHistoryBudget,
    SymbolStatusBook,
    WatchlistConfiguration,
    ordered_watch_symbols,
    release_symbol_history,
)

if TYPE_CHECKING:
    from app.market_monitor.monitor import PerpetualMarketMonitor

logger = structlog.get_logger("workers.watcher_paper")

# Mid-cycle heartbeat: a multi-scope cycle can outlast the 90 s staleness bound
# while every scope still completes. Refresh the heartbeat rows between scopes,
# at most this often, driven only by scope completions on the scan thread (never
# by a background timer, so a loop stuck inside a scope still goes stale).
MID_CYCLE_HEARTBEAT_INTERVAL_SECONDS = 15.0

PaperEvidenceFactory = Callable[[Session | None, WatcherStore, str], WatcherScanEvidencePort]
MONITOR_POLL_FAILURE_SUMMARY_SECONDS = 300.0
# The API marks a row stale after 30 s. Scan cycles on staging run ~47 s, so the
# worker also publishes between scans and during the inter-cycle wait.
MONITOR_PUBLISH_INTERVAL_SECONDS = 10.0
# Floor: bounds upstream request weight per symbol per lease-holding worker.
MONITOR_PUBLISH_INTERVAL_FLOOR_SECONDS = 5.0
# Max latency to notice the runtime's own stop while waiting on a caller's event.
MONITOR_STOP_POLL_SECONDS = 0.25

PaperTargetLoader = Callable[[Session | None], tuple[PaperScanTarget, ...]]
KillSwitchProbe = Callable[[UUID], bool]
ActivationGate = Callable[[], object]
EvaluationObserverFactory = Callable[
    [Session | None, PaperScanTarget], EvaluationOutcomeObserver | None
]


@dataclass(frozen=True, slots=True)
class WatcherPaperScanReport:
    organization_id: UUID
    scan_scope: str
    symbol: str
    status: str
    reason_code: str
    replayed: bool
    published: bool
    candidate_ids: tuple[UUID, ...]
    kill_switch_active: bool
    lease_owner: str | None = None
    health_state: str = "unknown"
    user_id: UUID | None = None
    request_hash: str | None = None
    lineage_id: UUID | None = None
    discussion: WatcherDiscussionSnapshot | None = None
    paper_loop_stage: str = "not_applicable"
    paper_loop_reason: str = ""
    paper_loop_replayed: bool = False
    eligibility_id: UUID | None = None
    eligibility_state: str | None = None
    trade_plan_revision_id: UUID | None = None
    execution_command_id: UUID | None = None
    paper_fill_id: UUID | None = None
    journal_trade_id: UUID | None = None
    journal_status: str | None = None
    nested_alert: NestedAlertSummary | None = None
    nested_strategy: bool = False
    sfp_strategy: bool = False
    sfp_alerts: tuple[SfpAlertSummary, ...] = ()
    market_read_completed: bool = False
    # Observation-only scope of a strategy projected off its authored market.
    market_projection: bool = False
    projection_source: str | None = None

    @property
    def completed_market_scan(self) -> bool:
        """Cached/no-read outcomes are observable cycles, not successful scans."""
        return self.status == "succeeded" and not self.replayed and self.market_read_completed


# A confirmed setup whose continuation raised is retried on the same closed bar
# at most this many times (H4). The plan store is idempotent by candidate scope
# and the governed demo loop commits its dispatch effect before venue IO, so a
# retry resumes the existing plan instead of opening a second one.
CONTINUATION_MAX_RETRIES = 3

_PAPER_LOOP_FIELDS = (
    "paper_loop_stage",
    "paper_loop_reason",
    "paper_loop_replayed",
    "eligibility_id",
    "eligibility_state",
    "trade_plan_revision_id",
    "execution_command_id",
    "paper_fill_id",
    "journal_trade_id",
    "journal_status",
)


@dataclass(frozen=True, slots=True)
class _FrozenEvidence:
    """The evaluated bar's assembly, kept so a replay can resume continuation."""

    assembly: Any
    source: str | None

    def last_assembly(self) -> Any:
        return self.assembly

    def market_source(self) -> str | None:
        return self.source


@dataclass(frozen=True, slots=True)
class _PendingContinuation:
    idempotency_key: str
    report: WatcherPaperScanReport
    evidence: _FrozenEvidence
    retries: int = 0


@dataclass(frozen=True, slots=True)
class WatcherPaperCycleReport:
    reason_code: str
    enabled: bool
    scans: tuple[WatcherPaperScanReport, ...]
    candidates_created: int
    kill_switch_active: bool


@dataclass
class WatcherPaperStatusState:
    enabled: bool
    running: bool = False
    stopping: bool = False
    worker_id: str = "watcher-paper-1"
    symbols: tuple[str, ...] = (FIRST_SLICE_SYMBOL,)
    poll_interval_seconds: float = 15.0
    max_scopes_per_cycle: int = 20
    last_cycle_at: datetime | None = None
    last_reason_code: str = "idle"
    cycles_completed: int = 0
    scans_succeeded: int = 0
    scans_failed: int = 0
    scans_skipped: int = 0
    scans_blocked: int = 0
    candidates_created: int = 0
    kill_switch_active: bool = False
    last_scans: tuple[WatcherPaperScanReport, ...] = field(default_factory=tuple)


_MAX_WATCHER_IDEMPOTENCY_INTERVAL_SECONDS = 7 * 24 * 3600


def last_closed_interval_end(
    moment: datetime,
    *,
    interval_seconds: int = 900,
) -> datetime:
    """UTC end time of the last fully closed bar for ``interval_seconds``.

    Bars are aligned to Unix epoch boundaries (same as idempotency floor).
    ``interval_seconds`` must be positive and at most one week.
    """

    if interval_seconds <= 0 or interval_seconds > _MAX_WATCHER_IDEMPOTENCY_INTERVAL_SECONDS:
        raise ValueError("interval_seconds must be between 1 and one week.")
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    aware = aware.astimezone(UTC)
    epoch = int(aware.timestamp())
    closed_end_epoch = (epoch // interval_seconds) * interval_seconds
    return datetime.fromtimestamp(closed_end_epoch, UTC)


def new_worker_instance_id(configured_id: str) -> str:
    """Unique process identity. Autostart and the dedicated worker never share one."""

    prefix = configured_id.strip()
    if not prefix:
        raise ValueError("watcher worker id is required")
    return f"{prefix[:80]}:{uuid4().hex[:16]}"


def paper_lease_ttl_seconds(settings: Settings) -> int:
    """Floor the lease for several Binance timeouts plus bounded backoff.

    The floor is ``timeout * 4 + max_backoff + 15``, capped at 3600. Callers
    that pass ``lease_ttl_seconds`` explicitly keep that value. The default
    30 second setting is unchanged for non-Binance evidence.
    """

    configured = int(settings.watcher_lease_ttl_seconds)
    if settings.perpetual_evidence_source.strip().lower() != "binance_usdm":
        return configured
    timeout = float(settings.perpetual_evidence_timeout_seconds)
    backoff = float(settings.binance_request_max_backoff_seconds)
    floor = int(timeout * 4 + backoff + 15)
    return min(3600, max(configured, floor))


def paper_runtime_enabled(settings: Settings) -> bool:
    """True only for local paper monitoring. Staging uses the activation gate."""

    return (
        bool(settings.watcher_orchestration_enabled)
        and settings.environment is Environment.LOCAL
        and settings.execution_mode is ExecutionMode.PAPER
        and not settings.enable_real_trading
        and not settings.real_trading_enabled
    )


def resolve_runtime_enabled(
    settings: Settings,
    *,
    enabled: bool | None = None,
    activation_cleared: bool = False,
) -> bool:
    """Local override stays explicit. Staging scans only after preflight clearance."""

    if settings.paper_runtime_environment:
        if not enabled or not activation_cleared:
            return False
        from app.workers.watcher_activation import staging_static_arm_ok

        return staging_static_arm_ok(settings)
    if enabled is not None:
        return enabled
    return paper_runtime_enabled(settings)


def _quote_venue(assembled: object) -> str:
    identity = getattr(assembled, "identity", None)
    venue = getattr(identity, "venue", None)
    return str(getattr(venue, "value", None) or "unspecified")


class WatcherPaperRuntime:
    """Bounded polling worker. One active lease holder per tenant scan scope."""

    def __init__(
        self,
        *,
        store: WatcherStore,
        lifecycle: CandidateLifecycleService,
        clock: Clock,
        enabled: bool,
        worker_id: str = "watcher-paper-1",
        symbols: Sequence[str] = (FIRST_SLICE_SYMBOL,),
        poll_interval_seconds: float = 15.0,
        max_scopes_per_cycle: int = 20,
        lease_ttl_seconds: int = 30,
        monitor_publish_interval_seconds: float = MONITOR_PUBLISH_INTERVAL_SECONDS,
        heartbeat_stale_after_seconds: int = 90,
        session_factory: sessionmaker[Session] | None = None,
        evidence_factory: PaperEvidenceFactory | None = None,
        target_loader: PaperTargetLoader | None = None,
        kill_switch_probe: KillSwitchProbe | None = None,
        persistence_fence: CandidatePersistenceFence | None = None,
        side_effects: SideEffectPorts | None = None,
        settings: Settings | None = None,
        evaluation_clock: BoundEvaluationClock | None = None,
        scan_notification_hook: Callable[[WatcherPaperScanReport], None] | None = None,
        evaluation_observer_factory: EvaluationObserverFactory | None = None,
        activation_gate: ActivationGate | None = None,
        canonical_runtime: object | None = None,
        watchlist_mode: bool = False,
        watchlist: WatchlistConfiguration | None = None,
        watchlist_store: FileWatchlistStore | MemoryWatchlistStore | None = None,
        symbol_status: SymbolStatusBook | None = None,
        history_source: object | None = None,
        contract_book: ContractBook | None = None,
        contract_discoverer: Callable[[ContractBook, Sequence[str]], ContractBook] | None = None,
        symbol_probe: Callable[[str], object] | None = None,
        tenant_watchlists: bool = False,
    ) -> None:
        self._store = store
        self._lifecycle = lifecycle
        self._clock = clock
        self._enabled = enabled
        self._worker_id = worker_id
        self._watchlist_mode = watchlist_mode
        self._tenant_watchlists = tenant_watchlists
        self._organization_id: UUID | None = None
        self._organization_cursor: UUID | None = None
        self._probes_completed = 0
        # UTC day of this cycle's last demo equity-stop check (see _run_cycle).
        self._demo_equity_day: date | None = None
        self._assignment_observations: dict[str, list[dict[str, Any]]] = {}
        self._approach_cooldowns: dict[UUID, dict[UUID, datetime]] = {}
        self._assignment_configured = False
        self._assignment_managed_symbols: set[str] = set()
        self._watchlist = watchlist
        self._watchlist_store = watchlist_store
        self._symbol_status = symbol_status if symbol_status is not None else SymbolStatusBook()
        self._history = SymbolHistoryBudget()
        self._history_source = history_source
        self._contract_book = (
            contract_book if contract_book is not None else default_contract_book()
        )
        self._contract_verdicts: dict[tuple[str, VenueId], ContractVerdict] = {}
        self._contract_discoverer = contract_discoverer
        self._symbol_probe = symbol_probe
        self._symbols = (
            ordered_watch_symbols(symbols) if watchlist_mode else normalize_paper_symbols(symbols)
        )
        self._poll_interval_seconds = poll_interval_seconds
        self._max_scopes_per_cycle = max_scopes_per_cycle
        self._lease_ttl_seconds = lease_ttl_seconds
        self._heartbeat_stale_after_seconds = heartbeat_stale_after_seconds
        self._mid_cycle_heartbeat_at: datetime | None = None
        self._session_factory = session_factory
        self._evidence_factory = evidence_factory
        self._monitor_publish_unavailable_logged = False
        self._monitor_poll_failures: dict[str, list[float]] = {}
        # Monitor snapshot cadence, independent of the (much longer) scan cycle.
        self._monitor_publish_interval = max(
            MONITOR_PUBLISH_INTERVAL_FLOOR_SECONDS, float(monitor_publish_interval_seconds)
        )
        # symbol -> {(organization_id, scan_scope): monotonic time its lease was last seen}
        self._monitor_targets: dict[str, dict[tuple[UUID, str], float]] = {}
        self._monitor_last_poll: dict[str, float] = {}
        self._target_loader = target_loader
        self._kill_switch_probe = kill_switch_probe
        self._persistence_fence = persistence_fence
        self._side_effects = side_effects if side_effects is not None else SideEffectProbe()
        self._settings = settings
        self._eval_clock = _shared_evaluation_clock(lifecycle, evaluation_clock)
        self._scan_notification_hook = scan_notification_hook
        self._activation_gate = activation_gate
        self._canonical_runtime = canonical_runtime
        self._observer_factory = (
            self._evaluation_observer
            if evaluation_observer_factory is None
            else evaluation_observer_factory
        )
        if self._eval_clock is not getattr(lifecycle, "_clock", None):
            repository = getattr(lifecycle, "_repository", None)
            if repository is not None:
                self._lifecycle = CandidateLifecycleService(
                    repository=repository, clock=self._eval_clock
                )
        self._stop = threading.Event()
        self._market_source = ""
        self._freshness_seconds: float | None = None
        self._gate_refusals = 0
        self._thread: threading.Thread | None = None
        self._status_lock = threading.Lock()
        self._held_fencing_tokens: OrderedDict[str, int] = OrderedDict()
        self._pending_continuations: OrderedDict[str, _PendingContinuation] = OrderedDict()
        self._cycle_lock = threading.Lock()
        self._leases_released = False
        self._fence_organizations: dict[str, UUID] = {}
        self._fence_capacity = max_scopes_per_cycle * (
            ceil(lease_ttl_seconds / max(1, poll_interval_seconds)) + 2
        )
        self._status = WatcherPaperStatusState(
            enabled=enabled,
            worker_id=worker_id,
            symbols=self._symbols,
            poll_interval_seconds=poll_interval_seconds,
            max_scopes_per_cycle=max_scopes_per_cycle,
        )

    @property
    def store(self) -> WatcherStore:
        return self._store

    @property
    def side_effects(self) -> SideEffectPorts:
        return self._side_effects

    @property
    def history(self) -> SymbolHistoryBudget:
        return self._history

    @property
    def symbol_status(self) -> SymbolStatusBook:
        return self._symbol_status

    def snapshot(self) -> WatcherPaperStatusState:
        with self._status_lock:
            current = self._status
            return WatcherPaperStatusState(
                enabled=current.enabled,
                running=current.running,
                stopping=current.stopping,
                worker_id=current.worker_id,
                symbols=current.symbols,
                poll_interval_seconds=current.poll_interval_seconds,
                max_scopes_per_cycle=current.max_scopes_per_cycle,
                last_cycle_at=current.last_cycle_at,
                last_reason_code=current.last_reason_code,
                cycles_completed=current.cycles_completed,
                scans_succeeded=current.scans_succeeded,
                scans_failed=current.scans_failed,
                scans_skipped=current.scans_skipped,
                scans_blocked=current.scans_blocked,
                candidates_created=current.candidates_created,
                kill_switch_active=current.kill_switch_active,
                last_scans=current.last_scans,
            )

    def note_market_observation(self, *, source: str, freshness_seconds: float | None) -> None:
        """Remember the latest provider probe. This does not mint a Candidate."""

        self._market_source = source
        self._freshness_seconds = freshness_seconds

    def stop(self) -> None:
        self._stop.set()
        with self._status_lock:
            self._status.stopping = True
            self._status.running = False
        set_runtime_active(False)
        logger.info("watcher_paper_runtime_stop", worker_id=self._worker_id)

    def release_held_leases(self) -> int:
        """Expire leases this worker still holds so a successor claims at once.

        Call only after the scan loop has stopped. Each release is fenced on this
        worker's owner_id and the fencing token it was granted, so a lease that
        was already taken over is never touched. Errors are logged and skipped:
        the lease then simply expires on its TTL. No trading path runs.
        """

        self._stop.set()
        # Refuse later cycles even if the release below is skipped.
        self._leases_released = True
        # Never release under an in-flight cycle: it could re-claim afterwards.
        if not self._cycle_lock.acquire(timeout=self._release_wait_seconds):
            logger.warning(
                "watcher_paper_lease_release_skipped_cycle_running", worker_id=self._worker_id
            )
            return 0
        try:
            return self._release_held_leases_locked()
        finally:
            self._cycle_lock.release()

    _release_wait_seconds: float = 10.0

    def _release_held_leases_locked(self) -> int:
        released = 0
        for scope, token in list(self._held_fencing_tokens.items()):
            organization_id = self._fence_organizations.get(scope)
            if organization_id is None:
                continue
            try:
                ok = self._store.release_lease(
                    organization_id=organization_id,
                    scan_scope=scope,
                    owner_id=self._worker_id,
                    fencing_token=token,
                    now=self._clock.now(),
                )
            except Exception:
                logger.warning(
                    "watcher_paper_lease_release_failed",
                    worker_id=self._worker_id,
                    scan_scope=scope,
                    exc_info=True,
                )
                continue
            self._held_fencing_tokens.pop(scope, None)
            self._fence_organizations.pop(scope, None)
            if ok:
                released += 1
        self._monitor_targets = {}
        logger.info("watcher_paper_leases_released", worker_id=self._worker_id, released=released)
        return released

    def run_loop(self, *, max_cycles: int | None = None) -> int:
        """Run bounded poll cycles until stopped. Interruptible sleep."""

        cycles = 0
        self._stop.clear()
        with self._status_lock:
            self._status.running = True
            self._status.stopping = False
        set_runtime_active(True)
        logger.info(
            "watcher_paper_runtime_start",
            worker_id=self._worker_id,
            enabled=self._enabled,
            symbols=list(self._symbols),
            poll_interval_seconds=self._poll_interval_seconds,
            paper_only=True,
            real_trading_enabled=False,
        )
        try:
            while not self._stop.is_set():
                try:
                    report = self.run_cycle()
                except Exception:
                    logger.error("watcher_paper_cycle_error", exc_info=True)
                    observe_cycle("failed")
                    report = None
                    # Fail closed: no interim publishing on eligibility we did not confirm.
                    self._monitor_targets = {}
                cycles += 1
                if max_cycles is not None and cycles >= max_cycles:
                    break
                wait = self._poll_interval_seconds if report is None else self._wait_seconds(report)
                self._wait_publishing_monitor(wait)
        finally:
            with self._status_lock:
                self._status.running = False
            set_runtime_active(False)
        return cycles

    def start_background_thread(self) -> threading.Thread:
        if self._thread is not None and self._thread.is_alive():
            return self._thread
        self._stop.clear()
        thread = threading.Thread(
            target=self.run_loop,
            name="watcher-paper-runtime",
            daemon=True,
        )
        thread.start()
        self._thread = thread
        return thread

    def run_forever(self) -> int:
        """Block until SIGINT/SIGTERM. Dedicated process entry."""

        def _handle(_signum: int, _frame: FrameType | None) -> None:
            self.stop()

        signal.signal(signal.SIGINT, _handle)
        signal.signal(signal.SIGTERM, _handle)
        try:
            return self.run_loop()
        finally:
            self.release_held_leases()

    def run_cycle(self) -> WatcherPaperCycleReport:
        with self._cycle_lock:
            if self._leases_released:
                raise RuntimeError("watcher_paper_runtime_released")
            return self._run_cycle_locked()

    def _run_cycle_locked(self) -> WatcherPaperCycleReport:
        if not self._tenant_watchlists:
            return self._run_cycle()
        self._assignment_observations = {}
        self._assignment_configured = False
        self._assignment_managed_symbols = set()
        from sqlalchemy import select

        from app.db.models import Organization
        from app.repositories.watcher_watchlist import WatcherWatchlistRepository

        assert self._session_factory is not None
        # One organization per cycle, round-robin by durable key. Controlled
        # staging acceptance may pin one tenant explicitly; an empty setting
        # preserves the normal scheduler and production behavior.
        scoped_org: UUID | None = None
        if self._settings is not None and self._settings.watcher_paper_organization_id:
            scoped_org = UUID(self._settings.watcher_paper_organization_id)
        with self._session_factory() as session:
            # Only organizations that can produce a scan target take a turn, so
            # demo-seeded or empty tenants do not dilute the cadence (M9).
            query = (
                select(Organization.id)
                # A guest demo sandbox is never scanned, whatever strategies it holds.
                .where(Organization.is_guest_sandbox.is_(False))
                .where(_has_scan_authority(Organization.id))
                .order_by(Organization.id)
                .limit(1)
            )
            if scoped_org is not None:
                org = session.scalar(
                    select(Organization.id).where(
                        Organization.id == scoped_org, Organization.is_guest_sandbox.is_(False)
                    )
                )
            else:
                org = (
                    session.scalar(query.where(Organization.id > self._organization_cursor))
                    if self._organization_cursor
                    else session.scalar(query)
                )
                if org is None:
                    org = session.scalar(query)
            if org is None:
                reason = "organization_scope_unavailable" if scoped_org is not None else "idle"
                report = WatcherPaperCycleReport(
                    reason,
                    False if scoped_org is not None else self._enabled,
                    (),
                    0,
                    False,
                )
                self._organization_id = None
                self._watchlist = None
                self._symbol_status.restore(())
                self._remember_cycle(report)
                return report
            repo = WatcherWatchlistRepository(session)
            self._organization_id = org
            if scoped_org is None:
                self._organization_cursor = org
            self._watchlist = repo.load(org)
            self._symbol_status.restore(repo.previous(org))
        report = self._run_cycle()
        with self._session_factory() as session:
            WatcherWatchlistRepository(session).publish(
                org,
                self._watchlist,
                self._symbol_status.snapshot(),
                observed_at=self._clock.now(),
                runtime=self._tenant_runtime_summary(report),
                assignment_observations=self._assignment_observations,
            )
            session.commit()
        active = {scan.scan_scope for scan in report.scans}
        for scope, organization in list(self._fence_organizations.items()):
            if organization == org and scope not in active:
                self._held_fencing_tokens.pop(scope, None)
                self._fence_organizations.pop(scope, None)
        return report

    def _tenant_runtime_summary(self, report: WatcherPaperCycleReport) -> dict[str, object]:
        """Only this tenant's bounded cycle, never process-global counters/scopes."""
        scans = [s for s in report.scans if s.organization_id == self._organization_id]
        return {
            "enabled": report.enabled,
            "running": self.snapshot().running,
            "worker_id": self._worker_id,
            "last_cycle_at": self._clock.now().isoformat(),
            "last_reason_code": report.reason_code,
            "cycles_completed": 1,
            "scans_succeeded": sum(s.completed_market_scan for s in scans),
            "scans_failed": sum(s.status == "failed" for s in scans),
            "scans_skipped": sum(
                s.status == "skipped" or (s.status == "succeeded" and not s.completed_market_scan)
                for s in scans
            ),
            "scans_blocked": sum(s.status == "blocked" for s in scans),
            "candidates_created": sum(len(s.candidate_ids) for s in scans),
            "scopes": [
                {
                    "scan_scope": s.scan_scope,
                    "symbol": s.symbol,
                    "health_state": s.health_state,
                    "lease_owner": s.lease_owner,
                    "last_reason_code": s.reason_code,
                    "candidate_ids": [str(item) for item in s.candidate_ids],
                    "projection_source": s.projection_source,
                }
                for s in scans
            ],
        }

    def _run_cycle(self) -> WatcherPaperCycleReport:
        self._probes_completed = 0
        # Throttle mid-cycle beats from the start of this cycle.
        self._mid_cycle_heartbeat_at = self._clock.now()
        self._project_watchlist_status()
        self._demo_equity_day = self._clock.now().astimezone(UTC).date()
        self._reconcile_governed_demo_effects()
        refused = self._activation_refusal()
        if refused is not None:
            return refused
        if not self._enabled:
            report = WatcherPaperCycleReport(
                reason_code="watcher_disabled",
                enabled=False,
                scans=(),
                candidates_created=0,
                kill_switch_active=False,
            )
            observe_cycle("watcher_disabled")
            self._remember_cycle(report)
            return report

        session: Session | None = None
        close_session = False
        if self._session_factory is not None:
            session = self._session_factory()
            close_session = True
        try:
            targets = self._load_targets(session)
            scans: list[WatcherPaperScanReport] = []
            any_kill = False
            created = 0
            ordered = (
                self._symbols
                if self._watchlist_mode
                else tuple(dict.fromkeys(t.symbol for t in targets))
            )
            for symbol in ordered:
                if self._stop.is_set():
                    break
                selected = [target for target in targets if target.symbol == symbol]
                read_market = False
                for target in selected:
                    if self._stop.is_set():
                        # Audit M-4: after SIGTERM no further scope is scanned, so
                        # no new entry can start. Trade management (the reconcile
                        # step above, the exit monitor) is not gated by this.
                        logger.info("watcher_paper_cycle_stopped_early", worker_id=self._worker_id)
                        break
                    scan = self._scan_one(session, target)
                    scans.append(scan)
                    created += len(scan.candidate_ids)
                    any_kill = any_kill or scan.kill_switch_active
                    read_market = read_market or scan.market_read_completed
                    self._note_monitor_eligibility(scan)
                    self._refresh_monitor_safely()
                    self._sweep_demo_equity_on_new_utc_day()
                    self._heartbeat_between_scopes()
                if read_market and len(ordered) > 1:
                    # A new-bar read (or a catch-up after a ban/restart) holds
                    # that symbol's aggTrade window. Return it before the next
                    # symbol reads its own, so peaks do not add up (M12).
                    from app.observability.process_memory import release_allocator_memory

                    release_allocator_memory()
                if not selected:
                    self._note_verified_contract_scans(set(), session=session, only_symbol=symbol)
            # Successful evaluations replay until the next 15m bar; the live monitor
            # still needs ticks, and the API reads the persisted rows.
            self._publish_monitor_snapshots(scans)
        finally:
            if close_session and session is not None:
                session.close()

        reason = "completed" if scans or self._probes_completed else "idle"
        report = WatcherPaperCycleReport(
            reason_code=reason,
            enabled=True,
            scans=tuple(scans),
            candidates_created=created,
            kill_switch_active=any_kill,
        )
        observe_cycle(reason)
        observe_candidates(created)
        self._remember_cycle(report)
        from app.observability.process_memory import read_process_memory

        memory = read_process_memory()
        if self._settings is not None and self._settings.paper_worker_memory_diagnostics_enabled:
            counts: dict[str, int] = getattr(self._history_source, "memory_counts", lambda: {})()
            logger.info(
                "watcher_paper_memory_structures",
                cycle=self._status.cycles_completed,
                history_held=int(self._history.held_symbol is not None),
                history_completed=len(self._history.completed),
                fencing_tokens=len(self._held_fencing_tokens),
                last_scan_reports=len(self._status.last_scans),
                last_candidates=sum(len(s.candidate_ids) for s in self._status.last_scans),
                last_evidence_components=sum(
                    len(s.discussion.window.selected_public_observations) if s.discussion else 0
                    for s in self._status.last_scans
                ),
                session_identity_map=len(session.identity_map) if session else 0,
                session_new=len(session.new) if session else 0,
                session_dirty=len(session.dirty) if session else 0,
                **counts,
            )
        # A cycle that only replayed already-evaluated bars says nothing new;
        # keep it at DEBUG so INFO stays readable (L10). paper_worker_health
        # still logs liveness every minute.
        quiet = created == 0 and bool(scans) and all(scan.replayed for scan in scans)
        cycle_log = logger.debug if quiet else logger.info
        cycle_log(
            "watcher_paper_cycle",
            worker_id=self._worker_id,
            scans=len(scans),
            candidates_created=created,
            kill_switch_active=any_kill,
            reason_code=reason,
            rss_bytes=memory.rss_bytes,
            rss_peak_bytes=memory.peak_rss_bytes,
        )
        return report

    def _publish_monitor_snapshots(self, scans: Sequence[WatcherPaperScanReport]) -> None:
        """Tick the live monitor at most once per symbol per cycle.

        Independent of the scope's fusion policy (the API reads the persisted
        rows). Only symbols with a scope whose lease this worker holds and whose
        organization kill switch is off are polled, so standby workers neither
        call the exchange nor write. The upsert is also guarded on evaluated_at.
        """

        poll_monitor = getattr(self._evidence_factory, "poll_monitor", None)
        if not callable(poll_monitor):
            if not self._monitor_publish_unavailable_logged:
                self._monitor_publish_unavailable_logged = True
                logger.warning(
                    "market_monitor_snapshot_publish_unavailable",
                    worker_id=self._worker_id,
                    reason_code="evidence_factory_without_poll_monitor",
                )
            return
        symbols: list[str] = []
        targets: dict[str, dict[tuple[UUID, str], float]] = {}
        observed = time.monotonic()
        for scan in scans:
            # Projected scopes read closed klines only; no monitor (aggTrades) polling.
            if (
                scan.kill_switch_active
                or scan.lease_owner != self._worker_id
                or scan.market_projection
            ):
                continue
            targets.setdefault(scan.symbol, {})[(scan.organization_id, scan.scan_scope)] = observed
            if scan.symbol not in symbols:
                symbols.append(scan.symbol)
        # Interim publishing only follows this cycle's lease/kill-switch view.
        self._monitor_targets = targets
        for symbol in symbols:
            self._poll_monitor_symbol(poll_monitor, symbol)

    def _poll_monitor_symbol(self, poll_monitor: Callable[[str], None], symbol: str) -> None:
        """One monitor tick (one upstream poll) and one throttled row write."""

        self._monitor_last_poll[symbol] = time.monotonic()
        try:
            poll_monitor(symbol)
        except Exception:
            self._note_monitor_poll_failure(symbol)
        else:
            self._note_monitor_poll_success(symbol)

    def _note_monitor_eligibility(self, scan: WatcherPaperScanReport) -> None:
        key = (scan.organization_id, scan.scan_scope)
        if scan.kill_switch_active or scan.lease_owner != self._worker_id or scan.market_projection:
            self._monitor_targets.get(scan.symbol, {}).pop(key, None)
            return
        self._monitor_targets.setdefault(scan.symbol, {})[key] = time.monotonic()

    def _lease_still_held(self, organization_id: UUID, scan_scope: str) -> bool:
        """Re-read the lease so a handover stops interim refreshes promptly."""

        try:
            lease = self._store.get_lease(organization_id, scan_scope)
        except Exception:
            return False
        if lease is None or lease.owner_id != self._worker_id:
            return False
        return lease.expires_at is None or lease.expires_at > self._clock.now()

    def _heartbeat_between_scopes(self) -> None:
        """Refresh heartbeat rows after a scope finished, throttled. Never raises.

        Only a completed scope reaches this point, so the beat proves the scan
        loop is making progress. A loop blocked inside one scope writes nothing
        and still ages into STALE.
        """

        if self._session_factory is None:
            return
        now = self._clock.now()
        last = self._mid_cycle_heartbeat_at
        if last is not None:
            elapsed = (now - last).total_seconds()
            if 0 <= elapsed < MID_CYCLE_HEARTBEAT_INTERVAL_SECONDS:
                return
        self._mid_cycle_heartbeat_at = now
        try:
            self._touch_heartbeat_rows(now)
        except Exception:
            logger.warning(
                "watcher_mid_cycle_heartbeat_failed",
                worker_id=self._worker_id,
                exc_info=True,
            )

    def _touch_heartbeat_rows(self, now: datetime) -> None:
        """Advance heartbeat_at only; every other column keeps its last value."""

        from sqlalchemy import update

        from app.core.disarmed_worker_boot import settings_are_disarmed_paper_worker
        from app.db.runtime_status import ControlledRuntimeStatusRow
        from app.db.worker_runtime_state import WORKER_EFFECTIVE_COMPONENT, WorkerRuntimeStateRow
        from app.persistence.runtime_status import PAPER_WORKER_COMPONENT, WATCHER_COMPONENT

        with self._session_factory() as session, session.begin():
            # Only this Watcher instance's own row.
            session.execute(
                update(ControlledRuntimeStatusRow)
                .where(ControlledRuntimeStatusRow.component == WATCHER_COMPONENT)
                .where(ControlledRuntimeStatusRow.worker_id == self._worker_id)
                .values(heartbeat_at=now)
            )
            if self._settings is None or not settings_are_disarmed_paper_worker(self._settings):
                # The paper-worker row (written under the configured worker id,
                # not this instance id) is otherwise written only around a cycle.
                session.execute(
                    update(ControlledRuntimeStatusRow)
                    .where(ControlledRuntimeStatusRow.component == PAPER_WORKER_COMPONENT)
                    .values(heartbeat_at=now)
                )
            session.execute(
                update(WorkerRuntimeStateRow)
                .where(WorkerRuntimeStateRow.component == WORKER_EFFECTIVE_COMPONENT)
                .values(heartbeat_at=now)
            )

    def _refresh_monitor_safely(self) -> None:
        """Interim refresh never aborts a scan cycle or the worker loop."""

        try:
            self.publish_due_monitor_snapshots()
        except Exception:
            logger.warning(
                "market_monitor_snapshot_interim_publish_failed",
                worker_id=self._worker_id,
                exc_info=True,
            )

    def publish_due_monitor_snapshots(self) -> None:
        """Re-publish monitor snapshots between scan cycles. Read-only market data.

        Only symbols this worker held a lease for within the lease TTL, and only
        while at least one such organization's kill switch is still off (re-read
        now). At most one monitor poll per symbol per call, and only once the
        publish interval elapsed. No evaluation, candidate or order path runs.
        """

        if not self._enabled or not self._monitor_targets:
            return
        poll_monitor = getattr(self._evidence_factory, "poll_monitor", None)
        if not callable(poll_monitor):
            return
        now = time.monotonic()
        # Interim publishes only follow a cycle-end publish by this worker.
        due = [
            symbol
            for symbol in self._monitor_targets
            if symbol in self._monitor_last_poll
            and now - self._monitor_last_poll[symbol] >= self._monitor_publish_interval
        ]
        if not due:
            return
        session: Session | None = None
        if self._session_factory is not None and self._kill_switch_probe is None:
            session = self._session_factory()
        try:
            for symbol in due:
                scopes = self._monitor_targets.get(symbol, {})
                recent = [k for k, seen in scopes.items() if now - seen <= self._lease_ttl_seconds]
                held = [k for k in recent if self._lease_still_held(*k)]
                for key in set(scopes) - set(held):
                    scopes.pop(key, None)
                live = [k for k in held if not self._kill_switch_is_active(session, k[0])]
                if not live:
                    continue
                self._poll_monitor_symbol(poll_monitor, symbol)
        finally:
            if session is not None:
                session.close()

    def _wait_publishing_monitor(self, wait: float) -> None:
        """Interruptible inter-cycle wait that keeps the monitor row fresh."""

        self.wait_publishing_monitor(wait)

    def wait_publishing_monitor(self, wait: float, stop: threading.Event | None = None) -> bool:
        """Wait up to ``wait`` seconds, re-publishing due monitor snapshots.

        Used by ``run_loop`` and by external schedulers (the consolidated paper
        worker supervisor) that drive ``run_cycle`` themselves, so the interim
        refresh runs whichever loop owns the inter-cycle sleep. Returns True
        when ``stop`` (or this runtime's own stop) was set.
        """

        events = [self._stop] if stop is None or stop is self._stop else [self._stop, stop]

        def stopped() -> bool:
            return any(event.is_set() for event in events)

        # With two events, wait on the caller's in short slices so a stop of
        # either one is noticed within MONITOR_STOP_POLL_SECONDS.
        slice_cap = MONITOR_STOP_POLL_SECONDS if len(events) > 1 else self._monitor_publish_interval
        waiter = events[-1]
        start = time.monotonic()
        deadline = start + max(0.0, wait)
        next_refresh = start + self._monitor_publish_interval
        while not stopped():
            now = time.monotonic()
            if now >= deadline:
                return False
            timeout = min(deadline, next_refresh) - now
            if waiter.wait(max(0.0, min(timeout, slice_cap))) or stopped():
                return True
            after = time.monotonic()
            # Same cadence as before: refresh each interval and once at the deadline.
            if after >= next_refresh or after >= deadline:
                self._refresh_monitor_safely()
                next_refresh = time.monotonic() + self._monitor_publish_interval
        return True

    def _note_monitor_poll_failure(self, symbol: str) -> None:
        now = time.monotonic()
        state = self._monitor_poll_failures.get(symbol)
        if state is None:
            self._monitor_poll_failures[symbol] = [now, 0]
            logger.warning(
                "market_monitor_snapshot_poll_failed",
                worker_id=self._worker_id,
                symbol=symbol,
                exc_info=True,
            )
            return
        state[1] += 1
        if now - state[0] >= MONITOR_POLL_FAILURE_SUMMARY_SECONDS:
            logger.warning(
                "market_monitor_snapshot_poll_failing",
                worker_id=self._worker_id,
                symbol=symbol,
                suppressed_failures=state[1],
                error=type(sys.exc_info()[1]).__name__,
            )
            state[0] = now
            state[1] = 0

    def _note_monitor_poll_success(self, symbol: str) -> None:
        if self._monitor_poll_failures.pop(symbol, None) is not None:
            logger.info(
                "market_monitor_snapshot_poll_recovered",
                worker_id=self._worker_id,
                symbol=symbol,
            )

    def _reconcile_governed_demo_effects(self) -> None:
        # Existing exposure still needs actual fill/protection observations when
        # new scanning is refused or the organization kill switch is active.
        if not self._enabled or self._session_factory is None or self._settings is None:
            return
        try:
            reconcile_governed_demo_once(
                self._settings, self._session_factory, self._clock, self._canonical_runtime
            )
        except Exception:
            # Scanning still runs; the next cycle retries the reconcile (audit H-4).
            logger.error("governed_demo_reconcile_cycle_failed", exc_info=True)

    def _sweep_demo_equity_on_new_utc_day(self) -> None:
        """Take the demo equity stop's day snapshot when 00:00 UTC passes mid-cycle.

        The stop is checked once per cycle, in the reconcile at its start. A cycle
        that starts before midnight and ends long after it would otherwise leave
        the new day's first check to the next cycle, past the grace window.
        """

        today = self._clock.now().astimezone(UTC).date()
        if today == self._demo_equity_day:
            return
        self._demo_equity_day = today
        if not self._enabled or self._session_factory is None or self._settings is None:
            return
        try:
            sweep_governed_demo_equity_once(
                self._settings, self._session_factory, self._clock, self._canonical_runtime
            )
        except Exception:
            # The next cycle's reconcile checks again; a late check carries the baseline.
            logger.error("governed_demo_equity_rollover_sweep_failed", exc_info=True)

    def _activation_refusal(self) -> WatcherPaperCycleReport | None:
        gate = self._activation_gate
        if gate is None:
            return None
        try:
            decision = gate()
        except Exception:
            logger.error(
                "watcher_paper_activation_gate_error",
                worker_id=self._worker_id,
                exc_info=True,
            )
            reason = "activation_gate_error"
        else:
            reason_or_none = _gate_refusal_reason(decision)
            if reason_or_none is None:
                return None
            reason = reason_or_none
        report = WatcherPaperCycleReport(
            reason_code=reason,
            enabled=False,
            scans=(),
            candidates_created=0,
            kill_switch_active=False,
        )
        observe_cycle("activation_refused")
        self._remember_cycle(report)
        logger.warning(
            "watcher_paper_activation_rollback",
            worker_id=self._worker_id,
            reason_code=reason,
            paper_only=True,
        )
        return report

    def _load_targets(self, session: Session | None) -> tuple[PaperScanTarget, ...]:
        if self._target_loader is not None:
            targets = self._target_loader(session)
            if self._watchlist_mode:
                targets = tuple(
                    t
                    for t in targets
                    if t.symbol in self._symbols
                    and (
                        self._organization_id is None or t.organization_id == self._organization_id
                    )
                )
            return targets[: self._max_scopes_per_cycle]
        if session is None:
            return ()
        if self._watchlist_mode:
            settings = self._settings
            loaded = load_watchlist_scan_targets(
                session,
                symbols=self._symbols,
                organization_id=self._organization_id,
                limit=self._max_scopes_per_cycle,
                project_timeframes=(
                    tuple(settings.watcher_scan_timeframes)
                    if settings is not None and settings.watcher_apply_strategies_to_watchlist
                    else ()
                ),
            )
            self._assignment_observations = loaded.assignment_observations
            self._assignment_configured = loaded.assignment_configured
            self._assignment_managed_symbols = set(loaded.assignment_managed_symbols)
            return loaded.targets
        return list_paper_scan_targets(
            session,
            symbols=self._symbols,
            limit=self._max_scopes_per_cycle,
        )

    def _scan_one(self, session: Session | None, target: PaperScanTarget) -> WatcherPaperScanReport:
        self._history.acquire(target.symbol)
        try:
            return self._scan_one_isolated(session, target)
        finally:
            self._history.release(target.symbol)
            release_symbol_history(self._history_source, target.symbol)

    def _scan_one_isolated(
        self, session: Session | None, target: PaperScanTarget
    ) -> WatcherPaperScanReport:
        try:
            # Candidate writes lock watcher_worker_leases in their own transaction
            # and commit before the orchestrator heartbeats that same row. Binding
            # this scan session across run_worker holds that lock and deadlocks.
            report = self._scan_target(session, target)
            if session is not None:
                session.commit()
            authority_changed = False
            if target.configuration_revision is not None and session is not None:
                from app.services.watcher_assignment_service import assignment_target_reason

                reason = assignment_target_reason(session, target)
                if reason is not None:
                    authority_changed = True
                    report = replace(report, status="blocked", reason_code=reason, published=False)
            self._record_assignment_scan(target, report)
            if not authority_changed and (
                target.assignment_id is None or report.status != "blocked"
            ):
                self._notify_scan(report)
            return report
        except ShutdownRequestedError:
            if session is not None:
                session.rollback()
            logger.info(
                "watcher_paper_scan_interrupted",
                worker_id=self._worker_id,
                scan_scope=target.scan_scope,
                symbol=target.symbol,
            )
            return WatcherPaperScanReport(
                organization_id=target.organization_id,
                scan_scope=target.scan_scope,
                symbol=target.symbol,
                status="blocked",
                reason_code="shutting_down",
                replayed=False,
                published=False,
                candidate_ids=(),
                kill_switch_active=False,
                user_id=target.user_id,
                nested_strategy=target.fusion_policy_version == NESTED_KIND,
            )
        except Exception:
            if session is not None:
                session.rollback()
            logger.error(
                "watcher_paper_scan_error",
                worker_id=self._worker_id,
                organization_id=str(target.organization_id),
                scan_scope=target.scan_scope,
                symbol=target.symbol,
                exc_info=True,
            )
            observe_scan("failed")
            report = WatcherPaperScanReport(
                organization_id=target.organization_id,
                scan_scope=target.scan_scope,
                symbol=target.symbol,
                status="failed",
                reason_code="evaluation_exception",
                replayed=False,
                published=False,
                candidate_ids=(),
                kill_switch_active=self._kill_switch_is_active(session, target.organization_id),
                user_id=target.user_id,
                nested_strategy=target.fusion_policy_version == NESTED_KIND,
            )
            self._record_assignment_scan(target, report)
            return report

    def _scan_target(
        self, session: Session | None, target: PaperScanTarget
    ) -> WatcherPaperScanReport:
        if target.configuration_revision is not None and session is not None:
            from app.services.watcher_assignment_service import assignment_target_reason

            reason = assignment_target_reason(session, target)
            if reason is not None:
                return WatcherPaperScanReport(
                    organization_id=target.organization_id,
                    scan_scope=target.scan_scope,
                    symbol=target.symbol,
                    status="blocked",
                    reason_code=reason,
                    replayed=False,
                    published=False,
                    candidate_ids=(),
                    kill_switch_active=False,
                    user_id=target.user_id,
                )
        kill_active = self._kill_switch_is_active(session, target.organization_id)
        if automated_paper_actions_blocked(kill_active):
            report = WatcherPaperScanReport(
                organization_id=target.organization_id,
                scan_scope=target.scan_scope,
                symbol=target.symbol,
                status="blocked",
                reason_code="kill_switch_active",
                replayed=False,
                published=False,
                candidate_ids=(),
                kill_switch_active=True,
                user_id=target.user_id,
                nested_strategy=target.fusion_policy_version == NESTED_KIND,
            )
            observe_scan(report.reason_code)
            logger.info(
                "watcher_paper_scan",
                worker_id=self._worker_id,
                organization_id=str(target.organization_id),
                scan_scope=target.scan_scope,
                symbol=target.symbol,
                status=report.status,
                reason_code=report.reason_code,
                kill_switch_active=True,
                paper_only=True,
            )
            return report
        contract_error = self._contract_error(target.symbol) if self._watchlist_mode else None
        if contract_error is not None:
            return WatcherPaperScanReport(
                organization_id=target.organization_id,
                scan_scope=target.scan_scope,
                symbol=target.symbol,
                status="blocked",
                reason_code=contract_error,
                replayed=False,
                published=False,
                candidate_ids=(),
                kill_switch_active=False,
                user_id=target.user_id,
                nested_strategy=target.fusion_policy_version == NESTED_KIND,
            )
        read_count = getattr(self._evidence_factory, "read_count", lambda _symbol: 0)
        reads_before = read_count(target.symbol)
        # Before the key: a bounded wait can make the just-closed bar due.
        with interruptible_reads(self._stop):
            self._wait_for_closed_bar(target.symbol)
        policy = self._materialize_policy(target)
        request = ScanRequest(
            organization_id=target.organization_id,
            principal_id=None,
            scan_scope=target.scan_scope,
            policy_id=policy.identity.policy_id,
            policy_version=policy.version,
            policy_content_hash=policy.content_hash,
            watchlist_item_ids=(policy.identity.watchlist_item_id,),
            timeframe=target.timeframe,
            idempotency_key=self._idempotency_key(target),
        )
        evidence = self._build_evidence(session, target.symbol)
        persistence_fence = self._persistence_fence
        if target.configuration_revision is not None and session is not None:
            from app.services.watcher_assignment_service import AssignmentCandidateFence

            persistence_fence = AssignmentCandidateFence(session, target, persistence_fence)
        evaluator = build_fusion_evaluation_service(
            evidence=evidence,
            lifecycle=self._lifecycle,
            clock=self._eval_clock,
            persistence_fence=persistence_fence,
            outcome_observer=self._observer_factory(session, target),
        )
        orchestrator = WatcherOrchestrator(
            store=self._store,
            evaluator=evaluator,
            clock=self._clock,
            config=WatcherRuntimeConfig(
                enabled=True,
                lease_ttl_seconds=self._lease_ttl_seconds,
                heartbeat_stale_after_seconds=self._heartbeat_stale_after_seconds,
            ),
            side_effects=self._side_effects,
        )
        with interruptible_reads(self._stop):
            result = self._run_worker_with_forming_retry(
                orchestrator,
                request=request,
                target=target,
            )
        if result.fencing_token is not None:
            self._held_fencing_tokens[target.scan_scope] = result.fencing_token
            self._held_fencing_tokens.move_to_end(target.scan_scope)
            self._fence_organizations[target.scan_scope] = target.organization_id
            while len(self._held_fencing_tokens) > self._fence_capacity:
                old_scope, _ = self._held_fencing_tokens.popitem(last=False)
                self._fence_organizations.pop(old_scope, None)
        report = _report_from_cycle(
            target=target,
            result=result,
            kill_switch_active=kill_active,
            evaluator=evaluator,
        )
        from dataclasses import replace

        report = replace(
            report,
            market_read_completed=(
                read_count(target.symbol) > reads_before
                and not watcher_measurement_is_replay(self._settings)
            ),
        )
        # Assignments grant observation authority only. Existing unowned execution
        # paths retain their original approvals and gates. Projected scopes are
        # observation-only too: the approval covers the authored market alone.
        if target.market_projection:
            report = replace(
                report, market_projection=True, projection_source=target.projection_source
            )
        elif target.assignment_id is None:
            if target.configuration_revision is not None and session is not None:
                from app.services.watcher_assignment_service import assignment_target_reason

                reason = assignment_target_reason(session, target)
                if reason is not None:
                    return replace(report, status="blocked", reason_code=reason, published=False)
            report = self._continue_or_resume(
                session, target, report, evidence, idempotency_key=request.idempotency_key
            )
        from app.strategy_brain.assembly import record_paper_link

        nested_alert = record_paper_link(
            session, target=target, report=report, evidence=evidence, now=self._clock.now()
        )
        if nested_alert is not None and target.market_projection:
            nested_alert = nested_alert.model_copy(
                update={"projection_source": target.projection_source or "authored market"}
            )
        report = replace(
            report,
            nested_alert=nested_alert,
            nested_strategy=target.fusion_policy_version == NESTED_KIND,
        )
        from app.strategy_brain.sfp.contracts import SFP_KIND
        from app.strategy_brain.sfp_runtime.notifications import sfp_notification_summaries

        if target.fusion_policy_version == SFP_KIND:
            now = self._clock.now()
            sweep = (
                ()
                if session is None
                else sfp_notification_summaries(
                    session,
                    organization_id=target.organization_id,
                    strategy_version_id=target.strategy_version_id,
                    now=now,
                    symbol=target.symbol,
                    timeframe=target.timeframe,
                )
            )
            approach = () if session is None else self._sfp_approach_alerts(target, evidence, now)
            if session is not None and self._settings is not None:
                self._queue_sfp_spotter(session, target, now, report)
            alerts = sweep + approach
            if target.market_projection:
                source = target.projection_source or "authored market"
                alerts = tuple(
                    alert.model_copy(update={"projection_source": source}) for alert in alerts
                )
            report = replace(
                report,
                sfp_strategy=True,
                sfp_alerts=alerts,
            )
        observe_scan(report.reason_code)
        replay_only = report.replayed and report.paper_loop_stage is None
        scan_log = logger.debug if replay_only else logger.info
        scan_log(
            "watcher_paper_scan",
            worker_id=self._worker_id,
            organization_id=str(target.organization_id),
            scan_scope=target.scan_scope,
            symbol=target.symbol,
            status=report.status,
            reason_code=report.reason_code,
            replayed=report.replayed,
            published=report.published,
            candidates=len(report.candidate_ids),
            kill_switch_active=kill_active,
            mode=EvaluationMode.PERSIST_EVIDENCE.value,
            paper_only=True,
        )
        return report

    def _queue_sfp_spotter(
        self,
        session: Session,
        target: PaperScanTarget,
        now: datetime,
        report: WatcherPaperScanReport,
    ) -> None:
        """Ask the owner to rate each newly confirmed SFP setup. Places no order.

        The message says what this scan's demo continuation did with the setup
        (taking it at the SFP risk, or why not). Runs in a savepoint and never
        raises, so a spotter fault cannot fail the scan.
        """

        from app.services.sfp_spotter import (
            bot_outcome_from_scan,
            queue_spotter_alerts,
            sfp_message_risk_percent,
        )

        assert self._settings is not None
        try:
            with session.begin_nested():
                outcome = bot_outcome_from_scan(
                    stage=report.paper_loop_stage,
                    reason=report.paper_loop_reason,
                    candidate_ids=report.candidate_ids,
                    demo_sfp_enabled=self._settings.governed_demo_sfp_enabled,
                    risk_percent=sfp_message_risk_percent(session, self._settings),
                )
                queue_spotter_alerts(
                    session,
                    self._settings,
                    organization_id=target.organization_id,
                    strategy_version_id=target.strategy_version_id,
                    symbol=target.symbol,
                    timeframe=target.timeframe,
                    now=now,
                    bot_outcome=outcome,
                )
        except Exception:
            logger.warning("sfp_spotter_queue_failed", symbol=target.symbol, exc_info=True)

    def _sfp_approach_alerts(
        self,
        target: PaperScanTarget,
        evidence: object,
        now: datetime,
    ) -> tuple[SfpAlertSummary, ...]:
        """Approach alert from the quote this scan already fetched. No extra poll."""

        from app.strategy_brain.sfp.approach import approach_alert_summaries
        from app.strategy_brain.sfp.contracts import SfpSpec

        last_assembly = getattr(evidence, "last_assembly", None)
        if not callable(last_assembly):
            return ()
        loaded = last_assembly()
        if loaded is None:
            return ()
        assembled, policy = loaded
        spec = getattr(policy, "authored_spec", None)
        if not isinstance(spec, SfpSpec) or spec.parameters.approach_proximity is None:
            return ()
        quote = getattr(assembled, "current_price", None)
        if quote is None or not getattr(quote, "usable_as_current_market_price", False):
            return ()
        bars = tuple(assembled.bundle.bars_15m)
        observations = tuple(assembled.assessment_command.public_observations)
        if len(observations) == len(bars) + 1:
            observations = observations[1:]
        if len(observations) != len(bars):
            return ()
        bucket = self._approach_cooldowns.setdefault(target.strategy_version_id, {})
        try:
            return approach_alert_summaries(
                organization_id=target.organization_id,
                strategy_version_id=target.strategy_version_id,
                spec=spec,
                bars=bars,
                observations=observations,
                price=quote.price,
                venue=_quote_venue(assembled),
                now=now,
                cooldowns=bucket,
            )
        except (TypeError, ValueError):
            logger.warning("sfp_level_approach_skipped", symbol=target.symbol)
            return ()

    def _build_evidence(self, session: Session | None, symbol: str) -> WatcherScanEvidencePort:
        if self._evidence_factory is None:
            raise RuntimeError("Paper Watcher evidence factory is required.")
        return self._evidence_factory(session, self._store, symbol)

    def _wait_for_closed_bar(self, symbol: str) -> bool:
        ensure = getattr(self._evidence_factory, "ensure_bar_close_ready", None)
        if not callable(ensure):
            return False
        slept = bool(ensure(symbol))
        if slept:
            observe_bar_close_wait()
            logger.info(
                "watcher_paper_bar_close_wait",
                worker_id=self._worker_id,
                symbol=symbol,
            )
        return slept

    def _run_worker_with_forming_retry(
        self,
        orchestrator: WatcherOrchestrator,
        *,
        request: ScanRequest,
        target: PaperScanTarget,
    ) -> WorkerCycleResult:
        held = self._held_fencing_tokens.get(target.scan_scope)
        result = orchestrator.run_worker(
            request,
            worker_id=self._worker_id,
            held_fencing_token=held,
        )
        key_before_wait = self._idempotency_key(target)
        try:
            retry = self._should_retry_after_forming_candle(result) and self._wait_for_closed_bar(
                target.symbol
            )
        except ShutdownRequestedError:
            return result  # keep the first result so its lease token is still recorded
        if retry:
            if self._idempotency_key(target) != key_before_wait:
                # The wait crossed into the new bar's admission window: rerunning this
                # request would evaluate the new bar under the previous bar's key, and
                # the next poll would evaluate it again under its own key.
                return result
            observe_forming_candle_retry()
            logger.info(
                "watcher_paper_forming_candle_retry",
                worker_id=self._worker_id,
                organization_id=str(target.organization_id),
                scan_scope=target.scan_scope,
                symbol=target.symbol,
            )
            result = orchestrator.run_worker(
                request,
                worker_id=self._worker_id,
                held_fencing_token=held,
            )
        return result

    @staticmethod
    def _should_retry_after_forming_candle(result: WorkerCycleResult) -> bool:
        if result.status is not WorkerCycleStatus.FAILED:
            return False
        outcome = result.outcome
        if outcome is None:
            return False
        if outcome.reason_code == "forming_candle":
            return True
        if outcome.reason_code != "canonical_contract_invalid_contract":
            return False
        return any(
            item.reason_code is DiagnosticReason.FORMING_CANDLE
            for item in outcome.evidence_diagnostics
        )

    def _evaluation_observer(
        self, session: Session | None, target: PaperScanTarget
    ) -> EvaluationOutcomeObserver | None:
        if session is None:
            return None
        from app.paper_evaluation.recorder import PaperEvaluationRecorder
        from app.paper_evaluation.watcher_observer import WatcherPaperEvaluationObserver
        from app.persistence.paper_evaluation_postgres import PostgresPaperEvaluationStore

        recorder = PaperEvaluationRecorder(PostgresPaperEvaluationStore(session))
        return WatcherPaperEvaluationObserver(
            recorder,
            strategy_version_id=target.strategy_version_id,
            setup_definition_id=target.compiled_setup_definition_id,
            replayed=watcher_measurement_is_replay(self._settings),
        )

    def _materialize_policy(self, target: PaperScanTarget) -> WatcherPolicyVersion:
        identity = WatcherPolicyIdentity(
            policy_id=target.policy_id,
            organization_id=target.organization_id,
            user_id=target.user_id,
            watchlist_item_id=target.watchlist_item_id,
        )
        draft = WatcherPolicyVersion(
            identity=identity,
            version=1,
            timeframe=target.timeframe,
            strategy_version_id=target.strategy_version_id,
            setup_definition_id=target.compiled_setup_definition_id,
            fusion_policy_version=target.fusion_policy_version,
            enabled=True,
            created_by=target.user_id,
            created_at=self._clock.now(),
            content_hash="0" * 64,
        )
        hashed = draft.model_copy(update={"content_hash": policy_content_hash(draft)})
        return self._store.put_policy_version(hashed)

    def _idempotency_key(self, target: PaperScanTarget) -> str:
        from app.market_contracts.identity import interval_timedelta
        from app.schemas.common import Timeframe

        seconds = int(interval_timedelta(Timeframe(target.timeframe)).total_seconds())
        # A bar inside its source's admission window is not yet due: the key stays
        # on the previous bar, which replays, instead of failing every poll.
        delay = getattr(self._evidence_factory, "bar_close_settle_delay", None)
        settle = delay(target.symbol, Timeframe(target.timeframe)) if callable(delay) else None
        if not isinstance(settle, timedelta):
            settle = timedelta(0)
        closed = last_closed_interval_end(self._clock.now() - settle, interval_seconds=seconds)
        stamp = closed.strftime("%Y%m%dT%H%M%SZ")
        return f"watcher-paper:{target.policy_id}:{target.symbol}:{stamp}"

    def _kill_switch_is_active(self, session: Session | None, organization_id: UUID) -> bool:
        if self._kill_switch_probe is not None:
            try:
                return bool(self._kill_switch_probe(organization_id))
            except Exception:
                logger.warning(
                    "watcher_paper_kill_switch_unavailable",
                    organization_id=str(organization_id),
                )
                return True
        try:
            return read_kill_switch_active(session, self._settings, organization_id)
        except Exception:
            logger.warning(
                "watcher_paper_kill_switch_unavailable",
                organization_id=str(organization_id),
            )
            return True

    def _continue_or_resume(
        self,
        session: Session | None,
        target: PaperScanTarget,
        report: WatcherPaperScanReport,
        evidence: WatcherScanEvidencePort,
        *,
        idempotency_key: str,
    ) -> WatcherPaperScanReport:
        """Continue a fresh setup, or resume one whose continuation raised (H4).

        A replayed bar has no discussion snapshot, so without this a transient
        DB/venue error after the candidate was persisted dropped the trade.
        """

        scope = target.scan_scope
        pending = self._pending_continuations.get(scope)
        if pending is not None and pending.idempotency_key != idempotency_key:
            self._pending_continuations.pop(scope, None)
            logger.warning(
                "watcher_paper_continuation_abandoned",
                organization_id=str(target.organization_id),
                scan_scope=scope,
                reason_code="bar_closed",
                retries=pending.retries,
                paper_only=True,
            )
            pending = None
        resume = pending is not None and report.replayed and report.discussion is None
        try:
            if resume and pending is not None:
                logger.warning(
                    "watcher_paper_continuation_retry",
                    organization_id=str(target.organization_id),
                    scan_scope=scope,
                    retry=pending.retries + 1,
                    max_retries=CONTINUATION_MAX_RETRIES,
                    paper_only=True,
                )
                stashed = replace(pending.report, kill_switch_active=report.kill_switch_active)
                resumed = self._continue_paper_loop(
                    session,
                    target,
                    stashed,
                    pending.evidence,  # type: ignore[arg-type]  # reads only last_assembly/market_source
                )
                report = replace(
                    report, **{name: getattr(resumed, name) for name in _PAPER_LOOP_FIELDS}
                )
            else:
                report = self._continue_paper_loop(session, target, report, evidence)
        except Exception:
            self._remember_continuation(
                target,
                pending.report if resume and pending is not None else report,
                pending.evidence if resume and pending is not None else evidence,
                idempotency_key=idempotency_key,
                retries=pending.retries + 1 if resume and pending is not None else 0,
            )
            raise
        if resume or report.discussion is not None:
            self._pending_continuations.pop(scope, None)
        return report

    def _remember_continuation(
        self,
        target: PaperScanTarget,
        report: WatcherPaperScanReport,
        evidence: WatcherScanEvidencePort | _FrozenEvidence,
        *,
        idempotency_key: str,
        retries: int,
    ) -> None:
        scope = target.scan_scope
        self._pending_continuations.pop(scope, None)
        if report.discussion is None or retries >= CONTINUATION_MAX_RETRIES:
            if retries >= CONTINUATION_MAX_RETRIES:
                logger.error(
                    "watcher_paper_continuation_retry_exhausted",
                    organization_id=str(target.organization_id),
                    scan_scope=scope,
                    retries=retries,
                    paper_only=True,
                )
            return
        if isinstance(evidence, _FrozenEvidence):
            frozen = evidence
        else:
            try:
                last_assembly = getattr(evidence, "last_assembly", None)
                read_source = getattr(evidence, "market_source", None)
                frozen = _FrozenEvidence(
                    assembly=last_assembly() if callable(last_assembly) else None,
                    source=read_source() if callable(read_source) else None,
                )
            except Exception:
                return
        if frozen.assembly is None:
            return
        self._pending_continuations[scope] = _PendingContinuation(
            idempotency_key=idempotency_key,
            report=report,
            evidence=frozen,
            retries=retries,
        )
        while len(self._pending_continuations) > self._fence_capacity:
            self._pending_continuations.popitem(last=False)

    def _continue_paper_loop(
        self,
        session: Session | None,
        target: PaperScanTarget,
        report: WatcherPaperScanReport,
        evidence: WatcherScanEvidencePort,
    ) -> WatcherPaperScanReport:
        """Continue a confirmed setup through the selected governed paper venue."""

        if getattr(target, "market_projection", False):
            # Second guard: a projected scope's market was never approved.
            return replace(
                report,
                paper_loop_stage="blocked",
                paper_loop_reason="market_projection_observation_only",
            )
        if self._stop.is_set():
            # Audit M-4: checked once, before anything is sent. Never between an
            # entry and its protection: this call is not interrupted once begun.
            return replace(report, paper_loop_stage="blocked", paper_loop_reason="shutting_down")
        discussion = report.discussion
        runtime = self._canonical_runtime
        if session is None or discussion is None or runtime is None or self._settings is None:
            return report
        if discussion.candidate.candidate_id not in report.candidate_ids:
            return report
        last_assembly = getattr(evidence, "last_assembly", None)
        if not callable(last_assembly):
            return report
        loaded = last_assembly()
        if loaded is None:
            return report
        assembled, policy = loaded
        from app.services.automated_paper_loop import AutomatedPaperLoop, _proof
        from app.services.autonomous_paper_switch import resolve_worker_autonomous_mode
        from app.services.autonomous_trading import AutonomousMode

        candidate = discussion.candidate
        mode: AutonomousMode | None = None
        if report.kill_switch_active or self._settings.global_kill_switch_active:
            proof = _proof(candidate, "blocked", "kill_switch_active")
        else:
            resolution = resolve_worker_autonomous_mode(
                self._settings,
                session,
                target.organization_id,
            )
            mode = resolution.mode
            if resolution.refusal is not None:
                proof = _proof(candidate, "blocked", resolution.refusal)
            elif resolution.mode is AutonomousMode.OFF:
                # Autonomous OFF means no worker-originated orders on either
                # venue (M1). The governed demo loop used to keep approving on
                # the API channel here; worker demo entries now need
                # AUTONOMOUS_BLOFIN_DEMO_ENABLED (mode BLOFIN_DEMO). Manual,
                # owner-confirmed demo orders and reconciliation are unaffected.
                proof = _proof(candidate, "blocked", "autonomous_mode_disarmed")
            elif resolution.mode is AutonomousMode.BLOFIN_DEMO:
                from app.experiments.execution_selection import select_execution_context
                from app.services.governed_blofin_demo import GovernedBloFinDemoLoop

                context, refusal = select_execution_context(
                    session, self._settings, target, self._clock.now()
                )
                if refusal:
                    proof = _proof(candidate, "blocked", refusal)
                else:
                    read_source = getattr(evidence, "market_source", None)
                    proof = GovernedBloFinDemoLoop(
                        runtime,  # type: ignore[arg-type]
                        self._settings,
                        self._clock,
                        experiment_context=context,
                        market_source=read_source() if callable(read_source) else None,
                    ).continue_confirmed_setup(
                        session,
                        target=target,
                        candidate=candidate,
                        assessment=discussion.assessment,
                        window=discussion.window,
                        assembled=assembled,
                        policy=policy,
                        kill_switch_active=report.kill_switch_active,
                    )
            elif resolution.mode is AutonomousMode.INTERNAL_PAPER:
                read_source = getattr(evidence, "market_source", None)
                market_source = read_source() if callable(read_source) else None
                proof = AutomatedPaperLoop(
                    runtime,  # type: ignore[arg-type]
                    self._settings,
                    self._eval_clock,
                    internal_paper_db_enabled=True,
                    market_source=market_source,
                ).continue_confirmed_setup(
                    session,
                    target=target,
                    candidate=candidate,
                    assessment=discussion.assessment,
                    window=discussion.window,
                    assembled=assembled,
                    policy=policy,
                    kill_switch_active=report.kill_switch_active,
                )
            else:
                proof = _proof(candidate, "blocked", "autonomous_mode_unverified")
        logger.info(
            "automated_paper_loop",
            organization_id=str(target.organization_id),
            scan_scope=target.scan_scope,
            stage=proof.stage,
            reason_code=proof.reason_code,
            candidate_id=None if proof.candidate_id is None else str(proof.candidate_id),
            eligibility_id=None if proof.eligibility_id is None else str(proof.eligibility_id),
            trade_plan_revision_id=(
                None if proof.trade_plan_revision_id is None else str(proof.trade_plan_revision_id)
            ),
            execution_command_id=(
                None if proof.execution_command_id is None else str(proof.execution_command_id)
            ),
            paper_fill_id=None if proof.paper_fill_id is None else str(proof.paper_fill_id),
            journal_trade_id=(
                None if proof.journal_trade_id is None else str(proof.journal_trade_id)
            ),
            journal_status=proof.journal_status,
            replayed=proof.replayed,
            paper_only=True,
        )
        if (
            mode is AutonomousMode.BLOFIN_DEMO
            and proof.stage == "blocked"
            and proof.reason_code in {"daily_loss_limit", "insufficient_daily_loss_allocation"}
        ):
            # The page says DEMO: internal paper refusals of the same budget are not paged.
            from app.services.daily_loss_alert import page_daily_loss_limit_reached

            page_daily_loss_limit_reached(
                self._settings, organization_id=target.organization_id, now=self._clock.now()
            )
        return replace(
            report,
            paper_loop_stage=proof.stage,
            paper_loop_reason=proof.reason_code,
            paper_loop_replayed=proof.replayed,
            eligibility_id=proof.eligibility_id,
            eligibility_state=proof.eligibility_state,
            trade_plan_revision_id=proof.trade_plan_revision_id,
            execution_command_id=proof.execution_command_id,
            paper_fill_id=proof.paper_fill_id,
            journal_trade_id=proof.journal_trade_id,
            journal_status=proof.journal_status,
        )

    def _notify_scan(self, report: WatcherPaperScanReport) -> None:
        """Optional paper notification. Default hook is unset, so scans do not send."""

        hook = self._scan_notification_hook
        if hook is None:
            return
        try:
            hook(report)
        except Exception as exc:
            logger.warning(
                "watcher_paper_notification_hook_failed",
                organization_id=str(report.organization_id),
                scan_scope=report.scan_scope,
                reason_code=report.reason_code,
                # The type and a redacted message, so a failing hook can be diagnosed.
                error_type=type(exc).__name__,
                error=redact_text(str(exc))[:200],
            )

    def _refresh_contract_book(self, config: WatchlistConfiguration) -> None:
        discover = self._contract_discoverer
        if discover is None:
            return
        symbols = tuple(slot.symbol for slot in config.slots)
        try:
            updated = discover(self._contract_book, symbols)
        except ContractProviderUnreachableError:
            return
        if isinstance(updated, ContractBook):
            self._contract_book = updated
            found = getattr(discover, "verdicts", None)
            if isinstance(found, dict):
                self._contract_verdicts = found

    def _contract_error(self, symbol: str) -> str | None:
        from app.market_contracts.provider_contracts import ContractCheck, venue_for_evidence_source

        mode = self._settings.perpetual_evidence_source if self._settings else "replay"
        venue = venue_for_evidence_source(mode)
        verdict = self._contract_verdicts.get((symbol, venue))
        if verdict is not None and verdict.state is not ContractCheck.VERIFIED:
            # A Binance ban or pause that began before the first listing read leaves
            # the primary "provider_unreachable". With a listing on record and the
            # Bybit secondary verified, the scan goes on and its source fails over.
            # Unsupported and never-verified contracts are still refused here.
            covers = getattr(self._evidence_factory, "failover_covers", None)
            if verdict.reason == "provider_unreachable" and callable(covers) and covers(symbol):
                return None
            return verdict.reason
        return availability_for_symbol(
            symbol, source_mode=mode, book=self._contract_book, verdicts=self._contract_verdicts
        )[1]

    def _note_verified_contract_scans(
        self, scanned: set[str], *, session: Session | None, only_symbol: str | None = None
    ) -> None:
        from app.market_contracts.errors import (
            ContractUnavailableError,
            StaleEvidenceError,
            WrongInstrumentError,
            WrongMarketError,
            WrongSourceError,
        )
        from app.workers.watcher_market import MarketProbeResult

        config = self._watchlist
        if not self._watchlist_mode or config is None or not self._enabled:
            return
        for symbol in config.enabled_symbols():
            if symbol in scanned or (only_symbol is not None and symbol != only_symbol):
                continue
            error = self._contract_error(symbol)
            if (
                error is None
                and self._organization_id is not None
                and self._kill_switch_is_active(session, self._organization_id)
            ):
                error = "kill_switch_active"
            if error is not None or self._symbol_probe is None:
                self._symbol_status.mark_state(
                    symbol, setup_state="unavailable" if error else "no_strategy", error_state=error
                )
                continue
            self._history.acquire(symbol)
            try:
                result = self._symbol_probe(symbol)
                if not isinstance(result, MarketProbeResult) or result.symbol != symbol:
                    raise ContractUnavailableError("probe_result_unverified")
            except Exception as exc:
                if isinstance(exc, ContractUnavailableError):
                    reason = exc.reason
                elif isinstance(exc, StaleEvidenceError):
                    reason = "stale_evidence"
                elif isinstance(exc, WrongInstrumentError):
                    reason = "wrong_instrument"
                elif isinstance(exc, WrongSourceError):
                    reason = "wrong_source"
                elif isinstance(exc, WrongMarketError):
                    reason = "wrong_market"
                else:
                    reason = "provider_unreachable"
                self._symbol_status.record_scan(
                    symbol=symbol,
                    succeeded=False,
                    setup_state="scan_failed",
                    freshness="stale" if reason == "stale_evidence" else "unavailable",
                    market_source=getattr(self._evidence_factory, "provider_for", lambda _s: None)(
                        symbol
                    ),
                    strategy_matches=(),
                    alert_state="none",
                    error_state=reason,
                    scanned_at=self._clock.now(),
                )
            else:
                self._probes_completed += 1
                self._symbol_status.record_scan(
                    symbol=symbol,
                    succeeded=True,
                    setup_state="no_strategy",
                    freshness=result.freshness,
                    market_source=result.provider,
                    strategy_matches=(),
                    alert_state="none",
                    error_state=None,
                    scanned_at=result.observed_at,
                )
            finally:
                self._history.release(symbol)
                release_symbol_history(self._history_source, symbol)

    def _project_watchlist_status(self) -> None:
        store = self._watchlist_store
        if store is not None and self._watchlist_mode:
            try:
                self._watchlist = store.load()
            except (OSError, ValueError):
                logger.warning("watcher_watchlist_load_failed", worker_id=self._worker_id)
        config = self._watchlist
        if config is None:
            return
        if self._watchlist_mode:
            self._symbols = ordered_watch_symbols(config.enabled_symbols())
            with self._status_lock:
                self._status.symbols = self._symbols
        source_mode = "replay"
        if self._settings is not None:
            source_mode = self._settings.perpetual_evidence_source
        # Disabled/refused runtime never turns discovery into scan success.
        if self._enabled:
            self._refresh_contract_book(config)
        retain = getattr(self._evidence_factory, "retain", None)
        if callable(retain):
            retain(config.enabled_symbols())
        self._symbol_status.project(
            config,
            source_mode=source_mode,
            book=self._contract_book,
            verdicts=self._contract_verdicts,
        )

    def _record_assignment_scan(
        self, target: PaperScanTarget, report: WatcherPaperScanReport
    ) -> None:
        if target.assignment_id is None:
            return
        for raw in self._assignment_observations.get(target.symbol, []):
            if raw["assignment_id"] == str(target.assignment_id):
                raw.update(
                    status=report.status,
                    reason_code=report.reason_code,
                    replayed=report.replayed,
                    candidate_count=len(report.candidate_ids),
                    observed_at=self._clock.now().isoformat(),
                )

    def _record_watchlist_scans(self, report: WatcherPaperCycleReport) -> None:
        config = self._watchlist
        if config is None:
            return
        scanned: set[str] = set()
        moment = self._clock.now()
        for scan in report.scans:
            scanned.add(scan.symbol.strip().upper())
            if (
                scan.status == "blocked"
                or scan.replayed
                or (scan.status == "succeeded" and not scan.market_read_completed)
            ):
                self._symbol_status.mark_state(
                    scan.symbol,
                    setup_state=scan.reason_code,
                    error_state=scan.reason_code if scan.status == "blocked" else None,
                )
                continue
            stale = "stale" in scan.reason_code
            failed = scan.status == "failed" or stale
            if scan.kill_switch_active:
                alert = "blocked"
            elif scan.candidate_ids and not stale:
                alert = "paper_candidate"
            else:
                alert = "none"
            self._symbol_status.record_scan(
                symbol=scan.symbol,
                succeeded=not failed and scan.status == "succeeded",
                setup_state=scan.reason_code,
                freshness="stale" if stale else "evaluated",
                market_source=getattr(self._evidence_factory, "provider_for", lambda _s: None)(
                    scan.symbol
                ),
                strategy_matches=() if failed else (scan.scan_scope,),
                alert_state=alert,
                error_state=scan.reason_code if failed else None,
                scanned_at=moment,
            )
        for symbol in config.enabled_symbols():
            if symbol in scanned:
                continue
            self._symbol_status.mark_unscanned(
                symbol,
                setup_state=(
                    self._assignment_observations.get(symbol, [{}])[0].get(
                        "reason_code",
                        "no_monitoring_assignment"
                        if symbol in self._assignment_managed_symbols
                        else "no_strategy",
                    )
                ),
                error_state=None,
            )

    def _remember_cycle(self, report: WatcherPaperCycleReport) -> None:
        succeeded = failed = skipped = blocked = 0
        for scan in report.scans:
            if scan.completed_market_scan:
                succeeded += 1
            elif scan.status == "succeeded":
                skipped += 1
            elif scan.status in {"failed"}:
                failed += 1
            elif scan.status in {"skipped"}:
                skipped += 1
            elif scan.status in {"blocked"}:
                blocked += 1
            else:
                failed += 1
        with self._status_lock:
            self._status.last_cycle_at = self._clock.now()
            self._status.last_reason_code = report.reason_code
            self._status.cycles_completed += 1
            self._status.scans_succeeded += succeeded
            self._status.scans_failed += failed
            self._status.scans_skipped += skipped
            self._status.scans_blocked += blocked
            self._status.candidates_created += report.candidates_created
            self._status.kill_switch_active = report.kill_switch_active
            self._status.last_scans = report.scans
            self._publish_observed_status(report)
        self._record_watchlist_scans(report)
        if not report.enabled and self._watchlist is not None:
            for slot in self._watchlist.slots:
                self._symbol_status.mark_state(
                    slot.symbol, setup_state=report.reason_code, error_state=report.reason_code
                )

    def _wait_seconds(self, report: WatcherPaperCycleReport) -> float:
        refusal = (not report.enabled) and report.reason_code != "watcher_disabled"
        if not refusal:
            self._gate_refusals = 0
            return self._poll_interval_seconds
        self._gate_refusals += 1
        scaled = float(self._poll_interval_seconds) * float(2 ** min(self._gate_refusals, 3))
        return min(60.0, scaled)

    def _publish_observed_status(self, report: WatcherPaperCycleReport) -> None:
        if self._session_factory is None:
            return
        from app.market_contracts.adapters.request_budget import market_request_metrics
        from app.observability.process_memory import memory_status_fields
        from app.persistence.runtime_status import (
            WATCHER_COMPONENT,
            RuntimeStatusWrite,
            publish_runtime_status,
        )

        metrics = market_request_metrics()
        lease_owner = ""
        lease_epoch = 0
        for scan in report.scans:
            if scan.lease_owner:
                lease_owner = scan.lease_owner
                lease_epoch = int(self._held_fencing_tokens.get(scan.scan_scope, 0))
                break
        if report.kill_switch_active:
            state = "monitoring"
        elif not report.enabled and report.reason_code != "watcher_disabled":
            state = "refused"
        elif report.enabled:
            state = "running"
        else:
            state = "disarmed"
        inbound = "off"
        if self._settings is not None:
            inbound = self._settings.telegram_inbound_mode.value
        try:
            publish_runtime_status(
                self._session_factory,
                RuntimeStatusWrite(
                    component=WATCHER_COMPONENT,
                    worker_id=self._worker_id,
                    heartbeat_at=self._clock.now(),
                    activation_state=state,
                    lease_owner=lease_owner,
                    lease_epoch=lease_epoch,
                    fence_held=bool(lease_owner),
                    last_scan_at=self._clock.now(),
                    last_scan_reason=report.reason_code,
                    market_source=self._market_source,
                    freshness_seconds=self._freshness_seconds,
                    telegram_runtime_state="absent",
                    inbound_mode=inbound,
                    kill_switch_active=report.kill_switch_active,
                    request_count=metrics.requests,
                    request_weight=metrics.weight_used,
                    rate_limited_count=metrics.rate_limited,
                    cache_hits=metrics.cache_hits,
                    **memory_status_fields(),
                ),
            )
        except Exception:
            logger.warning(
                "watcher_runtime_status_unpublished",
                worker_id=self._worker_id,
            )
        self._publish_effective_cycle()

    def _publish_effective_cycle(self) -> None:
        """Publish this cycle's mode, switch, and watchlist for the API to read."""

        if self._session_factory is None or self._settings is None:
            return
        from app.persistence.worker_runtime_state import (
            WorkerRuntimeWrite,
            publish_worker_runtime_state,
            sanitize_watchlist,
        )
        from app.services.autonomous_paper_switch import (
            autonomy_mode_token,
            read_internal_paper_switch,
            resolve_worker_autonomous_mode,
        )

        db_session = self._session_factory()
        try:
            resolution = resolve_worker_autonomous_mode(
                self._settings,
                db_session,
                self._organization_id,
            )
            loaded = (
                None
                if self._organization_id is None
                else read_internal_paper_switch(db_session, self._organization_id)
            )
            db_enabled = loaded is True
        except Exception:
            logger.warning("watcher_effective_state_unresolved", worker_id=self._worker_id)
            return
        finally:
            db_session.close()
        try:
            publish_worker_runtime_state(
                self._session_factory,
                WorkerRuntimeWrite(
                    worker_id=self._worker_id,
                    heartbeat_at=self._clock.now(),
                    autonomous_internal_paper_env_ceiling=bool(
                        self._settings.autonomous_internal_paper_enabled
                    ),
                    watcher_orchestration_enabled=bool(
                        self._settings.watcher_orchestration_enabled
                    ),
                    watcher_paper_staging_activation=bool(
                        self._settings.watcher_paper_staging_activation
                    ),
                    telegram_paper_activation_armed=bool(
                        self._settings.telegram_paper_activation_armed
                    ),
                    telegram_interaction_enabled=bool(self._settings.telegram_interaction_enabled),
                    telegram_alerts_enabled=bool(self._settings.telegram_alerts_enabled),
                    automatic_telegram_delivery_enabled=bool(
                        self._settings.automatic_telegram_delivery_enabled
                    ),
                    risk_model_v2_enabled=self._settings.risk_model_v2_enabled,
                    preserve_cycle=False,
                    autonomy_mode=autonomy_mode_token(resolution),
                    autonomous_internal_paper_db_enabled=db_enabled,
                    last_cycle_at=self._clock.now(),
                    watchlist=sanitize_watchlist(self._symbols),
                    organization_id=self._organization_id,
                ),
            )
        except Exception:
            logger.warning(
                "watcher_effective_state_unpublished",
                worker_id=self._worker_id,
            )


def _gate_refusal_reason(decision: object) -> str | None:
    allowed = getattr(decision, "allowed", None)
    if allowed is True:
        return None
    reason = getattr(decision, "primary_reason", None)
    if isinstance(reason, str) and reason and reason != "cleared":
        return reason
    return "activation_gate_error"


def _has_scan_authority(organization_id: Any) -> Any:
    """SQL predicate: the organization has an enabled strategy or a watcher assignment."""

    from sqlalchemy import exists, or_, select

    from app.db.models import UserStrategy
    from app.db.watcher_assignments import WatcherAssignmentReceiptRow

    return or_(
        exists(
            select(UserStrategy.id).where(
                UserStrategy.organization_id == organization_id,
                UserStrategy.enabled.is_(True),
            )
        ),
        exists(
            select(WatcherAssignmentReceiptRow.request_key).where(
                WatcherAssignmentReceiptRow.organization_id == organization_id
            )
        ),
    )


_REVIEW_EVERY = timedelta(minutes=10)
_LAST_REVIEW: dict[str, datetime] = {}


def _review_closed_demo_trades(
    settings: Settings, session_factory: sessionmaker[Session], loop: object, now: datetime
) -> None:
    """Review closed bot trades from BloFin candles every 10 minutes; never raises."""

    last = _LAST_REVIEW.get("at")
    if last is not None and now - last < _REVIEW_EVERY:
        return
    _LAST_REVIEW["at"] = now
    try:
        from uuid import UUID

        from app.services.trade_review import review_closed_demo_trades

        fetch = _public_candle_fetcher(loop)
        with session_factory() as session:
            reviewed = review_closed_demo_trades(
                session,
                organization_id=UUID(settings.governed_blofin_demo_organization_id),
                fetch_rows=fetch,
                now=now,
            )
            session.commit()
        if reviewed:
            logger.info("demo_trade_reviews_written", count=reviewed)
    except Exception:
        logger.warning("demo_trade_review_failed", exc_info=True)
    _review_sfp_spotter_outcomes(session_factory, loop, now)
    _review_losses(settings, session_factory, loop, now)
    _review_research_days(settings, session_factory, now)


def _review_research_days(
    settings: Settings, session_factory: sessionmaker[Session], now: datetime
) -> None:
    """Research -> Day review: store the due days of the bot organization from its setup
    records and Binance USD-M public candles; hourly per day, read-only, never raises."""

    try:
        from app.services.day_review import run_day_review_cycle

        run_day_review_cycle(settings, session_factory, now=now)
    except Exception:
        logger.warning("day_review_cycle_failed", exc_info=True)


def _review_losses(
    settings: Settings, session_factory: sessionmaker[Session], loop: object, now: datetime
) -> None:
    """Loss review of losing and break-even bot demo trades from public candles; read-only,
    shares the trade review's 10-minute cadence and never raises."""

    try:
        from app.services.loss_review import run_loss_review_cycle

        run_loss_review_cycle(
            settings, session_factory, fetch_rows=_public_candle_fetcher(loop), now=now
        )
    except Exception:
        logger.warning("loss_review_cycle_failed", exc_info=True)


def _public_candle_fetcher(loop: object) -> Callable[[str, str, int], object]:
    """Public BloFin ``/market/candles`` reads through the demo loop's client (no order call)."""

    client = loop._get_provider()._client  # type: ignore[attr-defined]

    def fetch(symbol: str, bar: str, limit: int) -> object:
        return client.request(
            "GET",
            "/api/v1/market/candles",
            params={"instId": symbol, "bar": bar, "limit": str(min(max(limit, 1), 1440))},
        )

    return fetch


def _review_sfp_spotter_outcomes(
    session_factory: sessionmaker[Session], loop: object, now: datetime
) -> None:
    """Simulate the planned trade of due SFP spotter setups; never raises, never orders.

    Called right after the trade review, so it shares its 10-minute cadence.
    """

    try:
        from app.services.sfp_spotter_outcome import review_spotter_outcomes

        fetch = _public_candle_fetcher(loop)
        with session_factory() as session:
            reviewed = review_spotter_outcomes(session, fetch_rows=fetch, now=now)
            session.commit()
        if reviewed:
            logger.info("sfp_spotter_outcomes_written", count=reviewed)
    except Exception:
        logger.warning("sfp_spotter_outcome_failed", exc_info=True)


def sweep_governed_demo_equity_once(
    settings: Settings,
    session_factory: sessionmaker[Session],
    clock: Clock,
    canonical_runtime: object | None = None,
) -> None:
    """Run the governed demo account equity stop once, outside the reconcile.

    It reads demo venue equity and writes the stop's baseline and last reading.
    It never places an order.
    """

    if not settings.governed_blofin_demo_enabled:
        return
    from app.runtime.canonical import (
        ProductionCanonicalRuntime,
        build_production_canonical_runtime,
    )
    from app.services.governed_blofin_demo import GovernedBloFinDemoLoop

    runtime = canonical_runtime
    if runtime is None:
        runtime = build_production_canonical_runtime(
            session_factory, settings=settings, clock=clock
        )
    if not isinstance(runtime, ProductionCanonicalRuntime):
        return
    with session_factory() as session:
        GovernedBloFinDemoLoop(runtime, settings, clock).sweep_demo_equity(session)


def reconcile_governed_demo_once(
    settings: Settings,
    session_factory: sessionmaker[Session],
    clock: Clock,
    canonical_runtime: object | None = None,
) -> tuple[str, ...]:
    """Reconcile pending governed demo commands once (venue fills, protection).

    Called from the scanning cycle and, while the Watcher is idle or
    recovering after a boot refusal, from the idle cycle (M7), so open demo
    positions keep their journal/lifecycle rows current either way. It reads
    the demo venue and writes lifecycle rows; it never places an order.
    After a reconcile that read the venue for every pending command, it
    queues the opt-in daily demo summary once per UTC day (database reads
    only; sent on a background thread, never raises).
    """

    if not settings.governed_blofin_demo_enabled:
        return ()
    started = clock.now()
    from app.runtime.canonical import (
        ProductionCanonicalRuntime,
        build_production_canonical_runtime,
    )
    from app.services.governed_blofin_demo import GovernedBloFinDemoLoop

    runtime = canonical_runtime
    if runtime is None:
        runtime = build_production_canonical_runtime(
            session_factory,
            settings=settings,
            clock=clock,
        )
    if not isinstance(runtime, ProductionCanonicalRuntime):
        return ()
    loop = GovernedBloFinDemoLoop(runtime, settings, clock)
    with session_factory() as session:
        recovered = loop.reconcile_pending(session)
    for reason in recovered:
        logger.info("governed_demo_reconciliation", reason_code=reason, paper_only=True)
    _review_closed_demo_trades(settings, session_factory, loop, started)
    from app.services.demo_daily_summary import VENUE_MISS_MARKERS, send_demo_daily_summary_if_due

    if not any(marker in reason for reason in recovered for marker in VENUE_MISS_MARKERS):
        # The cycle start time: only a reconcile that began after the window counts.
        send_demo_daily_summary_if_due(settings, session_factory, now=started)
        from app.services.loss_review import send_loss_reviews_if_due

        send_loss_reviews_if_due(settings, session_factory, now=started)
    return recovered


def _report_from_cycle(
    *,
    target: PaperScanTarget,
    result: WorkerCycleResult,
    kill_switch_active: bool,
    evaluator: WatcherFusionEvaluationService,
) -> WatcherPaperScanReport:
    outcome = result.outcome
    candidate_ids = () if outcome is None else outcome.candidate_ids
    reason = result.reason_code
    if outcome is not None and outcome.reason_code:
        reason = outcome.reason_code
        if result.replayed:
            reason = "replay"
    status = result.status.value
    if result.status is WorkerCycleStatus.SUCCEEDED:
        status = "succeeded"
    elif result.status is WorkerCycleStatus.SKIPPED:
        status = "skipped"
    elif result.status is WorkerCycleStatus.BLOCKED:
        status = "blocked"
    elif result.status is WorkerCycleStatus.REJECTED_STALE_FENCE:
        status = "failed"
        reason = result.reason_code
    elif result.status is WorkerCycleStatus.FAILED:
        status = "failed"
    health = result.health
    discussion = evaluator.discussion_snapshot
    if discussion is not None and discussion.candidate.candidate_id not in candidate_ids:
        discussion = None
    return WatcherPaperScanReport(
        organization_id=target.organization_id,
        scan_scope=target.scan_scope,
        symbol=target.symbol,
        status=status,
        reason_code=reason,
        replayed=result.replayed,
        published=result.published,
        candidate_ids=candidate_ids,
        kill_switch_active=kill_switch_active,
        lease_owner=None if health is None else health.lease_owner,
        health_state=status if health is None else health.state.value,
        user_id=target.user_id,
        request_hash=result.request_hash,
        lineage_id=result.lineage_id,
        discussion=discussion,
    )


def _shared_evaluation_clock(
    lifecycle: CandidateLifecycleService,
    evaluation_clock: BoundEvaluationClock | None,
) -> BoundEvaluationClock:
    """Candidate persist must use evidence time, not wall-clock UtcClock."""

    if evaluation_clock is not None:
        return evaluation_clock
    existing = getattr(lifecycle, "_clock", None)
    if isinstance(existing, BoundEvaluationClock):
        return existing
    return BoundEvaluationClock()


def watcher_measurement_is_replay(settings: Settings | None) -> bool:
    """True when Watcher evidence is the replay source, so stats are not labeled live."""

    if settings is None:
        return False
    from app.market_contracts.adapters.factory import perpetual_source_is_replay

    return perpetual_source_is_replay(settings)


def default_paper_evidence_factory(
    settings: Settings,
    *,
    monitor: PerpetualMarketMonitor | None = None,
    history_source_out: list[object] | None = None,
) -> PaperEvidenceFactory:
    """Assemble live/read-only evidence through one monitor + canonical assembler."""

    from app.workers.watcher_market import SymbolMarketFactory

    # The supplied app monitor may be BTC-only. Watcher owns bounded per-symbol
    # monitors instead of mutating another caller's process-wide monitor.
    factory = SymbolMarketFactory(settings)
    if history_source_out is not None:
        history_source_out.append(factory)
    return factory


def build_watcher_paper_runtime(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    store: WatcherStore | None = None,
    lifecycle: CandidateLifecycleService | None = None,
    clock: Clock | None = None,
    evidence_factory: PaperEvidenceFactory | None = None,
    target_loader: PaperTargetLoader | None = None,
    kill_switch_probe: KillSwitchProbe | None = None,
    persistence_fence: CandidatePersistenceFence | None = None,
    side_effects: SideEffectPorts | None = None,
    monitor: PerpetualMarketMonitor | None = None,
    worker_id: str | None = None,
    scan_notification_hook: Callable[[WatcherPaperScanReport], None] | None = None,
    evaluation_observer_factory: EvaluationObserverFactory | None = None,
    enabled: bool | None = None,
    activation_cleared: bool = False,
    activation_gate: ActivationGate | None = None,
) -> WatcherPaperRuntime:
    """Compose the paper runtime. Does not enable staging/production flags.

    The scan hook stays unset unless the caller supplies one. Telegram and
    live trading are not started here.
    """

    from app.persistence.composition import build_postgres_watcher_store
    from app.runtime.canonical import build_production_canonical_runtime
    from app.signal_fusion.memory import UtcClock

    resolved_clock = clock if clock is not None else UtcClock()
    from app.workers.watcher_watchlist import default_watchlist

    watchlist = default_watchlist()
    history_holder: list[object] = []
    resolved_evidence = evidence_factory or default_paper_evidence_factory(
        settings, history_source_out=history_holder
    )

    canonical = build_production_canonical_runtime(
        session_factory, settings=settings, clock=resolved_clock
    )
    resolved_store = store if store is not None else build_postgres_watcher_store(session_factory)
    eval_clock = BoundEvaluationClock()
    resolved_lifecycle = (
        lifecycle
        if lifecycle is not None
        else CandidateLifecycleService(
            repository=canonical.candidate_repository,
            clock=eval_clock,
        )
    )
    resolved_fence = (
        persistence_fence if persistence_fence is not None else canonical.candidate_repository
    )
    resolved_worker_id = (
        worker_id
        if worker_id is not None
        else new_worker_instance_id(settings.watcher_paper_worker_id)
    )
    from app.workers.watcher_market import SymbolMarketFactory

    if (
        isinstance(resolved_evidence, SymbolMarketFactory)
        and resolved_evidence.snapshot_sink is None
    ):
        from app.market_monitor.persisted import MarketMonitorSnapshotPublisher

        resolved_evidence.snapshot_sink = MarketMonitorSnapshotPublisher(
            session_factory, worker_id=resolved_worker_id
        )
    return WatcherPaperRuntime(
        store=resolved_store,
        lifecycle=resolved_lifecycle,
        clock=resolved_clock,
        enabled=resolve_runtime_enabled(
            settings, enabled=enabled, activation_cleared=activation_cleared
        ),
        worker_id=resolved_worker_id,
        symbols=watchlist.enabled_symbols(),
        watchlist_mode=True,
        watchlist=watchlist,
        tenant_watchlists=True,
        poll_interval_seconds=settings.watcher_paper_poll_interval_seconds,
        max_scopes_per_cycle=settings.watcher_paper_max_scopes_per_cycle,
        lease_ttl_seconds=paper_lease_ttl_seconds(settings),
        monitor_publish_interval_seconds=settings.market_monitor_publish_interval_seconds,
        heartbeat_stale_after_seconds=settings.watcher_heartbeat_stale_after_seconds,
        session_factory=session_factory,
        evidence_factory=resolved_evidence,
        symbol_probe=getattr(resolved_evidence, "probe", None),
        history_source=resolved_evidence,
        target_loader=target_loader,
        kill_switch_probe=kill_switch_probe,
        persistence_fence=resolved_fence,
        side_effects=side_effects,
        settings=settings,
        evaluation_clock=eval_clock,
        scan_notification_hook=scan_notification_hook,
        evaluation_observer_factory=evaluation_observer_factory,
        activation_gate=activation_gate,
        canonical_runtime=canonical,
        contract_discoverer=getattr(resolved_evidence, "discovery", None)
        or _live_contract_discoverer(settings),
    )


def _live_contract_discoverer(
    settings: Settings,
) -> Callable[[ContractBook, Sequence[str]], ContractBook] | None:
    """Refresh USD-M contracts only for a live evidence mode.

    Replay keeps the proven catalog and does not open a network call.
    """

    from app.workers.watcher_market import WatchlistContractDiscovery

    return WatchlistContractDiscovery(settings)


def publish_idle_watcher_status(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    worker_id: str,
    reason: str,
    now: datetime,
) -> None:
    """Heartbeat a refused or disarmed Watcher. Does not scan or open Telegram."""

    from app.observability.process_memory import memory_status_fields
    from app.persistence.runtime_status import (
        WATCHER_COMPONENT,
        RuntimeStatusWrite,
        publish_runtime_status,
    )

    state = "disarmed" if reason == "activation_disarmed" else "refused"
    publish_runtime_status(
        session_factory,
        RuntimeStatusWrite(
            component=WATCHER_COMPONENT,
            worker_id=worker_id,
            heartbeat_at=now,
            activation_state=state,
            last_scan_reason=reason,
            market_source=settings.perpetual_evidence_source,
            telegram_runtime_state="absent",
            inbound_mode=settings.telegram_inbound_mode.value,
            **memory_status_fields(),
        ),
    )


def idle_until_signal(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    reason: str,
) -> None:
    """Stay up and heartbeat when staging is disarmed or refused. Does not scan."""

    from app.signal_fusion.memory import UtcClock

    stop = threading.Event()

    def _handle(_signum: int, _frame: FrameType | None) -> None:
        stop.set()

    signal.signal(signal.SIGINT, _handle)
    signal.signal(signal.SIGTERM, _handle)
    worker_id = new_worker_instance_id(settings.watcher_paper_worker_id)
    clock = UtcClock()
    logger.warning(
        "watcher_paper_idle",
        worker_id=worker_id,
        reason_code=reason,
        paper_only=True,
    )
    while not stop.is_set():
        try:
            publish_idle_watcher_status(
                settings,
                session_factory,
                worker_id=worker_id,
                reason=reason,
                now=clock.now(),
            )
        except Exception:
            logger.warning("watcher_runtime_status_unpublished", worker_id=worker_id)
        stop.wait(settings.watcher_paper_poll_interval_seconds)


def run_watcher_paper_process(*, once: bool = False) -> str:
    """Start the paper Watcher, or idle when staging is disarmed.

    Disarmed startup constructs Settings and returns ``disarmed`` without
    opening PostgreSQL, Redis, or provider clients. ``once`` skips the idle
    wait so tests can observe the posture. Armed staging still requires every
    operational dependency and fails closed when one is missing.
    """

    from app.core.disarmed_worker_boot import (
        WorkerBootRole,
        idle_disarmed_until_signal,
        load_worker_process_settings,
        settings_are_disarmed_paper_worker,
    )
    from app.core.logging import configure_logging
    from app.core.paper_safety import assert_execution_capable_composition_root

    settings = load_worker_process_settings(WorkerBootRole.WATCHER_PAPER)
    configure_logging(log_level=settings.log_level, json_logs=settings.log_json)
    from app.observability.tracing import configure_tracing

    configure_tracing(settings)
    assert_execution_capable_composition_root(settings)
    if settings_are_disarmed_paper_worker(settings):
        logger.warning(
            "watcher_paper_idle",
            reason_code="activation_disarmed",
            posture="disarmed",
            paper_only=True,
            enable_real_trading=settings.enable_real_trading,
            real_trading_enabled=settings.real_trading_enabled,
        )
        if not once:
            idle_disarmed_until_signal(settings, component="watcher_paper")
        return "disarmed"
    from app.db.session import get_session_factory

    if settings.paper_runtime_environment:
        from app.workers.watcher_activation import run_staging_activation

        decision = run_staging_activation(settings)
        if not decision.allowed:
            idle_until_signal(
                settings,
                get_session_factory(),
                reason=decision.primary_reason,
            )
            return decision.primary_reason
        return "armed"
    if not paper_runtime_enabled(settings):
        logger.warning(
            "watcher_paper_runtime_disabled",
            watcher_orchestration_enabled=settings.watcher_orchestration_enabled,
            environment=settings.environment.value,
            hint="local paper only; staging starts only after the paper activation preflight",
        )
        return "disabled"
    runtime = build_watcher_paper_runtime(settings, get_session_factory())
    if once:
        return "local_paper"
    runtime.run_forever()
    return "local_paper"


def main() -> None:
    run_watcher_paper_process(once=False)


if __name__ == "__main__":
    main()

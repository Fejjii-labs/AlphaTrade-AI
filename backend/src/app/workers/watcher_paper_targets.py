"""Tenant-scoped approved compiled strategies for paper Watcher scans.

BTCUSDT is always first. Additional configured symbols are appended uniquely.
Unknown catalog symbols fail closed later at assembly time.
"""

from __future__ import annotations

import itertools
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any
from uuid import UUID, uuid5

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.core.guest_sandbox import not_guest_organization
from app.db.models import UserStrategy
from app.schemas.common import Timeframe
from app.services.canonical_strategy_evaluation import (
    project_executable_to_market,
    resolve_executable_strategy_policy,
)
from app.services.strategy_versioning import StrategyVersioningService
from app.signal_fusion.errors import StrategyEvaluationPolicyError
from app.signal_fusion.strategy_evaluation_policy import ExecutableStrategyPolicy
from app.watcher.hashing import derive_scan_scope
from app.workers.watcher_watchlist import ordered_watch_symbols

logger = structlog.get_logger(__name__)

# Audit H-9: when more exact scopes are enabled than the cap, the cut rotates each
# time targets load, so every scope is scanned in turn instead of the newest never.
_CAP_ROTATION = itertools.count()
# The over-cap warning is logged once per (scopes, cap); later loads log at debug.
_CAP_WARNED: set[tuple[int, int]] = set()

FIRST_SLICE_SYMBOL = "BTCUSDT"
FIRST_SLICE_TIMEFRAME = Timeframe.M15.value
PAPER_POLICY_NAMESPACE = UUID("a0690000-1111-4000-8000-000000000069")
_COMPILED_HASH = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class PaperScanTarget:
    """One tenant + approved compiled version + symbol scan unit."""

    organization_id: UUID
    user_id: UUID
    strategy_id: UUID
    strategy_version_id: UUID
    compiled_setup_definition_id: UUID
    compiled_content_hash: str
    fusion_policy_version: str
    symbol: str
    timeframe: str = FIRST_SLICE_TIMEFRAME
    assignment_id: UUID | None = None
    configuration_revision: int | None = None
    # True when an SFP/Nested lineage is evaluated off its authored market
    # (WATCHER_APPLY_STRATEGIES_TO_WATCHLIST). Observation-only: no paper orders.
    market_projection: bool = False
    # Authored market whose parameters a projected scope reuses, e.g. "BTCUSDT 15m".
    projection_source: str | None = None

    @property
    def policy_id(self) -> UUID:
        return paper_policy_id(
            organization_id=self.organization_id,
            strategy_version_id=self.strategy_version_id,
            compiled_content_hash=self.compiled_content_hash,
            symbol=self.symbol,
            timeframe=self.timeframe,
        )

    @property
    def watchlist_item_id(self) -> UUID:
        return uuid5(self.policy_id, "watchlist-item")

    @property
    def scan_scope(self) -> str:
        return derive_scan_scope(policy_id=self.policy_id, timeframe=self.timeframe)


def paper_policy_id(
    *,
    organization_id: UUID,
    strategy_version_id: UUID,
    compiled_content_hash: str,
    symbol: str,
    timeframe: str,
) -> UUID:
    """Deterministic Watcher policy identity for one compiled lineage + symbol."""

    return uuid5(
        PAPER_POLICY_NAMESPACE,
        f"{organization_id}:{strategy_version_id}:{compiled_content_hash}:"
        f"{symbol.strip().upper()}:{timeframe}",
    )


def lineage_targets_are_valid(targets: Sequence[PaperScanTarget]) -> bool:
    """True when every target is a hashed approved-compiled lineage.

    An empty target list is invalid: paper activation has nothing it may scan.
    """

    if not targets:
        return False
    for target in targets:
        if _COMPILED_HASH.fullmatch(target.compiled_content_hash) is None:
            return False
        expected = paper_policy_id(
            organization_id=target.organization_id,
            strategy_version_id=target.strategy_version_id,
            compiled_content_hash=target.compiled_content_hash,
            symbol=target.symbol,
            timeframe=target.timeframe,
        )
        if target.policy_id != expected:
            return False
    return True


def normalize_paper_symbols(symbols: Sequence[str]) -> tuple[str, ...]:
    """BTCUSDT first, then unique additional configured symbols."""

    ordered: list[str] = []
    seen: set[str] = set()
    for raw in (FIRST_SLICE_SYMBOL, *symbols):
        token = raw.strip().upper()
        if not token or token in seen:
            continue
        seen.add(token)
        ordered.append(token)
    return tuple(ordered)


@dataclass(frozen=True, slots=True)
class WatchlistTargetLoad:
    """One watchlist-mode target load: targets plus assignment bookkeeping."""

    targets: tuple[PaperScanTarget, ...]
    assignment_configured: bool = False
    assignment_managed_symbols: frozenset[str] = frozenset()
    assignment_observations: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


def load_watchlist_scan_targets(
    session: Session,
    *,
    symbols: Sequence[str],
    organization_id: UUID | None,
    limit: int,
    project_timeframes: Sequence[str] = (),
) -> WatchlistTargetLoad:
    """The current watchlist target set: explicit assignments, then inferred scopes.

    Shared by the paper worker (what it scans) and monitoring (which scopes are
    current), so both agree on the same set at the same watchlist revision.
    """

    from app.repositories.watcher_watchlist import WatcherWatchlistRepository
    from app.services.watcher_assignment_service import (
        assignment_configuration_exists,
        assignment_scan_targets,
        managed_assignment_coverage,
    )

    observations: dict[str, list[dict[str, Any]]] = {}
    configured = False
    managed_symbols: frozenset[str] = frozenset()
    explicit: tuple[PaperScanTarget, ...] = ()
    managed: set[tuple[UUID, UUID, str]] = set()
    revision: int | None = None
    if organization_id is not None:
        config = WatcherWatchlistRepository(session).load(organization_id)
        revision = config.revision
        symbols = tuple(symbol for symbol in symbols if symbol in config.enabled_symbols())
    if organization_id is not None and assignment_configuration_exists(session, organization_id):
        configured = True
        explicit, observations = assignment_scan_targets(
            session,
            organization_id=organization_id,
            symbols=tuple(symbols),
            limit=limit,
        )
        managed = managed_assignment_coverage(session, organization_id)
        managed_symbols = frozenset(symbol for _, _, symbol in managed)
    inferred = list_watchlist_scan_targets(
        session,
        symbols=symbols,
        organization_id=organization_id,
        limit=limit - len(explicit),
        excluded_coverage=managed,
        project_timeframes=project_timeframes,
    )
    if revision is not None:
        inferred = tuple(replace(target, configuration_revision=revision) for target in inferred)
    return WatchlistTargetLoad(
        targets=explicit + inferred,
        assignment_configured=configured,
        assignment_managed_symbols=managed_symbols,
        assignment_observations=observations,
    )


def list_paper_scan_targets(
    session: Session,
    *,
    symbols: Sequence[str],
    organization_id: UUID | None = None,
    limit: int,
) -> tuple[PaperScanTarget, ...]:
    """Load tenant-scoped APPROVED/ACTIVE compiled strategies per symbol.

    Uses ``resolve_executable_strategy_policy`` so drafts, missing compiles, and
    wrong tenants never become scan targets.
    """

    enabled_symbols = normalize_paper_symbols(symbols)
    stmt = select(UserStrategy).where(
        UserStrategy.enabled.is_(True), not_guest_organization(UserStrategy.organization_id)
    )
    if organization_id is not None:
        stmt = stmt.where(UserStrategy.organization_id == organization_id)
    stmt = stmt.order_by(UserStrategy.organization_id, UserStrategy.created_at, UserStrategy.id)
    versioning = StrategyVersioningService(session)
    targets: list[PaperScanTarget] = []
    for strategy in session.scalars(stmt):
        version = versioning.selected_version(strategy)
        if version is None:
            continue
        try:
            executable = resolve_executable_strategy_policy(
                session,
                organization_id=strategy.organization_id,
                strategy_version_id=version.id,
            )
        except (StrategyEvaluationPolicyError, NotFoundError):
            continue
        for symbol in enabled_symbols:
            targets.append(_target_from_executable(strategy, executable, symbol=symbol))
            if len(targets) >= limit:
                return tuple(targets)
    return tuple(targets)


def list_watchlist_scan_targets(
    session: Session,
    *,
    symbols: Sequence[str],
    organization_id: UUID | None = None,
    limit: int,
    excluded_coverage: set[tuple[UUID, UUID, str]] | None = None,
    project_timeframes: Sequence[str] = (),
) -> tuple[PaperScanTarget, ...]:
    """Scan targets for the configured slots.

    BTC is not inserted. A compiled strategy is attached at its authored
    symbol/timeframe. With ``project_timeframes`` (opt-in), each SFP/Nested
    strategy is also projected onto every slot and listed timeframe as an
    observation-only scope. All exact targets come first; projections only
    use the remaining cap and skip markets an exact version already covers.
    """

    enabled_symbols = ordered_watch_symbols(symbols)
    if limit <= 0:
        return ()
    stmt = select(UserStrategy).where(
        UserStrategy.enabled.is_(True), not_guest_organization(UserStrategy.organization_id)
    )
    if organization_id is not None:
        stmt = stmt.where(UserStrategy.organization_id == organization_id)
    stmt = stmt.order_by(UserStrategy.organization_id, UserStrategy.created_at, UserStrategy.id)
    versioning = StrategyVersioningService(session)
    strategies: list[tuple[UserStrategy, ExecutableStrategyPolicy]] = []
    for strategy in session.scalars(stmt):
        version = versioning.selected_version(strategy)
        if version is None:
            continue
        try:
            executable = resolve_executable_strategy_policy(
                session,
                organization_id=strategy.organization_id,
                strategy_version_id=version.id,
            )
        except (StrategyEvaluationPolicyError, NotFoundError):
            continue
        strategies.append((strategy, executable))
    # Exact approved scopes always come first, across every slot, so the
    # per-cycle cap can never be consumed by projections. Projections only fill
    # the remaining room, and are skipped where an exact approved version of the
    # same family already covers that symbol and timeframe.
    native: list[PaperScanTarget] = []
    exact_coverage: set[tuple[str, str, type]] = set()
    for symbol in enabled_symbols:
        for strategy, executable in strategies:
            if excluded_coverage and (strategy.user_id, strategy.id, symbol) in excluded_coverage:
                continue
            authored = executable.authored_spec
            if authored.symbol.strip().upper() == symbol:
                native.append(_target_from_executable(strategy, executable, symbol=symbol))
                exact_coverage.add((symbol, _tf(authored.trigger_timeframe), type(authored)))
    if len(native) > limit:
        chosen = _fair_share(native, limit, rotation=next(_CAP_ROTATION))
        kept = Counter(t.symbol for t in chosen)
        first = (len(native), limit) not in _CAP_WARNED
        _CAP_WARNED.add((len(native), limit))
        (logger.warning if first else logger.debug)(
            "watcher_scan_cap_exceeded",
            exact_scopes=len(native),
            limit=limit,
            dropped_by_symbol={
                symbol: count - kept[symbol]
                for symbol, count in Counter(t.symbol for t in native).items()
                if count > kept[symbol]
            },
        )
        return chosen
    if len(native) == limit:
        return tuple(native)
    targets: list[PaperScanTarget] = list(native)
    for symbol in enabled_symbols:
        for timeframe in project_timeframes:
            for strategy, executable in strategies:
                if excluded_coverage and (
                    (strategy.user_id, strategy.id, symbol) in excluded_coverage
                ):
                    continue
                authored = executable.authored_spec
                if (symbol, _tf(timeframe), type(authored)) in exact_coverage:
                    continue  # an exact approved version already scans this market
                try:
                    projected = project_executable_to_market(
                        executable, symbol=symbol, timeframe=timeframe
                    )
                except StrategyEvaluationPolicyError:
                    continue
                if projected is executable:
                    continue  # the authored market is already a native target
                targets.append(
                    replace(
                        _target_from_executable(strategy, projected, symbol=symbol),
                        market_projection=True,
                        projection_source=(f"{authored.symbol} {_tf(authored.trigger_timeframe)}"),
                    )
                )
                if len(targets) >= limit:
                    return tuple(targets)
    return tuple(targets)


def _fair_share(
    native: list[PaperScanTarget], limit: int, *, rotation: int = 0
) -> tuple[PaperScanTarget, ...]:
    """Keep ``limit`` exact scopes, taking one per symbol in turn.

    A plain ``native[:limit]`` fills the cap symbol by symbol, so the last symbols on
    the watchlist got no scans at all when more strategies were enabled than the cap.
    ``rotation`` (a counter, one step per load) moves the starting scope inside each
    symbol and the starting symbol, so over consecutive loads every scope is scanned.
    The result keeps the original order.
    """

    queues: dict[str, list[int]] = {}
    for index, target in enumerate(native):
        queues.setdefault(target.symbol, []).append(index)
    ordered = list(queues.values())
    if ordered:
        start = rotation % len(ordered)
        ordered = ordered[start:] + ordered[:start]
    ordered = [q[rotation % len(q) :] + q[: rotation % len(q)] for q in ordered]
    picked: set[int] = set()
    while len(picked) < limit:
        for queue in ordered:
            if queue and len(picked) < limit:
                picked.add(queue.pop(0))
    return tuple(target for index, target in enumerate(native) if index in picked)


def _tf(value: object) -> str:
    return str(getattr(value, "value", value))


def _target_from_executable(
    strategy: UserStrategy,
    executable: ExecutableStrategyPolicy,
    *,
    symbol: str,
) -> PaperScanTarget:
    return PaperScanTarget(
        organization_id=executable.organization_id,
        user_id=strategy.user_id,
        strategy_id=executable.strategy_id,
        strategy_version_id=executable.strategy_version_id,
        compiled_setup_definition_id=executable.compiled_setup_definition_id,
        compiled_content_hash=executable.compiled_content_hash,
        fusion_policy_version=str(executable.fusion_policy.policy_version),
        symbol=symbol.strip().upper(),
        timeframe=executable.authored_spec.trigger_timeframe,
    )

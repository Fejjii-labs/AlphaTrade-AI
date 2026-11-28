"""Bounded tenant reads and explicit library template creation. No provider calls."""

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.db.models import JournalTrade, UserStrategy, UserStrategyVersion
from app.db.strategy_brain import BrainSetupEventRow, BrainSetupRow
from app.repositories.watcher_watchlist import WatcherWatchlistRepository
from app.schemas.common import JournalTradeStatus, StrategyId, StrategyLifecycleState
from app.schemas.nested_continuation import (
    NESTED_KIND,
    NestedContinuationSpec,
    StrategyBrainDefinition,
)
from app.schemas.strategy_library import StrategyCard, UserStrategyCreate
from app.services.canonical_serialization import canonical_sha256
from app.services.display_names import strategy_label
from app.services.strategy_library_service import StrategyLibraryService
from app.services.strategy_versioning import StrategyVersioningService
from app.strategy_brain.dline.contracts import DLINE_KIND, DlineSpec
from app.strategy_brain.dline.live import DLINE_LIVE_KIND, DlineLiveSpec
from app.strategy_brain.records import NESTED_FAMILY, aware
from app.strategy_brain.sfp.contracts import SFP_KIND, SfpSpec

BrainFamily = Literal["nested_continuation", "sfp", "d_line"]


TemplateSpec = NestedContinuationSpec | SfpSpec | DlineSpec | DlineLiveSpec


def template_name(spec: TemplateSpec) -> str:
    """Clean library name for a template: "D-line BTCUSDT short 30m" (no hash)."""
    family_name = (
        "D-line"
        if isinstance(spec, (DlineSpec, DlineLiveSpec))
        else "SFP"
        if isinstance(spec, SfpSpec)
        else "Nested"
    )
    return f"{family_name} {spec.symbol} {spec.direction.value} {spec.trigger_timeframe.value}"


def legacy_template_name(spec: TemplateSpec) -> str:
    """Name rows created before 28 Nov 2026 carry: the clean name plus a spec hash."""
    signature = canonical_sha256(spec.model_dump(mode="json"))[:12]
    return f"{template_name(spec)} {signature}"


def find_template(
    session: Session, *, organization_id: UUID, user_id: UUID, spec: TemplateSpec
) -> tuple[str, UserStrategy | None, UserStrategyVersion | None]:
    """Resolve the library row for ``spec`` without renaming anything.

    Returns ``(name, strategy, version)``: the row whose selected version equals the
    spec (``version`` set), else the first same-name row that differs (``version`` None,
    a conflict) and the free name a new template would get. Identity is the stored spec,
    so the name needs no hash; a second variant gets a plain counter, "... (2)".
    """
    base = template_name(spec)
    payload = spec.model_dump(mode="json")
    rows = list(
        session.scalars(
            select(UserStrategy)
            .where(
                UserStrategy.organization_id == organization_id,
                UserStrategy.user_id == user_id,
                or_(
                    UserStrategy.name.in_((base, legacy_template_name(spec))),
                    UserStrategy.name.like(f"{base} (%)"),
                ),
            )
            .order_by(UserStrategy.created_at, UserStrategy.id)
        )
    )
    versioning = StrategyVersioningService(session)
    for row in rows:
        version = versioning.selected_version(row)
        if version is not None and version.pattern_spec == payload:
            return row.name, row, version
    taken = {row.name for row in rows}
    name = next(
        candidate
        for candidate in (base, *(f"{base} ({n})" for n in range(2, len(taken) + 3)))
        if candidate not in taken
    )
    return name, (rows[0] if rows else None), None


def create_template(
    session: Session,
    *,
    organization_id: UUID,
    user_id: UUID,
    spec: TemplateSpec,
) -> dict[str, Any]:
    name, existing, version = find_template(
        session, organization_id=organization_id, user_id=user_id, spec=spec
    )
    sfp = isinstance(spec, SfpSpec)
    if existing is not None and version is not None:
        latest = StrategyVersioningService(session).latest_lifecycle_event_for_version(version.id)
        return {
            "strategy_id": existing.id,
            "version_id": version.id,
            "version": version.version,
            "lifecycle": latest.new_state.value if latest else "draft",
            "execution_permission": "none"
            if isinstance(spec, DlineSpec)
            else "existing_paper_gates_only",
            "parameters": spec.parameters.model_dump(mode="json"),
        }
    card = StrategyCard(
        strategy_name=name,
        asset_universe=[spec.symbol],
        timeframes=[spec.trigger_timeframe],
        entry_conditions=["Closed break of the impulse extreme after a controlled pullback"],
        confirmation_conditions=["Causal confirmed pullback pivot; fresh closed OHLCV"],
        invalidation=["Structural failure or maximum retracement"],
        stop_loss=["Controlled pullback extreme"],
        take_profit_plan=["Measured impulse; 3R/4R only when supported, never forced"],
        position_sizing=["Existing paper risk sizing and canonical limits"],
        brain=StrategyBrainDefinition(
            family="nested_continuation",
            structure_conditions=["impulse", "controlled pullback", "closed continuation"],
            setup_conditions=[
                "Required evidence AVAILABLE",
                "immutable explicitly approved version",
            ],
        ),
    )
    if sfp:
        card = card.model_copy(
            update={
                "entry_conditions": [
                    "Closed break of reclaim extreme after a causal structural sweep"
                ],
                "confirmation_conditions": ["Confirmed reclaim; fresh final canonical OHLCV"],
                "invalidation": ["Failed reclaim, breakout or structural failure"],
                "stop_loss": [
                    "Beyond the sweep extreme by the larger of the configured stop buffer, "
                    "ticks, and ATR multiple; paper only"
                ],
                "take_profit_plan": [
                    "Nearest known opposing structure; invalid geometry is refused"
                ],
                "brain": StrategyBrainDefinition(
                    family="sfp",
                    market_regime="structural liquidity sweep and reclaim",
                    structure_conditions=[
                        "important high or low",
                        "sweep",
                        "reclaim",
                        "confirmation",
                    ],
                    setup_conditions=["Required evidence AVAILABLE", "immutable approved version"],
                    alert_rules=[],
                ),
            }
        )
    if isinstance(spec, DlineSpec):
        card = card.model_copy(
            update={
                "entry_conditions": ["Closed close beyond a confirmed pivot-fitted D-line"],
                "confirmation_conditions": ["Closed canonical candles; causal HTF bias"],
                "invalidation": ["Structural low/high or broken parent trendline"],
                "stop_loss": ["Recent confirmed swing; intact Nested 2 overrides"],
                "take_profit_plan": ["Fib plus sourced levels; research reference only"],
                "position_sizing": ["Research risk fraction <= 3%; no orders"],
                "brain": StrategyBrainDefinition(
                    family="d_line",
                    structure_conditions=["confirmed pivots", "closed break"],
                    setup_conditions=["draft research only"],
                    alert_rules=[],
                    execution_constraints=["draft_only", "no_execution_capability"],
                    learning_notes=["No automated OB/POC provider in v1."],
                ),
            }
        )
    if isinstance(spec, DlineLiveSpec):
        p = spec.parameters
        card = card.model_copy(
            update={
                "entry_conditions": [
                    "Candle body close beyond a 2-3 touch trendline (wicks do not count)",
                    f"Entry mode {p.entry_mode}: {p.breakout_fraction} at the breakout "
                    f"(next open), rest as a limit at the line for {p.retest_expiry_bars} bars",
                ],
                "confirmation_conditions": [
                    "Closed candles only; line frozen at the trigger",
                    f"Slope {p.ideal_angle_degrees} +/- {p.angle_tolerance_degrees} degrees "
                    "(ATR-normalized)",
                    f"{spec.htf_timeframe.value} structure: higher highs/lows for longs, "
                    "lower highs/lows for shorts",
                ],
                "invalidation": [
                    "Structure stop hit on the first attempt ends the line",
                    f"Max {p.max_attempts_per_line} attempts; a second only after a break-even "
                    "close following TP1",
                ],
                "stop_loss": ["Beyond the structure low (long) / high (short)"],
                "take_profit_plan": [
                    f"TP1 {p.tp1_fraction} at {p.tp1_distance_fraction} of the way to the "
                    "structure extreme, then stop to break-even plus fees",
                    f"TP2 {p.tp2_fraction} at the structure extreme; "
                    f"TP3 {p.tp3_fraction} at the {spec.htf_timeframe.value} swing; "
                    f"runner {p.runner_fraction}",
                    f"Reward/risk to TP2 at least {p.minimum_reward_risk}",
                ],
                "position_sizing": ["Governed BloFin demo risk v2 sizing; demo only"],
                "brain": StrategyBrainDefinition(
                    family="d_line",
                    structure_conditions=["trendline touches", "body close", "HTF structure"],
                    setup_conditions=["Required evidence AVAILABLE", "immutable approved version"],
                    alert_rules=[],
                    execution_constraints=["blofin_demo_only", "demo_data_mode_required"],
                ),
            }
        )
    strategy = StrategyLibraryService(session).create(
        UserStrategyCreate(
            organization_id=organization_id,
            user_id=user_id,
            name=card.strategy_name,
            setup_type=StrategyId.D_LINE
            if isinstance(spec, (DlineSpec, DlineLiveSpec))
            else StrategyId.SFP
            if sfp
            else StrategyId.NESTED_CONTINUATION,
            card=card,
            pattern_spec=spec.model_dump(mode="json"),
        )
    )
    row = session.get(UserStrategy, strategy.id)
    assert row is not None
    version = StrategyVersioningService(session).selected_version(row)
    assert version is not None
    return {
        "strategy_id": strategy.id,
        "version_id": version.id,
        "version": version.version,
        "lifecycle": "draft",
        "execution_permission": "none",
        "parameters": spec.parameters.model_dump(mode="json"),
    }


def setup_view(session: Session, row: BrainSetupRow, *, now: datetime) -> dict[str, Any]:
    payload = dict(row.payload)
    payload["family"] = payload.get("family") or NESTED_FAMILY
    observed = aware(row.observed_at)
    timeframe = payload.get("timeframe", "15m")
    from app.market_contracts.identity import interval_timedelta
    from app.schemas.common import Timeframe

    fresh_until = observed + interval_timedelta(Timeframe(timeframe))
    availability = "AVAILABLE"
    if payload.get("family") == "sfp":
        evidence_end = datetime.fromisoformat(payload["evidence_close_at"])
        fresh_until = (
            evidence_end
            + interval_timedelta(Timeframe(timeframe)) * payload["required_evidence_max_age_bars"]
        )
        availability = payload.get("required_evidence", "MISSING")
    fresh = observed <= now < fresh_until and availability == "AVAILABLE"
    quality = "AVAILABLE" if fresh else availability if availability != "AVAILABLE" else "STALE"
    expired = now >= aware(row.expires_at)
    journal = None
    if row.journal_trade_id:
        trade = session.scalar(
            select(JournalTrade).where(
                JournalTrade.id == row.journal_trade_id,
                JournalTrade.organization_id == row.organization_id,
            )
        )
        if trade:
            journal = {
                "id": str(trade.id),
                "status": trade.status.value,
                "net_pnl": str(trade.net_pnl) if trade.net_pnl is not None else None,
            }
    return {
        **payload,
        "setup_id": str(row.id),
        "symbol": row.symbol,
        "display_name": strategy_label(
            family=payload["family"],
            symbol=row.symbol,
            direction=payload.get("direction"),
            timeframe=timeframe,
        ),
        "state": "EXPIRED"
        if expired and row.state not in {"COMPLETED", "INVALIDATED"}
        else row.state,
        "freshness": quality,
        "fresh_until": fresh_until.isoformat(),
        "data_quality": quality,
        "evidence": {
            **payload.get("evidence", {}),
            "closed_ohlcv": quality,
            "volume": quality,
        },
        "observed_at": observed.isoformat(),
        "expires_at": aware(row.expires_at).isoformat(),
        "journal": journal,
        "candidate_id": str(row.candidate_id) if row.candidate_id else None,
        "assessment_id": str(row.assessment_id) if row.assessment_id else None,
        "decision_id": str(row.decision_id) if row.decision_id else None,
        "current_market_claim": False,
        "historical_expectancy": "insufficient_history",
    }


# States a setup can only be in after it was confirmed.
_PAST_CONFIRMED = ("CONFIRMED", "TRADE_CANDIDATE", "BLOCKED_BY_RISK", "COMPLETED")


def outcome_counts(session: Session, setups: Select[Any]) -> dict[str, int]:
    """Confirmed, traded and won setups among ``setups``; read-only.

    Confirmed: the setup reached CONFIRMED (now or before it expired or was invalidated).
    Traded: a journal trade is linked. Won: that trade is closed with net P&L above zero.
    """
    scoped = setups.subquery()
    confirmed_event = (
        select(BrainSetupEventRow.id)
        .where(
            BrainSetupEventRow.setup_id == scoped.c.id,
            BrainSetupEventRow.organization_id == scoped.c.organization_id,
            BrainSetupEventRow.payload["state"].as_string() == "CONFIRMED",
        )
        .exists()
    )
    confirmed = session.scalar(
        select(func.count())
        .select_from(scoped)
        .where(
            or_(
                scoped.c.state.in_(_PAST_CONFIRMED),
                scoped.c.journal_trade_id.is_not(None),
                confirmed_event,
            )
        )
    )
    traded = session.scalar(
        select(func.count()).select_from(scoped).where(scoped.c.journal_trade_id.is_not(None))
    )
    won = session.scalar(
        select(func.count())
        .select_from(scoped)
        .join(
            JournalTrade,
            (JournalTrade.id == scoped.c.journal_trade_id)
            & (JournalTrade.organization_id == scoped.c.organization_id),
        )
        .where(JournalTrade.status == JournalTradeStatus.CLOSED, JournalTrade.net_pnl > 0)
    )
    return {"confirmed": confirmed or 0, "traded": traded or 0, "won": won or 0}


def overview(
    session: Session,
    *,
    organization_id: UUID,
    symbol: str | None = None,
    user_id: UUID | None = None,
    family: BrainFamily | None = None,
    since: datetime | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    config = WatcherWatchlistRepository(session).load(organization_id)
    stmt = select(BrainSetupRow).where(BrainSetupRow.organization_id == organization_id)
    if symbol:
        stmt = stmt.where(BrainSetupRow.symbol == symbol.strip().upper())
    if family:
        # The 20-row bound applies per family, so busy SFP history cannot crowd out Nested.
        stored = func.coalesce(BrainSetupRow.payload["family"].as_string(), NESTED_FAMILY)
        stmt = stmt.where(stored == family)
    if since:
        stmt = stmt.where(BrainSetupRow.observed_at >= aware(since))
    # Total matches before the 20-row bound, so a busy family is counted, not capped.
    setup_count = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = session.scalars(
        stmt.order_by(BrainSetupRow.observed_at.desc(), BrainSetupRow.id).limit(20)
    ).all()
    versions = []
    strategy_query = select(UserStrategy).where(UserStrategy.organization_id == organization_id)
    if user_id is not None:
        strategy_query = strategy_query.where(UserStrategy.user_id == user_id)
    for strategy in session.scalars(strategy_query.order_by(UserStrategy.id).limit(50)):
        version = StrategyVersioningService(session).selected_version(strategy)
        if (
            version is None
            or not version.pattern_spec
            or version.pattern_spec.get("kind")
            not in {NESTED_KIND, SFP_KIND, DLINE_KIND, DLINE_LIVE_KIND}
        ):
            continue
        lifecycle = StrategyVersioningService(session).latest_lifecycle_event_for_version(
            version.id
        )
        approval = (
            lifecycle
            if lifecycle and lifecycle.new_state == StrategyLifecycleState.APPROVED
            else None
        )
        versions.append(
            {
                "strategy_id": str(strategy.id),
                "version_id": str(version.id),
                "version": version.version,
                "name": strategy_label(strategy.name),
                "spec": version.pattern_spec,
                "rules": {
                    key: version.card.get(key, [])
                    for key in ("entry_conditions", "invalidation", "stop_loss", "take_profit_plan")
                },
                "structured_rules": version.structured_rules,
                "research_validation": version.validation_status.value,
                "status": lifecycle.new_state.value if lifecycle else "draft",
                "lifecycle_event_id": str(lifecycle.id) if lifecycle else None,
                "enabled": strategy.enabled,
                "approved_by": str(approval.actor_user_id)
                if approval and approval.actor_user_id
                else None,
                "created_at": aware(version.created_at).isoformat(),
                "created_from": version.change_source.value,
                "execution_permission": "none"
                if version.pattern_spec.get("kind") == DLINE_KIND
                else "blofin_demo_data_mode_only"
                if version.pattern_spec.get("kind") == DLINE_LIVE_KIND
                else "sfp_plan_path_unavailable"
                if version.pattern_spec.get("kind") == SFP_KIND
                else "paper_gates_required",
                "historical_expectancy": "insufficient_history",
            }
        )
    return {
        "watched_symbols": list(config.enabled_symbols()),
        "watchlist_revision": config.revision,
        "strategies": versions,
        "setups": [setup_view(session, row, now=now) for row in rows],
        "setup_count": setup_count,
        "outcomes": outcome_counts(session, stmt),
        "limitations": [
            "Stored observations only; no current conditions inferred.",
            "Stored setup evidence retains its recorded availability; optional current OI, "
            "flow, CVD and book context uses the existing canonical Agent market reader.",
            "Provisional operational proxy; insufficient history; "
            "no Elliott or profitability claim.",
        ],
        "paper_only": True,
    }


def details(session: Session, *, organization_id: UUID, setup_id: UUID) -> dict[str, Any]:
    row = session.scalar(
        select(BrainSetupRow).where(
            BrainSetupRow.id == setup_id, BrainSetupRow.organization_id == organization_id
        )
    )
    if row is None:
        raise NotFoundError("Setup not found.")
    events = session.scalars(
        select(BrainSetupEventRow)
        .where(
            BrainSetupEventRow.setup_id == setup_id,
            BrainSetupEventRow.organization_id == organization_id,
        )
        .order_by(BrainSetupEventRow.occurred_at, BrainSetupEventRow.id)
        .limit(256)
    )
    return {
        **setup_view(session, row, now=datetime.now(UTC)),
        "history": [
            {
                "record_id": str(event.id),
                "kind": event.kind,
                "occurred_at": aware(event.occurred_at).isoformat(),
                "payload": event.payload,
            }
            for event in events
        ],
    }

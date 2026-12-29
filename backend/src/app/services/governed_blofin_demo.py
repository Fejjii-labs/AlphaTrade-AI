"""Canonical confirmed Candidate → authorized, durable BloFin demo execution.

Uses the existing eligibility, risk, plan, approval, reservation, dispatch fence,
immutable fill, Journal and learning authorities. The separate staging arm and
principal pins never grant real execution. SFP requires a separate default-off planning opt-in.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from types import SimpleNamespace
from typing import Literal
from uuid import UUID, uuid5

from sqlalchemy import ColumnElement, String, and_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import ExchangeMode, ExecutionMode, Settings
from app.core.errors import ConflictError
from app.core.execution_credentials import (
    blofin_execution_authorized,
    governed_demo_worker_access_requested,
)
from app.db.models import (
    AuditLog,
    BotRiskSettings,
    ExecutionAccount,
    ExecutionCommand,
    ExecutionFillFact,
    ExecutionProjection,
    ExecutionReceipt,
    GovernedDemoLifecycleResolution,
    JournalTrade,
    KillSwitchState,
    Membership,
    TradePlanRevision,
    UserStrategy,
    UserStrategyVersion,
    VenueSubmitEffect,
)
from app.db.position_exit_events import PositionExitEventRow
from app.evidence_pipeline.types import AssembledCanonicalEvidence
from app.experiments.governed_context import GovernedExperimentContext
from app.experiments.native_producer import BloFinNativeOutcomeProducer
from app.market_contracts.enums import VenueId
from app.providers.exchange.blofin_activity import BloFinActivityProvider
from app.providers.exchange.demo_preflight import failure_diagnostics
from app.providers.exchange.demo_reconciliation import venue_order_trace
from app.providers.exchange.factory import build_blofin_client
from app.providers.exchange.governed_blofin import (
    CONFIGURED_DEMO_MARGIN_ASSUMPTION,
    DemoFill,
    DemoOrderEvidence,
    DemoVenueSnapshot,
    GovernedBloFinDemoProvider,
    demo_plan_leverage,
)
from app.providers.exchange.governed_blofin_exit import DemoPositionLineageError
from app.providers.exchange.governed_blofin_limit import (
    VenueLimit,
    attached_stop_entry,
    limit_inputs,
    limit_price,
    limit_sized_contracts,
    venue_limit,
)
from app.providers.exchange.governed_blofin_trigger import trigger_client_order_id, venue_trigger
from app.providers.exchange.mapping import to_blofin_inst_id
from app.repositories.journal_trades import JournalTradeRepository
from app.runtime.canonical import ProductionCanonicalRuntime
from app.schemas.approval import ApprovalDecisionRequest
from app.schemas.common import (
    ApprovalAction,
    MembershipRole,
    PaperAlertSeverity,
    PaperAlertType,
    Timeframe,
    TradeDirection,
)
from app.schemas.execution_protocol import (
    ExecutionCommandOutcome,
    ExecutionReceiptState,
    VenueSendDisposition,
    VenueSubmitEffectState,
)
from app.schemas.risk import KillSwitchMutationRequest
from app.schemas.trade_plan import (
    AuthorizationChannel,
    AuthorizationState,
    EntrySide,
    TradePlanRevisionCreate,
)
from app.schemas.trade_plan import TradePlanRevision as PlanRevision
from app.schemas.trade_plan import TradePlanRevision as PlanSchema
from app.security.tenant import TenantContext
from app.services.approval_service import (
    CHANNEL_MISMATCH_REASON,
    ApprovalService,
    human_execution_refused,
    revoke_leftover_autonomous_authorizations,
    stored_issuance_matches,
)
from app.services.audit_service import AuditService
from app.services.automated_paper_loop import (
    AutomatedPaperLoop,
    AutomatedPaperLoopProof,
    _eligibility_command,
    _execute_request,
    _fill_id,
    _missing_stored_plan_proof,
    _plan_terms,
    _proof,
    _stored_plan_execution_refusal,
)
from app.services.autonomous_trading import RiskLimitSnapshot
from app.services.canonical_execution_journal import canonical_planned_targets
from app.services.canonical_paper_execution import CanonicalPaperExecutionService
from app.services.canonical_serialization import canonical_sha256
from app.services.demo_account_history import has_demo_entry_history
from app.services.demo_close_requests import (
    OWNER_CLOSE_EXIT_REASON,
    DemoCloseState,
    demo_close_state,
    record_demo_close_event,
)
from app.services.demo_data_mode import demo_data_mode_enabled
from app.services.demo_ladder_telegram import (
    demo_ladder_pages_enabled,
    ladder_update,
    queue_demo_ladder_update_telegram,
)
from app.services.demo_leverage_config import DemoLeverageConfig
from app.services.demo_lifecycle_resolution import resolve_verified_demo_exit
from app.services.demo_risk_v2 import (
    demo_family_risk,
    demo_grade_risk,
    demo_stop_sized_contracts,
    dline_risk_note,
    enforce_demo_equity_stop,
    family_risk_payload,
    note_demo_equity_read_ok,
    plan_family_risk_percent,
    report_demo_equity_unreadable,
    sfp_risk_note,
    valid_demo_equity,
)
from app.services.demo_trade_telegram import (
    DEMO_TRADE_CLOSED,
    DEMO_TRADE_OPENED,
    OPEN_PAGE_DUE,
    OPEN_PAGE_SENT,
    demo_trade_pages_enabled,
    open_page_sent_recorder,
    open_page_steps,
    queue_demo_trade_closed_telegram,
    queue_demo_trade_opened_telegram,
    record_open_page_due,
    strategy_family_name,
)
from app.services.execution_claim import ExecutionClaimHooks
from app.services.execution_service import ExecutionService
from app.services.paper_alert_service import PaperAlertService
from app.services.partial_exits.demo import (
    OWNER_CLOSE_REASON,
    STOP_ONLY_HOLD_REASONS,
    DemoExitRecord,
    DemoExitStore,
    DemoLadderPosition,
    DemoStepReport,
    GovernedDemoPartialExitManager,
    OwnerPartialTarget,
    OwnerStopTarget,
    protect_unsplittable_position,
)
from app.services.partial_exits.demo_wiring import (
    OPERATOR_HOLD_REASONS,
    OWNER_CLOSE_REFUSALS,
    PositionExitDemoStore,
    demo_entry_terms,
    demo_ladder_hold_reason,
)
from app.services.partial_exits.flags import BLOFIN_DEMO_VENUE, partial_exits_enabled
from app.services.partial_exits.ladder import LadderRefusal
from app.services.partial_exits.paper_terms import PartialExitTerms
from app.services.partial_exits.position import rebuild_position_state
from app.services.planned_reward_risk import PlannedRewardRiskError, planned_reward_risk
from app.services.risk.kill_switch import KillSwitchService
from app.services.risk.settings_service import RiskSettingsService
from app.services.safety_epoch import SafetyEpochService
from app.services.venue_submit_dispatcher import VENUE_ABSENCE_MARGIN, VenueSubmitDispatcher
from app.signal_fusion.action_eligibility import (
    ActionEligibilityCommand,
    MarketActionEvidence,
    PaperExecutionConfiguration,
)
from app.signal_fusion.assessment import SetupAssessment
from app.signal_fusion.candidate import Candidate
from app.signal_fusion.evidence_window import CanonicalEvidenceWindowV1
from app.signal_fusion.ports import Clock
from app.signal_fusion.strategy_evaluation_policy import ExecutableStrategyPolicy
from app.workers.watcher_paper_targets import PaperScanTarget

RECONCILE_WINDOW = 20  # unresolved demo commands reconciled per cycle, oldest first
logger = logging.getLogger(__name__)
DEMO_POLICY = "governed-blofin-demo/v1"
# Slippage allowance (bps) added on both sides of the authorized entry zone; equal to
# the plan's send-time quote bound (slippage_policy.maximum_bps). The plan is sized
# at the widened edge, so any fill inside the zone stays within its risk budget.
DEMO_ENTRY_ZONE_ALLOWANCE_BPS = Decimal("10")
_NAMESPACE = UUID("c44ea7de-0008-4000-8000-a070e1100001")
# Demo book quotes are action evidence for 10 seconds.
_DEMO_QUOTE_TTL = timedelta(seconds=10)
# A preflight book received longer ago than this (local monotonic seconds) is
# read again right before eligibility.
_DEMO_QUOTE_REFRESH_AFTER_SECONDS = 2.0
# Fee and slippage allowances, each a fraction of the worse-price notional. The
# claim reserves notional plus both, so sizing keeps the sum within headroom.
_DEMO_FEE_ALLOWANCE_RATE = Decimal("0.001")
_DEMO_SLIPPAGE_ALLOWANCE_RATE = Decimal("0.001")


def _demo_risk_snapshot(
    session: Session,
    target: PaperScanTarget,
    plan: object,
    intent: object,
) -> RiskLimitSnapshot | None:
    """Build the account limit snapshot, or None when it cannot be verified."""

    from decimal import Decimal

    from sqlalchemy import select

    from app.db.models import AccountRiskAccountingState
    from app.services.audit_service import AuditService
    from app.services.risk.settings_service import RiskSettingsService

    account_id = getattr(plan, "account_id", None)
    organization_id = getattr(target, "organization_id", None)
    user_id = getattr(target, "user_id", None)
    if account_id is None or organization_id is None or user_id is None:
        return None
    row = session.scalar(
        select(AccountRiskAccountingState).where(
            AccountRiskAccountingState.organization_id == organization_id,
            AccountRiskAccountingState.account_id == account_id,
        )
    )
    if row is None:
        settings = RiskSettingsService(session, AuditService(session)).get(
            organization_id=organization_id,
            user_id=user_id,
        )
        if settings.daily_loss_limit is None:
            return None
        max_notional = settings.default_account_balance
        max_daily_loss = settings.daily_loss_limit
        max_slots = int(settings.max_trades_per_day)
        reserved_notional = Decimal("0")
        reserved_daily_loss = Decimal("0")
        reserved_slots = 0
        actual_notional = Decimal("0")
        actual_daily_loss = Decimal("0")
        actual_trades = 0
        symbol_reserved: dict[str, str] = {}
        symbol_actual: dict[str, str] = {}
        daily_locked = False
        max_symbol = max_notional
    else:
        max_notional = row.max_notional
        max_daily_loss = row.max_daily_loss
        max_symbol = row.max_symbol_notional
        if max_daily_loss >= max_notional:
            return None
        max_slots = int(row.max_trade_slots)
        reserved_notional = row.reserved_notional
        reserved_daily_loss = row.reserved_daily_loss
        reserved_slots = int(row.reserved_trade_slots)
        actual_notional = row.actual_notional
        actual_daily_loss = row.actual_daily_loss
        actual_trades = int(row.actual_trade_count)
        symbol_reserved = {
            str(key): str(value) for key, value in dict(row.symbol_reserved or {}).items()
        }
        symbol_actual = {
            str(key): str(value) for key, value in dict(row.symbol_actual or {}).items()
        }
        daily_locked = bool(row.daily_locked)
    return RiskLimitSnapshot(
        max_notional=max_notional,
        max_daily_loss=max_daily_loss,
        max_symbol_notional=max_symbol,
        max_trade_slots=max_slots,
        pending_notional=intent.pending_notional,  # type: ignore[attr-defined]
        proposed_loss=intent.daily_loss,  # type: ignore[attr-defined]
        instrument=str(intent.instrument),  # type: ignore[attr-defined]
        reserved_notional=reserved_notional,
        reserved_daily_loss=reserved_daily_loss,
        reserved_trade_slots=reserved_slots,
        actual_notional=actual_notional,
        actual_daily_loss=actual_daily_loss,
        actual_trade_count=actual_trades,
        symbol_reserved=symbol_reserved,
        symbol_actual=symbol_actual,
        daily_locked=daily_locked,
        trade_slots=int(intent.trade_slots),  # type: ignore[attr-defined]
        execution_venue=str(getattr(plan, "execution_venue", "") or "") or None,
    )


def demo_remaining_total_exposure(
    session: Session,
    *,
    organization_id: UUID,
    user_id: UUID,
    account_id: UUID,
) -> Decimal:
    """Total-exposure headroom the claim predicate will allow for this account.

    Same source as the claim: the account's risk-accounting row, or the risk
    settings default when no row exists yet (the claim creates it from those).
    """

    from app.db.models import AccountRiskAccountingState
    from app.services.audit_service import AuditService
    from app.services.risk.settings_service import RiskSettingsService

    row = session.scalar(
        select(AccountRiskAccountingState).where(
            AccountRiskAccountingState.organization_id == organization_id,
            AccountRiskAccountingState.account_id == account_id,
        )
    )
    if row is None:
        return (
            RiskSettingsService(session, AuditService(session))
            .get(organization_id=organization_id, user_id=user_id)
            .default_account_balance
        )
    return row.max_notional - row.reserved_notional - row.actual_notional


def demo_posture_refusal(settings: Settings) -> str | None:
    if not governed_demo_worker_access_requested(settings):
        return "governed_demo_disarmed"
    if not blofin_execution_authorized(settings):
        return "governed_demo_credential_gate_closed"
    return None


def governed_demo_autonomous_gate(settings: object) -> tuple[bool, str | None]:
    """Split the existing governed approval from autonomous auto-approval.

    A clean OFF resolution keeps the pre-existing API-channel approval. That
    path is not an AUTONOMOUS approval and does not use the unverified-ledger
    guard. A verified BloFin-demo mode uses the autonomous approval, which
    still fails closed when risk limits are unverified. Any other resolution
    refuses before either path.
    """

    from app.services.autonomous_trading import AutonomousMode, resolve_autonomous_mode

    resolution = resolve_autonomous_mode(settings)
    if resolution.refusal is not None:
        return False, resolution.refusal
    if resolution.mode is AutonomousMode.BLOFIN_DEMO:
        return True, None
    if resolution.mode is AutonomousMode.OFF:
        return False, None
    return False, "autonomous_mode_mismatch"


def _resolved_lifecycle(session: Session, command: ExecutionCommand) -> str | None:
    resolved = session.scalar(
        select(GovernedDemoLifecycleResolution).where(
            GovernedDemoLifecycleResolution.command_id == command.id,
            GovernedDemoLifecycleResolution.organization_id == command.organization_id,
            GovernedDemoLifecycleResolution.account_id == command.account_id,
            GovernedDemoLifecycleResolution.user_id == command.user_id,
            GovernedDemoLifecycleResolution.revision_id == command.revision_id,
        )
    )
    if resolved is None:
        return None
    if canonical_sha256(resolved.evidence_payload) != resolved.content_hash:
        return "demo_lifecycle_integrity_operator_hold"
    return "demo_closed_reconciled"


def demo_leverage_write_allowed(settings: object) -> bool:
    """Automatic demo leverage writes: explicit flag AND a staging/local environment.

    A production environment (including a production demo profile) never
    writes leverage until the owner approves extending it. Without the write the
    snapshot still requires the configured leverage, so a mismatch blocks.
    """

    from app.core.config import Environment

    if getattr(settings, "governed_demo_auto_leverage_write_enabled", False) is not True:
        return False
    return getattr(settings, "environment", None) in {Environment.STAGING, Environment.LOCAL}


def binding_demo_leverage_config(
    config: DemoLeverageConfig, settings: object
) -> DemoLeverageConfig | None:
    """The configured leverage the loop must use, or None for the existing leverage.

    Binding when the app may write it, or when the owner saved a setting (an
    account value or a per-coin override). Otherwise the loop trades at the demo
    account's existing leverage and margin mode, read only (#424).
    """

    if demo_leverage_write_allowed(settings) or config.source != "default":
        return config
    return None


def _journal_leverage_write(
    session: Session,
    *,
    organization_id: object,
    user_id: object,
    applied: object,
) -> None:
    """Audit a confirmed demo leverage write with previous and new values."""

    from uuid import uuid4

    from app.schemas.audit import AuditRecordCreate
    from app.schemas.common import AuditEventType

    if not isinstance(applied, dict):
        return
    try:
        AuditService(session).record(
            AuditRecordCreate(
                request_id=f"demo-leverage-{uuid4()}",
                trace_id=f"demo-leverage-{uuid4()}",
                event_type=AuditEventType.DEMO_LEVERAGE_APPLIED,
                resource_type="blofin_demo_leverage",
                resource_id=str(applied.get("inst_id", "")),
                organization_id=organization_id,
                user_id=user_id,
                metadata={str(k): str(v) for k, v in applied.items()},
            )
        )
        session.commit()
    except Exception:
        session.rollback()
        logger.warning("Demo leverage write succeeded but the audit journal failed.")


def _demo_post_fill_liquidation(provider: object, plan: object, fill_price: Decimal) -> str | None:
    """Compare the open position's liquidation price with the stop. No order write.

    A flat account has nothing to compare. An open position without a price,
    or a price through the stop, returns a reason and does not close the trade.
    """

    from app.providers.exchange.governed_blofin import GovernedBloFinDemoProvider
    from app.schemas.trade_plan import EntrySide
    from app.schemas.trade_plan import TradePlanRevision as PlanSchema
    from app.services.risk_policy.decision import post_fill_recheck
    from app.services.risk_policy.plan_sizing import PAPER_CONSERVATIVE_MAINTENANCE_TIERS

    if not isinstance(provider, GovernedBloFinDemoProvider) or not isinstance(plan, PlanSchema):
        return "demo_post_fill_liquidation_unreadable"
    try:
        liquidation = provider.read_open_liquidation(inst_id=plan.execution_instrument)
    except Exception:
        return "demo_post_fill_liquidation_unreadable"
    if liquidation is None:
        return None
    direction = "long" if plan.side is EntrySide.BUY else "short"
    from app.services.demo_leverage_config import LIQUIDATION_STOP_DISTANCE_MULTIPLE

    stop_price = plan.risk_and_exits.stop.value
    stop_distance = abs(fill_price - stop_price)
    through = (direction == "long" and liquidation >= stop_price) or (
        direction == "short" and liquidation <= stop_price
    )
    if through:
        return "demo_post_fill_liquidation_inside_stop"
    if (
        plan.risk_and_exits.margin_assumption_id == "configured-demo-leverage"
        and abs(fill_price - liquidation) < stop_distance * LIQUIDATION_STOP_DISTANCE_MULTIPLE
    ):
        return "demo_post_fill_liquidation_inside_buffer"
    outcome = post_fill_recheck(
        fill_price=fill_price,
        stop_distance=abs(fill_price - plan.risk_and_exits.stop.value),
        atr=None,
        leverage=plan.risk_and_exits.leverage,
        notional=fill_price,
        margin_mode="isolated",
        tiers=PAPER_CONSERVATIVE_MAINTENANCE_TIERS,
        direction=direction,
        stop_price=plan.risk_and_exits.stop.value,
        observed_liquidation_price=liquidation,
    )
    if outcome.exchange_write_attempted or outcome.accepted:
        return None
    return "demo_post_fill_liquidation_inside_stop"


def _alert_liquidation_unreadable(session: Session, command: ExecutionCommand) -> None:
    """Warning alert: configured-plan fill whose venue liqPrice is unreadable.

    No hold and no close (cross positions may omit liqPrice and the pre-trade
    liquidation gate already ran). The alert is stored and shown in the UI; an
    alert failure only logs, it never blocks reconciliation.
    """

    try:
        PaperAlertService(session, audit_service=AuditService(session)).create(
            organization_id=command.organization_id,
            user_id=command.user_id,
            alert_type=PaperAlertType.DEMO_LIQUIDATION_UNREADABLE,
            severity=PaperAlertSeverity.WARNING,
            message=(
                "BloFin demo liquidation price was missing or unreadable after a fill. "
                "No hold and no automatic close; check the position on the venue."
            ),
            dedup_key=f"demo_liquidation_unreadable:{command.organization_id}:{command.id}",
            metadata={"command_id": str(command.id), "auto_close": False},
        )
        session.commit()
    except Exception:
        session.rollback()
        logger.warning("BloFin demo liquidation-unreadable alert failed; command_id=%s", command.id)


def _read_demo_funding(provider: object, symbol: str) -> Decimal | None:
    """Verified funding print, or None so the sizer uses the documented floor.

    A missing method or a failed GET is not a live rate. The mock fallback
    inside the public market-data provider is not called from here.
    """

    reader = getattr(provider, "read_funding_rate", None)
    if reader is None:
        return None
    try:
        rate = reader(symbol=symbol)
    except Exception:
        return None
    if isinstance(rate, Decimal) and rate.is_finite():
        return rate
    return None


def _alert_liquidation_through_stop(
    session: Session, command: ExecutionCommand, *, kill_switch_armed: bool
) -> None:
    """Loud alert on the existing notification path. Does not close or reduce.

    Telegram stays off unless it was already enabled. This records a critical
    alert and would deliver only through that existing, default-off path.
    """

    armed = "The kill switch is armed." if kill_switch_armed else "The kill switch is not armed."
    PaperAlertService(session, audit_service=AuditService(session)).create(
        organization_id=command.organization_id,
        user_id=command.user_id,
        alert_type=PaperAlertType.DEMO_LIQUIDATION_THROUGH_STOP,
        severity=PaperAlertSeverity.CRITICAL,
        message=(
            "LIQUIDATION INSIDE STOP OR BUFFER: BloFin demo liquidation price breaches "
            f"the stop or its 2x buffer after a fill. {armed} No automatic close "
            "or reduction. Operator action required."
        ),
        dedup_key=(f"demo_liquidation_through_stop:{command.organization_id}:{command.id}"),
        metadata={"command_id": str(command.id), "auto_close": False},
    )


def _demo_calculation_inputs(
    *,
    raw: Decimal,
    quantity: Decimal,
    grade: object,
    grade_cap: Decimal | None,
    family_risk: Decimal | None = None,
    family: str = "sfp",
) -> list[dict[str, object]]:
    """Lot rounding, the grade that sized a profile plan and an SFP/D-line family risk."""

    from app.services.risk_policy.plan_sizing import profile_sizing_grade_payload
    from app.services.risk_policy.profile import Grade

    inputs: list[dict[str, object]] = [
        {
            "name": "rounded_contract_quantity",
            "input_value": raw,
            "result_value": quantity,
            "unit": "CONTRACTS",
            "formula_id": "floor-to-venue-lot",
            "formula_version": "1",
            "precision": 12,
            "rounding_mode": "ROUND_FLOOR",
            "conservative_remainder": raw - quantity,
        }
    ]
    if isinstance(grade, Grade) and isinstance(grade_cap, Decimal):
        inputs.append(profile_sizing_grade_payload(grade, grade_cap))
    if family_risk is not None:
        inputs.append(family_risk_payload(family_risk, family=family))
    return inputs


def _widened_zone(
    low: Decimal, high: Decimal, tick: Decimal, *, rate_bps: Decimal = DEMO_ENTRY_ZONE_ALLOWANCE_BPS
) -> tuple[Decimal, Decimal]:
    """The entry zone plus the slippage allowance, rounded inward to the venue tick.

    Fills land on ticks, so rounding inward drops no fill within the allowance; the
    stored prices, and the amounts derived from them, keep the venue's precision.
    A tick wider than the allowance leaves the zone at [low, high].
    """
    rate = rate_bps / Decimal("10000")
    lower = (low * (1 - rate) / tick).to_integral_value(rounding=ROUND_CEILING) * tick
    upper = (high * (1 + rate) / tick).to_integral_value(rounding=ROUND_FLOOR) * tick
    # Book levels are on the tick, so this never binds today; an off-tick input
    # must still never shrink the zone below the observed prices.
    return min(lower, low), max(upper, high)


def demo_action_evidence(
    market: MarketActionEvidence,
    snapshot: DemoVenueSnapshot,
    *,
    window: timedelta = _DEMO_QUOTE_TTL,
) -> MarketActionEvidence:
    """Action-time evidence from the demo book.

    The scan quote passed its own freshness gate before preflight and stays the
    evidence price for the basis check. The executable price and the 10s
    action window come from the demo book read just before eligibility, so a
    scan quote that aged during preflight does not block a fresh demo quote.
    """
    return MarketActionEvidence(
        venue_state_id=uuid5(
            _NAMESPACE,
            f"demo:{snapshot.instrument}:{snapshot.price}:{snapshot.observed_at.isoformat()}",
        ),
        evidence_venue=market.evidence_venue,
        execution_venue=VenueId.BLOFIN,
        evidence_price=market.evidence_price,
        execution_price=snapshot.price,
        required_action_evidence_fresh=True,
        basis_fresh=True,
        action_evidence_valid_until=snapshot.observed_at + window,
        symbol=market.symbol,
    )


def profile_liquidation_hold(*, liquidation_reason: str, protected: bool) -> tuple[str, bool]:
    """Disposition, and whether the existing kill switch must run.

    An unreadable liquidation read is not labeled as a price through the stop,
    and it arms only when protection is missing. A price through the stop arms
    even when protection is reported attached: that stop cannot fill first.
    The returned flag does not close the position and does not write leverage
    or margin mode.
    """

    if liquidation_reason == "demo_post_fill_liquidation_unreadable":
        return "DEMO_LIQUIDATION_UNREADABLE", not protected
    if liquidation_reason == "demo_post_fill_liquidation_inside_buffer":
        # Buffer only: the stop still fills first. Warn and alert; arm nothing.
        return "DEMO_LIQUIDATION_INSIDE_BUFFER", False
    if liquidation_reason == "demo_post_fill_liquidation_inside_stop":
        return "DEMO_LIQUIDATION_INSIDE_STOP", True
    raise ValueError("Unknown demo liquidation hold.")


class GovernedBloFinDemoLoop(AutomatedPaperLoop):
    """Existing canonical loop with venue-specific evidence and dispatch only."""

    def __init__(
        self,
        runtime: ProductionCanonicalRuntime,
        settings: Settings,
        clock: Clock,
        *,
        provider: GovernedBloFinDemoProvider | None = None,
        experiment_context: GovernedExperimentContext | None = None,
        activity_provider: BloFinActivityProvider | None = None,
        market_source: object | None = None,
    ) -> None:
        # The market source gives SFP, Nested and D-line a fresh evidence quote
        # before the gate, exactly as on the internal paper loop.
        super().__init__(runtime, settings, clock, market_source=market_source)
        self._provider = provider
        self._snapshot: DemoVenueSnapshot | None = None
        self._snapshot_request: dict[str, object] | None = None
        # Local monotonic receipt time of ``_snapshot``. Its observed_at is venue time.
        self._snapshot_received_at: float | None = None
        self._monotonic: Callable[[], float] = time.monotonic
        self._experiment_context = experiment_context
        self._activity_provider = activity_provider
        self._scan_funding_rate: Decimal | None = None
        self._demo_risk_config: BotRiskSettings | None = None
        self._leverage_config: DemoLeverageConfig | None = None
        self._remaining_exposure: Decimal | None = None
        # True when the configured leverage is written only after the plan passes.
        self._leverage_write_pending = False

    def _verified_funding_rate(self) -> Decimal | None:
        rate = self._scan_funding_rate
        if isinstance(rate, Decimal) and rate.is_finite():
            return rate
        return None

    def continue_experiment_setup(
        self,
        session: Session,
        *,
        tenant: TenantContext,
        experiment_id: UUID,
        version_id: UUID,
        variant_key: str,
        target: PaperScanTarget,
        candidate: Candidate,
        assessment: SetupAssessment,
        window: CanonicalEvidenceWindowV1,
        assembled: AssembledCanonicalEvidence,
        policy: ExecutableStrategyPolicy,
        kill_switch_active: bool,
    ) -> AutomatedPaperLoopProof:
        """Explicit internal experiment entry through the existing governed loop.

        Domain start does not call this method and ordinary Watcher scans carry
        no experiment selection. Existing posture/approval/risk gates still apply.
        """
        if (tenant.organization_id, tenant.user_id) != (target.organization_id, target.user_id):
            raise ValueError("Experiment target must belong to its authenticated tenant.")
        context = GovernedExperimentContext(tenant, experiment_id, version_id, variant_key)
        context.require_active(session, self._settings, self._clock.now())
        loop = GovernedBloFinDemoLoop(
            self._runtime,
            self._settings,
            self._clock,
            provider=self._provider,
            experiment_context=context,
            activity_provider=self._activity_provider,
            market_source=self._market_source,
        )
        return loop.continue_confirmed_setup(
            session,
            target=target,
            candidate=candidate,
            assessment=assessment,
            window=window,
            assembled=assembled,
            policy=policy,
            kill_switch_active=kill_switch_active,
        )

    def _posture_refusal(self) -> str | None:
        refusal = demo_posture_refusal(self._settings)
        if refusal is not None:
            return refusal
        _use_autonomous, block = governed_demo_autonomous_gate(self._settings)
        return block

    def _policy_version(self) -> str:
        return DEMO_POLICY

    def _uses_demo_risk_v2(self) -> bool:
        return getattr(self._settings, "risk_model_v2_enabled", False) is True

    def _sfp_risk_percent(self) -> Decimal:
        """GOVERNED_DEMO_SFP_RISK_PERCENT (the SFP forward-test risk per trade)."""

        value = getattr(self._settings, "governed_demo_sfp_risk_percent", None)
        return value if isinstance(value, Decimal) else Decimal("0.25")

    def _dline_risk_percent(self) -> Decimal | None:
        """GOVERNED_DEMO_DLINE_RISK_PERCENT (D-line half size); None = normal risk."""

        value = getattr(self._settings, "governed_demo_dline_risk_percent", None)
        return value if isinstance(value, Decimal) else None

    def _demo_leverage_settings(
        self, session: Session, target: PaperScanTarget
    ) -> DemoLeverageConfig:
        from app.services.demo_leverage_config import (
            DemoLeverageValidationError,
            load_demo_leverage_config,
        )

        if self._uses_demo_risk_v2():
            row = session.get(BotRiskSettings, 1, populate_existing=True)
            if row is None:
                raise DemoLeverageValidationError(
                    "demo_risk_settings_missing", "Demo risk settings are missing."
                )
            self._demo_risk_config = row
            return DemoLeverageConfig(row.leverage, row.margin_mode, "risk_model_v2")
        return load_demo_leverage_config(
            session,
            organization_id=target.organization_id,
            user_id=target.user_id,
            symbol=target.symbol,
        )

    def _check_demo_equity(
        self,
        session: Session,
        organization_id: UUID,
        user_id: UUID,
        account_id: UUID,
        equity: Decimal | None,
    ) -> str | None:
        if equity is None or not valid_demo_equity(equity):
            return "demo_equity_unverified"
        now = self._clock.now()
        from app.services.risk.kill_switch import KillSwitchService

        # Operator activation takes the kill-switch row before any account epoch.
        KillSwitchService(session, AuditService(session), self._settings).get_status(
            organization_id=organization_id
        )
        session.scalar(
            select(KillSwitchState.id)
            .where(KillSwitchState.organization_id == organization_id)
            .with_for_update()
        )
        safety = self._safety(session)
        safety.lock_epoch(organization_id=organization_id, account_id=account_id)
        accounting = safety.lock_risk_accounting(
            organization_id=organization_id,
            account_id=account_id,
            user_id=user_id,
            exposure_unit="USDT",
            now=now,
            roll_demo_daily_loss=True,
        )
        config = session.get(BotRiskSettings, 1, populate_existing=True)
        if config is None:
            session.rollback()
            return "demo_risk_settings_missing"
        if enforce_demo_equity_stop(
            session,
            accounting=accounting,
            user_id=user_id,
            equity=equity,
            threshold=config.daily_stop_pct,
            now=now,
            settings=self._settings,
        ):
            session.commit()
            return "account_equity_stop"
        session.commit()
        return None

    def _risk_policy_kind(self) -> str:
        return "demo"

    def _get_provider(self) -> GovernedBloFinDemoProvider:
        if self._provider is None:
            self._provider = GovernedBloFinDemoProvider(
                build_blofin_client(self._settings),
                partial_exits=partial_exits_enabled(self._settings, BLOFIN_DEMO_VENUE),
            )
            # Demo data mode: other coins' positions do not block this coin's entry.
            self._provider.flat_per_instrument = demo_data_mode_enabled(self._settings)
        return self._provider

    def _account(self, session: Session, target: PaperScanTarget) -> ExecutionAccount | None:
        if (str(target.organization_id), str(target.user_id)) != (
            self._settings.governed_blofin_demo_organization_id,
            self._settings.governed_blofin_demo_user_id,
        ):
            return None
        account = session.get(
            ExecutionAccount, UUID(self._settings.governed_blofin_demo_account_id)
        )
        if (
            account is None
            or not account.enabled
            or account.organization_id != target.organization_id
            or account.user_id != target.user_id
        ):
            return None
        return account

    def _bound(
        self,
        session: Session,
        *,
        target: PaperScanTarget,
        candidate: Candidate,
        assessment: SetupAssessment,
        window: CanonicalEvidenceWindowV1,
        assembled: AssembledCanonicalEvidence,
        policy: ExecutableStrategyPolicy,
        account: ExecutionAccount,
    ) -> AutomatedPaperLoopProof:
        from app.strategy_brain.sfp.contracts import SfpSpec

        if isinstance(getattr(policy, "authored_spec", None), SfpSpec):
            if not getattr(self._settings, "governed_demo_sfp_enabled", False):
                return _proof(candidate, "skipped", "sfp_execution_plan_not_authorized")
            from app.services.sfp_forward_test import sfp_entry_refusal

            # SFP forward-test stop rules; D-line and Nested never reach this.
            forward_test = sfp_entry_refusal(
                session,
                self._settings,
                organization_id=target.organization_id,
                account_id=account.id,
                now=self._clock.now(),
            )
            if forward_test is not None:
                return _proof(candidate, "skipped", forward_test)
        dline_refusal = self._dline_refusal(policy) or self._nested_refusal(policy)
        if dline_refusal is not None:
            return _proof(candidate, "skipped", dline_refusal)
        existing = self._runtime.plan_store.get_by_candidate_scope(
            organization_id=target.organization_id,
            user_id=target.user_id,
            account_id=account.id,
            candidate_id=candidate.candidate_id,
        )
        if existing is not None:
            if (
                existing.plan.execution_venue != "BLOFIN_DEMO"
                or existing.plan.execution_policy_version != DEMO_POLICY
            ):
                return _proof(candidate, "blocked", "demo_existing_plan_venue_mismatch")
            return super()._bound(
                session,
                target=target,
                candidate=candidate,
                assessment=assessment,
                window=window,
                assembled=assembled,
                policy=policy,
                account=account,
            )
        # One demo account/key cannot acquire concurrent unrelated positions.
        # Reservations persist for accepted and uncertain entries, fail closed.
        # Demo data mode narrows this to one entry per coin.
        if has_demo_entry_history(
            session,
            account_id=account.id,
            organization_id=target.organization_id,
            instrument=to_blofin_inst_id(target.symbol)
            if demo_data_mode_enabled(self._settings)
            else None,
        ):
            return _proof(candidate, "blocked", "demo_prior_entry_requires_reconciliation")
        from app.services.automated_paper_loop import _load_active_profile
        from app.services.demo_leverage_config import DemoLeverageValidationError

        demo_v2 = self._uses_demo_risk_v2()
        active = (
            None
            if demo_v2
            else _load_active_profile(
                session, target.organization_id, self._risk_policy_kind(), self._clock.now()
            )
        )
        try:
            config = self._demo_leverage_settings(session, target)
        except DemoLeverageValidationError:
            return _proof(candidate, "blocked", "demo_leverage_config_invalid")
        session.commit()  # Persist Candidate; no DB transaction held over venue IO.
        # Without a binding configured leverage, trade at the demo account's
        # existing leverage and margin mode (read only); a profile still reads isolated.
        write_allowed = demo_leverage_write_allowed(self._settings)
        self._leverage_config = (
            config if demo_v2 else binding_demo_leverage_config(config, self._settings)
        )
        self._leverage_write_pending = self._leverage_config is not None and write_allowed
        required_leverage: Decimal | None = None
        read_margin_mode: str | None = "isolated" if active is not None else None
        if self._leverage_config is not None:
            # The profile liquidation buffer is isolated-only; refuse before any write.
            if active is not None and config.margin_mode != "isolated":
                return _proof(candidate, "blocked", "demo_margin_mode_not_isolated")
            # The profile max_leverage does not cap demo: the owner picks 1x-10x.
            if not write_allowed:
                # No write: the snapshot (and the action-time re-read) requires the
                # configured leverage and margin mode to read back exactly.
                required_leverage = config.leverage_decimal
                read_margin_mode = config.margin_mode
            else:
                # The write happens only once the plan has passed sizing, band,
                # exposure and approval, right before the claim and the entry
                # (_apply_planned_leverage). Read the account as it is until then.
                read_margin_mode = None
        self._snapshot_request = {
            "symbol": target.symbol,
            "side": EntrySide.BUY if candidate.direction is TradeDirection.LONG else EntrySide.SELL,
            "required_leverage": required_leverage,
            "margin_mode": read_margin_mode,
        }
        try:
            self._snapshot = self._get_provider().snapshot(
                now=self._clock.now(),
                **self._snapshot_request,  # type: ignore[arg-type]
            )
            self._snapshot_received_at = self._monotonic()
        except Exception as exc:
            diagnostic = failure_diagnostics(exc, stage="snapshot")
            return _proof(candidate, "blocked", f"demo_{diagnostic['reason_code']}")
        self._scan_funding_rate = _read_demo_funding(self._get_provider(), target.symbol)
        if demo_v2:
            refusal = self._check_demo_equity(
                session,
                target.organization_id,
                target.user_id,
                account.id,
                self._snapshot.venue_equity,
            )
            if refusal is not None:
                return _proof(candidate, "blocked", refusal)
        else:
            try:
                self._remaining_exposure = demo_remaining_total_exposure(
                    session,
                    organization_id=target.organization_id,
                    user_id=target.user_id,
                    account_id=account.id,
                )
            except Exception:
                return _proof(candidate, "blocked", "risk_limits_unverified")
        proof = super()._bound(
            session,
            target=target,
            candidate=candidate,
            assessment=assessment,
            window=window,
            assembled=assembled,
            policy=policy,
            account=account,
        )

        if isinstance(getattr(policy, "authored_spec", None), SfpSpec) and proof.stage == "skipped":
            from app.schemas.common import AuditEventType, AuditResult

            self._audit(
                session,
                target=target,
                candidate=candidate,
                event_type=AuditEventType.RISK_BLOCK,
                result=AuditResult.BLOCKED,
                metadata={"reason_code": proof.reason_code, "execution_venue": "BLOFIN_DEMO"},
            )
        return proof

    def _structure_ladder_enabled(self, policy: object) -> bool:
        """Nested/SFP stepped exits: opted in per family and needs demo partial exits."""

        from app.schemas.nested_continuation import NestedContinuationSpec
        from app.strategy_brain.sfp.contracts import SfpSpec

        spec = getattr(policy, "authored_spec", None)
        family = (
            "nested"
            if isinstance(spec, NestedContinuationSpec)
            else "sfp"
            if isinstance(spec, SfpSpec)
            else None
        )
        families = {
            str(f).strip().lower()
            for f in getattr(self._settings, "governed_demo_ladder_families", [])
        }
        return (
            family is not None
            and family in families
            and partial_exits_enabled(self._settings, BLOFIN_DEMO_VENUE)
        )

    def _nested_refusal(
        self,
        policy: object,
        assembled: AssembledCanonicalEvidence | None = None,
        direction: TradeDirection | None = None,
    ) -> str | None:
        """Nested trades on demo only on the configured timeframes and stages.

        One-year history (Nov 2026, net of fees): N1 lost on every timeframe and
        15m lost overall; 30m/1h from stage N2 were positive. With ``assembled``
        the confirmed setup's stage is read from the same detector the plan uses.
        """

        from app.schemas.nested_continuation import NestedContinuationSpec
        from app.strategy_brain.detector import detect_nested

        spec = getattr(policy, "authored_spec", None)
        if not isinstance(spec, NestedContinuationSpec):
            return None
        allowed = getattr(self._settings, "governed_demo_nested_timeframes", ["30m", "1h"])
        if spec.trigger_timeframe.value not in {str(tf).strip() for tf in allowed}:
            return "nested_timeframe_disabled_on_demo"
        if assembled is None:
            return None
        events = detect_nested(assembled.bundle.bars_15m, spec, evaluated_at=assembled.evaluated_at)
        if not events or events[-1].state.value != "CONFIRMED":
            return None  # the plan path refuses unconfirmed setups itself
        order = ("N1", "N2", "N3", "N4_PLUS")
        minimum = str(getattr(self._settings, "governed_demo_nested_min_stage", "N2"))
        stage = events[-1].stage
        if stage not in order or minimum not in order or order.index(stage) < order.index(minimum):
            return "nested_stage_below_minimum_on_demo"
        return self._nested_trend_refusal(spec, assembled, direction or spec.direction)

    def _nested_trend_refusal(
        self, spec: object, assembled: AssembledCanonicalEvidence, direction: TradeDirection
    ) -> str | None:
        """Optional 4h-trend filter (GOVERNED_DEMO_NESTED_HTF_TREND_TIMEFRAMES, default off).

        On a listed trigger timeframe a confirmed Nested setup trades only with the 4h
        trend. The trend comes from one Binance 4h read through the bot's market source
        (cached per coin until the next 4h close); no read, or too few candles, is an
        unknown trend and skips.
        """
        from app.services.nested_htf_trend import TREND_READ_BARS, htf_trend, trend_allows

        listed = getattr(self._settings, "governed_demo_nested_htf_trend_timeframes", [])
        trigger = getattr(getattr(spec, "trigger_timeframe", None), "value", None)
        if not listed or trigger not in {str(tf).strip() for tf in listed}:
            return None
        trend = 0
        source = self._market_source
        if source is not None:
            from app.evidence_pipeline.canonical import timeframe_identity
            from app.market_contracts.errors import MarketContractError

            try:
                series = source.fetch_closed_ohlcv(  # type: ignore[attr-defined]
                    identity=timeframe_identity(assembled.identity, Timeframe.H4),
                    instrument=assembled.identity.instrument,
                    timeframe=Timeframe.H4,
                    min_final_bars=TREND_READ_BARS,
                    evaluated_at=assembled.evaluated_at,
                )
                trend = htf_trend([float(bar.close) for bar in series.bars])
            except MarketContractError:
                trend = 0
        return None if trend_allows(trend, direction) else "nested_against_4h_trend"

    def _nested_limit_signal(
        self, policy: object, assembled: AssembledCanonicalEvidence
    ) -> tuple[Decimal, datetime] | None:
        """(signal close, signal expiry) a Nested limit entry rests on, or None for a market
        entry: only with GOVERNED_DEMO_NESTED_LIMIT_ENTRY on and demo data mode on (one
        entry per coin, so a resting order never blocks the other coins)."""

        from app.schemas.nested_continuation import NestedContinuationSpec
        from app.strategy_brain.detector import detect_nested

        spec = getattr(policy, "authored_spec", None)
        if (
            getattr(self._settings, "governed_demo_nested_limit_entry", False) is not True
            or not demo_data_mode_enabled(self._settings)
            or not isinstance(spec, NestedContinuationSpec)
        ):
            return None
        events = detect_nested(assembled.bundle.bars_15m, spec, evaluated_at=assembled.evaluated_at)
        if not events or events[-1].state.value != "CONFIRMED" or events[-1].entry is None:
            return None  # the plan terms refuse an unconfirmed setup
        return events[-1].entry, events[-1].expires_at

    def _dline_refusal(self, policy: object) -> str | None:
        """D-line trades only under demo data mode with demo partial exits (its ladder).

        Demo data mode already requires risk model v2 and real trading off; the
        partial-exit flag requires the demo exchange mode and real trading off.
        """

        from app.strategy_brain.dline.live import DlineLiveSpec

        spec = getattr(policy, "authored_spec", None)
        if not isinstance(spec, DlineLiveSpec):
            return None
        if not demo_data_mode_enabled(self._settings):
            return "dline_requires_demo_data_mode"
        if not partial_exits_enabled(self._settings, BLOFIN_DEMO_VENUE):
            return "dline_requires_demo_partial_exits"
        if spec.parameters.entry_mode == "retest":
            # Demo entries are market orders; a resting retest limit is not supported yet.
            return "dline_retest_entry_unsupported_on_demo"
        allowed = getattr(self._settings, "governed_demo_dline_timeframes", ["30m", "1h"])
        if spec.trigger_timeframe.value not in {str(tf).strip() for tf in allowed}:
            return "dline_timeframe_disabled_on_demo"
        return None

    def _eligibility_command(
        self,
        session: Session,
        *,
        settings: Settings,
        target: PaperScanTarget,
        candidate: Candidate,
        assessment: SetupAssessment,
        window: CanonicalEvidenceWindowV1,
        assembled: AssembledCanonicalEvidence,
        account: ExecutionAccount,
        now: datetime,
    ) -> ActionEligibilityCommand:
        snapshot = self._action_time_snapshot(now)
        command = _eligibility_command(
            session,
            settings=settings,
            target=target,
            candidate=candidate,
            assessment=assessment,
            window=window,
            assembled=assembled,
            account=account,
            now=now,
            demo_equity=snapshot.venue_equity if self._uses_demo_risk_v2() else None,
        )
        update: dict[str, object] = {
            "market_action": demo_action_evidence(
                command.market_action, snapshot, window=_plan_window(settings)
            ),
            "configuration": PaperExecutionConfiguration(
                execution_mode=ExecutionMode.PAPER,
                enable_real_trading=False,
                exchange_mode=ExchangeMode.PAPER_EXCHANGE_DEMO,
            ),
        }
        return command.model_copy(update=update)

    def _plan_terms(
        self,
        *,
        candidate: Candidate,
        assembled: AssembledCanonicalEvidence,
        policy: ExecutableStrategyPolicy,
        account_id: UUID,
        equity: Decimal,
        now: datetime,
        eligibility_valid_until: datetime,
        eligibility_id: UUID,
        active_profile: object | None = None,
        open_exposure: Decimal = Decimal("0"),
        open_risk_percent: Decimal = Decimal("0"),
        open_positions: int | None = None,
        remaining_daily_budget_percent: Decimal | None = None,
        breaker_refusing: bool = False,
        risk_records: list[object] | None = None,
        fixed_risk_percent: Decimal | None = None,
    ) -> TradePlanRevisionCreate | str:
        snapshot = self._require_snapshot()
        demo_v2 = self._uses_demo_risk_v2()
        if demo_v2:
            if snapshot.venue_equity is None or not valid_demo_equity(snapshot.venue_equity):
                return "demo_equity_unverified"
            equity = snapshot.venue_equity
        else:
            equity = min(equity, snapshot.equity, snapshot.available)
        # Stops and targets stay on the existing path. The unprofiled 1%
        # minimum is not a gate once a profile is active: that plan is sized
        # below with size_for_profile. Leverage and margin-mode reads still
        # refuse, and this method does not write the venue.
        from app.strategy_brain.dline.live import DlineLiveSpec
        from app.strategy_brain.sfp.contracts import SfpSpec

        sfp = isinstance(getattr(policy, "authored_spec", None), SfpSpec)
        if sfp and not self._settings.governed_demo_sfp_enabled:
            return "sfp_execution_plan_not_authorized"
        dline_spec = getattr(policy, "authored_spec", None)
        dline = isinstance(dline_spec, DlineLiveSpec)
        structure_ladder = self._structure_ladder_enabled(policy)
        dline_refusal = self._dline_refusal(policy) or self._nested_refusal(
            policy, assembled, getattr(candidate, "direction", None)
        )
        if dline_refusal is not None:
            return dline_refusal
        limit_signal = self._nested_limit_signal(policy, assembled)
        # Read structure with the same ATR floor, without changing the evidence
        # quote. Only the rounded executable demo book sets the final entry.
        terms = _plan_terms(
            candidate=candidate,
            assembled=assembled,
            policy=policy,
            account_id=account_id,
            equity=equity,
            now=now,
            eligibility_valid_until=eligibility_valid_until,
            eligibility_id=eligibility_id,
            accept_unprofiled_minimum=demo_v2 or active_profile is not None or sfp,
            nested_signal_entry=limit_signal is not None,
            **(
                {
                    "governed_demo_sfp": True,
                    "min_stop_atr_floor": self._settings.sfp_min_stop_atr_multiple,
                }
                if sfp
                else {"governed_demo_dline": True}
                if dline
                else {}
            ),
            **(
                {
                    "structure_ladder": True,
                    "structure_ladder_tp1_r": Decimal(
                        str(getattr(self._settings, "governed_demo_ladder_tp1_r", 1))
                    ),
                    "nested_ladder_targets": str(
                        getattr(
                            self._settings, "governed_demo_nested_ladder_targets", "measured_move"
                        )
                    ),
                }
                if structure_ladder
                else {}
            ),
        )
        if isinstance(terms, str):
            return terms
        if snapshot.book.side is not terms.side:
            return "demo_quote_side_mismatch"
        if not 0 <= (now - snapshot.observed_at).total_seconds() < 10:
            return "demo_quote_stale"
        is_long = terms.side.value == "BUY"
        stop = (terms.risk_and_exits.stop.value / snapshot.tick).to_integral_value(
            rounding=ROUND_FLOOR if is_long else ROUND_CEILING
        ) * snapshot.tick
        target = (terms.risk_and_exits.targets[0].price.value / snapshot.tick).to_integral_value(
            rounding=ROUND_FLOOR if is_long else ROUND_CEILING
        ) * snapshot.tick
        entry = snapshot.price
        limit: VenueLimit | None = None
        if limit_signal is not None:
            # Nested limit entry: it rests at the signal price, whatever the book is now,
            # but a book already at the stop has invalidated the setup.
            signal_close, rest_until = limit_signal
            if rest_until <= now:
                return "nested_signal_expired"
            if (is_long and not stop < entry) or (not is_long and not entry < stop):
                return "demo_price_invalidates_setup"
            limit = VenueLimit(
                limit_price(signal_close, snapshot.tick, is_long=is_long), rest_until
            )
            entry = limit.price
        if (is_long and not stop < entry < target) or (not is_long and not target < entry < stop):
            return "demo_price_invalidates_setup"
        # Every ladder target on the venue tick, toward the entry.
        dline_targets: list[Decimal] = []
        if len(terms.risk_and_exits.targets) > 1:
            dline_targets = [
                (t.price.value / snapshot.tick).to_integral_value(
                    rounding=ROUND_FLOOR if is_long else ROUND_CEILING
                )
                * snapshot.tick
                for t in terms.risk_and_exits.targets
            ]
        if sfp:
            from app.services.automated_paper_loop import _sfp_quote_refusal

            # With stepped exits the structure target is TP2; TP1 sits nearer by design.
            quote_target = dline_targets[1] if structure_ladder and dline_targets else target
            refusal = _sfp_quote_refusal(
                quote=entry, stop=stop, target=quote_target, is_long=is_long
            )
            if refusal is not None:
                return refusal
        if dline:
            # R:R to TP2 at the book.
            tp2 = dline_targets[1]
            risk = (entry - stop) if is_long else (stop - entry)
            reward = (tp2 - entry) if is_long else (entry - tp2)
            if reward / risk < dline_spec.parameters.minimum_reward_risk:
                return "dline_quote_reward_risk_below_minimum"
            minimum_stop = Decimal(
                str(getattr(self._settings, "governed_demo_dline_min_stop_distance_percent", 1))
            )
            if risk * 100 < entry * minimum_stop:
                # Fees on a tight stop take most of each 1R (history study, Nov 2026).
                return "dline_stop_too_close_for_fees"
        # A binding configured leverage is either written after this plan passes
        # (sized at the configured values; the write reads them back exactly) or,
        # without the write, must already read back exactly. Otherwise the plan
        # trades at the account's existing leverage.
        config = self._leverage_config
        configured_leverage = None if config is None else config.leverage_decimal
        account_leverage = snapshot.account_leverage
        account_margin_mode = snapshot.margin_mode
        if config is not None and self._leverage_write_pending:
            account_leverage = config.leverage_decimal
            account_margin_mode = config.margin_mode
        elif config is not None and (
            snapshot.account_leverage != configured_leverage
            or snapshot.margin_mode != config.margin_mode
        ):
            return "demo_leverage_readback_mismatch"
        # Reserve fees+slippage conservatively; sizing uses base value per contract.
        # Stop-loss band: the stop-distance loss must land in [min%, max%] of
        # equity (configurable). Size just above the floor; notional is bounded
        # by what the account's leverage (configured or existing) can margin.
        loss_floor, loss_ceiling = (
            (Decimal("0"), Decimal("0")) if demo_v2 else stop_loss_band(self._settings, equity)
        )
        if loss_floor is None or loss_ceiling is None:
            return "stop_loss_band_invalid"
        risk_cap = loss_floor + (loss_ceiling - loss_floor) / Decimal("10")
        # Widen first, then size: every risk, cost and notional bound below uses the
        # worst price the widened entry zone authorizes, not the observed quote.
        allowance = DEMO_ENTRY_ZONE_ALLOWANCE_BPS / Decimal("10000")
        sizing_lower, sizing_upper = _widened_zone(entry, entry, snapshot.tick)
        sizing_adverse = sizing_upper if is_long else sizing_lower
        sfp_stop_cap = None
        # SFP forward test: the family's own (smaller) risk percent of demo equity.
        sfp_family_percent = self._sfp_risk_percent() if sfp else None
        # D-line half size: the family's own (smaller) risk percent, when configured.
        dline_family_percent = self._dline_risk_percent() if dline else None
        family_percent = sfp_family_percent if sfp else dline_family_percent
        family_capped = sfp or dline_family_percent is not None
        family_risk: Decimal | None = None
        if family_capped and active_profile is None and not demo_v2:
            # Paper risk is stop-distance cash; fees remain reserved below.
            percent = fixed_risk_percent if fixed_risk_percent is not None else Decimal("1")
            if not percent.is_finite() or not 0 < percent <= 5:
                return "risk_limits_unverified"
            family_risk = demo_family_risk(percent, family_percent)
            if family_risk is None:
                return "risk_limits_unverified"
            sfp_stop_cap = equity * family_risk / Decimal("100")
        if not account_leverage.is_finite() or account_leverage <= 0:
            return "demo_account_leverage_unreadable"
        if account_leverage > demo_max_leverage(self._settings):
            return "demo_leverage_above_ceiling"
        notional_cap = equity * account_leverage * Decimal("0.95")
        if config is not None:
            margin_assumption = CONFIGURED_DEMO_MARGIN_ASSUMPTION
        elif account_margin_mode == "isolated":
            margin_assumption = "verified-demo-existing-leverage-isolated"
        elif account_leverage == 1:
            margin_assumption = "verified-demo-existing-1x"
        else:
            margin_assumption = "verified-demo-existing-leverage-cross"
        profile_leverage: Decimal | None = None
        profile_cash_ceiling: Decimal | None = None
        profile_funding_rate: Decimal | None = None
        profile_funding_periods: Decimal | None = None
        profile_grade = None
        profile_grade_cap: Decimal | None = None
        if demo_v2:
            from app.services.automated_paper_loop import _grade_for_plan

            if self._demo_risk_config is None or config is None:
                return "demo_risk_settings_missing"
            decision, _ = _grade_for_plan(candidate, assembled)
            profile_grade = decision.grade
            profile_grade_cap = demo_grade_risk(self._demo_risk_config, profile_grade)
            if family_capped:
                family_risk = demo_family_risk(profile_grade_cap, family_percent)
                profile_grade_cap = family_risk
            if profile_grade_cap is None:
                return "demo_risk_grade_blocked"
            sfp_stop_cap = equity * profile_grade_cap / 100
            notional_cap = snapshot.available * account_leverage
            raw = (
                demo_stop_sized_contracts(
                    snapshot, stop=stop, risk=sfp_stop_cap, allowance=allowance
                )
                if limit is None
                else limit_sized_contracts(
                    entry,
                    stop=stop,
                    risk=sfp_stop_cap,
                    allowance=allowance,
                    multiplier=snapshot.multiplier,
                    lot=snapshot.lot,
                    maximum=snapshot.maximum,
                )
            )
        elif active_profile is None:
            # The claim also caps notional plus fee and slippage allowances at the
            # account's remaining total exposure; size within it rather than plan a
            # trade the claim will refuse (e.g. 10x leverage on a 1x exposure limit).
            remaining_exposure = self._remaining_exposure
            if remaining_exposure is None or not remaining_exposure.is_finite():
                return "risk_limits_unverified"
            if remaining_exposure <= 0:
                return "insufficient_total_exposure"
            notional_cap = min(
                notional_cap,
                remaining_exposure / (1 + _DEMO_FEE_ALLOWANCE_RATE + _DEMO_SLIPPAGE_ALLOWANCE_RATE),
            )
            cost_per_base = sizing_upper * Decimal("0.002")
            raw = (
                min(
                    risk_cap / (abs(sizing_adverse - stop) + cost_per_base),
                    sfp_stop_cap / abs(sizing_adverse - stop)
                    if sfp_stop_cap is not None
                    else notional_cap / sizing_upper,
                    notional_cap / sizing_upper,
                )
                / snapshot.multiplier
            )
            raw = min(raw, snapshot.maximum)
        else:
            from app.services.automated_paper_loop import _grade_for_plan
            from app.services.risk_policy.plan_sizing import (
                ActiveProfile,
                demo_leverage_block,
                demo_margin_mode_block,
                size_for_profile,
            )

            if not isinstance(active_profile, ActiveProfile):
                return "risk_profile_unavailable"
            if open_positions is None or remaining_daily_budget_percent is None:
                return "open_book_uncomputed"
            grade, atr = _grade_for_plan(candidate, assembled)
            from app.services.risk_policy.liquidation import MaintenanceTier

            if family_capped:
                # A grade the profile refuses stays refused by the sizer (no override).
                normal = fixed_risk_percent
                if normal is None and grade.grade is not None and grade.tradable:
                    normal = active_profile.profile.risk_percent(grade.grade)
                if normal is not None:
                    family_risk = demo_family_risk(normal, family_percent)
                    if family_risk is None:
                        return "risk_limits_unverified"
                    fixed_risk_percent = family_risk

            live_funding = self._verified_funding_rate()
            sized = size_for_profile(
                active=active_profile,
                grade=grade,
                equity=equity,
                entry=sizing_adverse,
                stop=stop,
                target=target,
                direction="long" if is_long else "short",
                atr=atr,
                lot_step=snapshot.lot * snapshot.multiplier,
                min_quantity=snapshot.minimum * snapshot.multiplier,
                open_risk_percent=open_risk_percent,
                open_notional=open_exposure,
                open_positions=open_positions,
                remaining_daily_budget_percent=remaining_daily_budget_percent,
                breaker_refusing=breaker_refusing,
                include_book_buffer=True,
                funding_rate=live_funding,
                funding_rate_verified=live_funding is not None,
                maintenance_tiers=tuple(
                    MaintenanceTier(notional_floor=floor, maintenance_rate=rate)
                    for floor, rate in snapshot.maintenance_tiers
                ),
                execution_channel="demo",
                fixed_risk_percent=fixed_risk_percent,
                leverage=configured_leverage,
            )
            if isinstance(sized, str):
                return sized
            mismatch = demo_leverage_block(account_leverage, sized.leverage)
            if mismatch is not None:
                return mismatch
            margin_block = demo_margin_mode_block(account_margin_mode)
            if margin_block is not None:
                return margin_block
            if risk_records is not None:
                risk_records.append(sized.record)
            raw = sized.quantity / snapshot.multiplier
            if raw > snapshot.maximum:
                return "demo_size_above_market_maximum"
            risk_cap = equity * sized.risk_percent / Decimal("100")
            notional_cap = (
                equity * active_profile.profile.max_notional_per_trade_percent / Decimal("100")
            )
            margin_assumption = "verified-demo-read-leverage"
            profile_leverage = sized.leverage
            profile_cash_ceiling = sized.risk_cash_ceiling
            profile_funding_rate = sized.funding_rate
            profile_funding_periods = sized.funding_periods
            profile_grade = sized.grade
            profile_grade_cap = (
                fixed_risk_percent
                if fixed_risk_percent is not None
                else active_profile.profile.risk_percent(sized.grade)
            )
        if dline and dline_spec.parameters.entry_mode == "split":
            # Split entry: only the breakout half is sent now. The retest half (limit at
            # the line) is not sent; demo entries are market orders only.
            raw = raw * dline_spec.parameters.breakout_fraction
        quantity = (raw / snapshot.lot).to_integral_value(rounding=ROUND_FLOOR) * snapshot.lot
        if quantity < snapshot.minimum or quantity * snapshot.multiplier * entry < Decimal("5"):
            return "demo_size_below_minimum"
        try:
            # A resting limit takes no book depth: it fills at its price (or better).
            worst_entry = (
                entry
                if limit is not None
                else snapshot.book.worst_price(
                    quantity, lot=snapshot.lot, minimum=snapshot.minimum, maximum=snapshot.maximum
                )
            )
        except ValueError:
            return "demo_quote_depth_insufficient"
        base = quantity * snapshot.multiplier
        # The authorized zone: the quote and the expected fill, plus the slippage
        # allowance on both sides. Without it the zone was a single price whenever
        # the top of book covered the size, so the send refused any one-tick move
        # (every staging send, 23-24 Nov).
        lower, upper = _widened_zone(
            min(entry, worst_entry), max(entry, worst_entry), snapshot.tick
        )
        if base * lower < Decimal("5"):
            # A fill at the zone's low edge must still meet the 5 USDT venue minimum.
            return "demo_size_below_minimum"
        adverse_entry = upper if is_long else lower
        nearest_entry = lower if is_long else upper
        from app.services.demo_leverage_config import demo_liquidation_refusal

        # Pre-trade gate at the configured leverage. Fail closed.
        if configured_leverage is not None:
            liquidation_block = demo_liquidation_refusal(
                entry=adverse_entry,
                stop=stop,
                direction="long" if is_long else "short",
                leverage=configured_leverage,
                notional=base * adverse_entry,
                maintenance_tiers=snapshot.maintenance_tiers,
            )
            if liquidation_block is not None:
                return liquidation_block
        from app.services.risk_policy.plan_sizing import reserved_maximum_loss

        # Profile plans store the same unit costs the sizer reserved. Non-profile
        # plans keep the previous 0.2% of the worse price. The shared ledger is
        # not rewritten.
        maximum_loss = reserved_maximum_loss(
            size=base,
            adverse_entry=adverse_entry,
            stop=stop,
            worse_price=upper,
            profile_costs=profile_leverage is not None,
            funding_rate=profile_funding_rate,
            funding_periods=profile_funding_periods,
        )
        if demo_v2:
            from app.services.risk_policy.plan_sizing import PAPER_DEMO_TAKER_FEE_RATE

            # The send re-checks fees at the live fill; the nearest zone edge (the
            # shortest stop distance) bounds every fill inside the zone.
            if (upper + stop) * PAPER_DEMO_TAKER_FEE_RATE > abs(nearest_entry - stop) / 5:
                return "demo_fees_exceed_risk_limit"
            if base * (upper / account_leverage + upper * PAPER_DEMO_TAKER_FEE_RATE) > (
                snapshot.available
            ):
                return "demo_margin_exceeds_available"
        if sfp_stop_cap is not None and base * abs(adverse_entry - stop) > sfp_stop_cap:
            return "demo_depth_exceeds_risk_limit"
        if base * upper > notional_cap:
            return "demo_depth_exceeds_size_limit"
        if profile_leverage is not None:
            if profile_cash_ceiling is None or maximum_loss > profile_cash_ceiling:
                return "demo_depth_exceeds_risk_limit"
        elif not demo_v2 and maximum_loss > loss_ceiling:
            return "stop_loss_above_band"
        elif not demo_v2 and maximum_loss < loss_floor and family_risk is None:
            # An SFP forward-test plan is sized below the band floor on purpose.
            return "stop_loss_below_band"
        values = terms.model_dump(mode="python")
        values.update(
            {
                "execution_venue": "BLOFIN_DEMO",
                "execution_instrument": snapshot.instrument,
                "execution_policy_version": DEMO_POLICY,
                "permission_attestation_id": uuid5(
                    _NAMESPACE,
                    f"demo-permission:{terms.account_id}:{snapshot.observed_at.isoformat()}",
                ),
                "permission_attestation_version": "verified-demo-read-trade/v1",
                "instrument_mapping_version": "blofin-linear-usdt/v1",
                "quantity": {"value": quantity, "unit": "CONTRACTS"},
                "quantity_unit": "CONTRACTS",
                "entry_zone": {"lower": lower, "upper": upper, "price_unit": "USDT"},
                "slippage_policy": {
                    "policy_id": "blofin-demo-conservative",
                    "policy_version": "1",
                    "maximum_bps": "10",
                },
                "instrument_rules": {
                    "contract_multiplier": snapshot.multiplier,
                    "contract_type": "LINEAR",
                    "base_currency": terms.instrument_rules.base_currency,
                    "quote_currency": "USDT",
                    "settlement_currency": "USDT",
                    "tick_size": snapshot.tick,
                    "lot_size": snapshot.lot,
                    "minimum_quantity": snapshot.minimum,
                    "minimum_notional": "5",
                    "rules_version": "blofin-observed-linear/v1",
                },
                "basis_policy": {
                    "policy_id": "binance-blofin-demo",
                    "policy_version": "1",
                    # A limit plan's own terms start at the signal close; the basis
                    # check compares the BloFin book with the evidence quote itself.
                    "evidence_price": (
                        terms.basis_policy.evidence_price.model_dump()
                        if limit is None or assembled.current_price is None
                        else {"value": assembled.current_price.price, "unit": "USDT"}
                    ),
                    "execution_price": {"value": entry, "unit": "USDT"},
                    "formula": "abs(execution_price-evidence_price)/evidence_price",
                    "timestamp": snapshot.observed_at,
                    "tolerance_bps": "20",
                    "freshness_seconds": 10,
                },
                "valid_until": min(
                    terms.valid_until, snapshot.observed_at + _plan_window(self._settings)
                ),
                "calculation_inputs": _demo_calculation_inputs(
                    raw=raw,
                    quantity=quantity,
                    grade=profile_grade,
                    grade_cap=profile_grade_cap,
                    family_risk=family_risk,
                    family="dline" if dline else "sfp",
                )
                + (
                    []
                    if limit is None or limit_signal is None
                    else limit_inputs(
                        signal_close=limit_signal[0], price=limit.price, rest_until=limit.rest_until
                    )
                ),
            }
        )
        values["risk_and_exits"].update(
            {
                "risk_budget": {"value": base * abs(adverse_entry - stop), "unit": "USDT"},
                "maximum_loss": {
                    "value": maximum_loss,
                    "unit": "USDT",
                },
                "fee_allowance": {
                    "value": base * upper * _DEMO_FEE_ALLOWANCE_RATE,
                    "unit": "USDT",
                },
                "slippage_allowance": {
                    "value": base * upper * _DEMO_SLIPPAGE_ALLOWANCE_RATE,
                    "unit": "USDT",
                },
                "stop": {"value": stop, "unit": "USDT"},
                "margin_assumption_id": margin_assumption,
                "margin_assumption_version": "2" if demo_v2 else "1",
            }
        )
        if profile_leverage is not None:
            values["margin_mode"] = "ISOLATED"
            values["risk_and_exits"]["leverage"] = format(profile_leverage, "f")
        elif config is not None:
            values["margin_mode"] = config.margin_mode.upper()
            values["risk_and_exits"]["leverage"] = format(account_leverage, "f")
        else:
            values["risk_and_exits"]["leverage"] = format(account_leverage, "f")
            if account_margin_mode == "isolated":
                values["margin_mode"] = "ISOLATED"
        values["risk_and_exits"]["targets"][0]["price"]["value"] = target
        if dline_targets:
            for row, price in zip(values["risk_and_exits"]["targets"], dline_targets, strict=True):
                row["price"]["value"] = price
        if dline:
            from app.services.automated_paper_loop import dline_notes
            from app.strategy_brain.dline.runtime import current_signal_from_assembly

            signal = current_signal_from_assembly(assembled, dline_spec)
            if signal is None:
                return "setup_not_confirmed"
            values["presentation_metadata"]["notes"] = dline_notes(signal, dline_spec, demo=True)
        if family_risk is not None:
            if dline:
                # Keep the D-line setup notes and add the half-size risk note.
                existing = values["presentation_metadata"].get("notes")
                note = dline_risk_note(family_risk)
                values["presentation_metadata"]["notes"] = (
                    f"{existing}; {note}"[:1000] if existing else note
                )
            else:
                values["presentation_metadata"]["notes"] = sfp_risk_note(family_risk)
        revised = TradePlanRevisionCreate.model_validate(values)
        try:
            planned_reward_risk(revised)
        except PlannedRewardRiskError as exc:
            # Executable bid/ask can invalidate an otherwise exactly 1R setup.
            return exc.reason
        return revised

    def _action_time_snapshot(self, now: datetime) -> DemoVenueSnapshot:
        """Re-read the demo book when the preflight quote has aged.

        Funding and database work run between preflight and eligibility. The
        same read-only snapshot is taken again so the 10s demo quote is fresh
        at the eligibility check and for planning. A failed re-read keeps the
        earlier snapshot; eligibility then blocks it as stale.

        observed_at is the venue's book ``ts``, so its age on the local wall
        clock includes clock skew, which a re-read cannot fix. The re-read
        decision uses the local monotonic receipt time instead. An unknown
        receipt time re-reads.
        """
        snapshot = self._require_snapshot()
        request = self._snapshot_request
        if request is None:
            return snapshot
        received_at = self._snapshot_received_at
        if (
            received_at is not None
            and self._monotonic() - received_at < _DEMO_QUOTE_REFRESH_AFTER_SECONDS
        ):
            return snapshot
        try:
            fresh = self._get_provider().snapshot(now=now, **request)  # type: ignore[arg-type]
        except Exception as exc:
            diagnostic = failure_diagnostics(exc, stage="snapshot_refresh")
            logger.warning(
                "governed_demo_quote_refresh_failed reason=%s", diagnostic["reason_code"]
            )
            return snapshot
        self._snapshot = fresh
        self._snapshot_received_at = self._monotonic()
        return fresh

    def _require_snapshot(self) -> DemoVenueSnapshot:
        if self._snapshot is None:
            raise ValueError("Demo preflight evidence missing.")
        return self._snapshot

    def _demo_auto_approval_refusal(
        self,
        session: Session,
        target: PaperScanTarget,
        plan: PlanSchema,
    ) -> tuple[str | None, RiskLimitSnapshot | None]:
        """Refuse demo auto-approval unless mode, kill switch, and limits verify.

        The snapshot is returned only when every check passed, so the approval
        audit can record the limits that were actually used.
        """

        from app.experiments.execution_risk import experiment_reservation_refusal
        from app.services.autonomous_trading import (
            AutonomousMode,
            configured_risk_refusal,
            continuation_refusal,
            kill_switch_refusal,
        )
        from app.services.execution_claim import conservative_reservation

        refusal = continuation_refusal(self._settings, expected=AutonomousMode.BLOFIN_DEMO)
        if refusal is not None:
            return refusal, None
        observed = getattr(self, "_observed_kill_switch", None)
        if observed is not None and not isinstance(observed, bool):
            return "kill_switch_unverified", None
        kill = kill_switch_refusal(
            self._settings,
            session,
            getattr(target, "organization_id", None),
            observed=observed if isinstance(observed, bool) else None,
        )
        if kill is not None:
            return kill, None
        try:
            intent = conservative_reservation(plan)  # type: ignore[arg-type]
            if self._uses_demo_risk_v2():
                return experiment_reservation_refusal(
                    session,
                    plan,
                    intent,
                    self._clock.now(),
                ), None
            safety = self._safety(session)
            safety.lock_epoch(organization_id=target.organization_id, account_id=plan.account_id)
            safety.lock_risk_accounting(
                organization_id=target.organization_id,
                account_id=plan.account_id,
                user_id=target.user_id,
                exposure_unit=intent.exposure_unit,
                now=self._clock.now(),
                roll_demo_daily_loss=True,
            )
            snapshot = _demo_risk_snapshot(session, target, plan, intent)
        except Exception:
            return "risk_limits_unverified", None
        risk = configured_risk_refusal(snapshot)
        if risk is not None:
            return risk, None
        try:
            experiment = experiment_reservation_refusal(
                session,
                plan,
                intent,
                self._clock.now(),
            )
        except Exception:
            return "risk_limits_unverified", None
        if experiment is not None:
            return experiment, None
        return None, snapshot

    def _execute_existing(
        self,
        session: Session,
        *,
        target: PaperScanTarget,
        candidate: Candidate,
        revision_id: UUID,
        account_id: UUID,
        eligibility_id: UUID | None = None,
        eligibility_state: str | None = None,
        entry_occurred_at: datetime | None = None,
    ) -> AutomatedPaperLoopProof:
        # The parent passes the signal-bar end for internal-paper journal time.
        # Demo venue fills keep the venue event time and do not read this value.
        del entry_occurred_at
        plans = self._plan_service()
        envelope = plans.get_scoped(
            revision_id, organization_id=target.organization_id, user_id=target.user_id
        )
        plan = getattr(envelope, "plan", None)
        missing = _missing_stored_plan_proof(
            self,
            session,
            target,
            candidate,
            revision_id,
            plan=plan,
        )
        if missing is not None:
            return missing
        if (
            plan is None
            or plan.execution_venue != "BLOFIN_DEMO"
            or plan.execution_policy_version != DEMO_POLICY
        ):
            return _proof(
                candidate, "blocked", "demo_existing_plan_venue_mismatch", revision_id=revision_id
            )
        blocked = _stored_plan_execution_refusal(self, session, target, plan)
        if blocked is not None:
            revoke_leftover_autonomous_authorizations(
                session,
                organization_id=target.organization_id,
                user_id=target.user_id,
                revision_id=revision_id,
                reason=blocked,
                clock=self._clock.now,
            )
            return _proof(candidate, "blocked", blocked, revision_id=revision_id)
        context = self._experiment_context
        producer: BloFinNativeOutcomeProducer | None = None
        if context is not None:
            if (context.tenant.organization_id, context.tenant.user_id) != (
                target.organization_id,
                target.user_id,
            ):
                raise ValueError("Experiment target must belong to its authenticated tenant.")
            version = context.require_active(
                session, self._settings, self._clock.now(), revision_id=revision_id
            )
            native_uid = version.configuration.account.native_uid
            if native_uid is None:
                raise ValueError("Native experiment requires an exact account UID.")
            self._get_provider().require_account_identity(native_uid)
            producer = BloFinNativeOutcomeProducer(
                session, self._settings, context.tenant, clock=self._clock.now
            )
            producer.register_plan(
                context.experiment_id, context.version_id, context.variant_key, revision_id
            )
            session.commit()  # Origin is durable BEFORE any command is created.
            context.require_active(
                session, self._settings, self._clock.now(), revision_id=revision_id
            )
        if (
            session.scalar(
                select(GovernedDemoLifecycleResolution.id).where(
                    GovernedDemoLifecycleResolution.command_id.in_(
                        select(ExecutionCommand.id).where(
                            ExecutionCommand.organization_id == target.organization_id,
                            ExecutionCommand.user_id == target.user_id,
                            ExecutionCommand.account_id == account_id,
                            ExecutionCommand.revision_id == revision_id,
                        )
                    )
                )
            )
            is not None
        ):
            return _proof(candidate, "closed", "demo_closed_reconciled", revision_id=revision_id)
        use_autonomous, autonomous_block = governed_demo_autonomous_gate(self._settings)
        if autonomous_block is not None:
            revoke_leftover_autonomous_authorizations(
                session,
                organization_id=target.organization_id,
                user_id=target.user_id,
                revision_id=revision_id,
                reason="autonomous_precheck_blocked",
                clock=self._clock.now,
            )
            return _proof(candidate, "blocked", autonomous_block, revision_id=revision_id)
        limits = None
        if use_autonomous:
            blocked, limits = self._demo_auto_approval_refusal(session, target, envelope.plan)
            if blocked is not None:
                revoke_leftover_autonomous_authorizations(
                    session,
                    organization_id=target.organization_id,
                    user_id=target.user_id,
                    revision_id=revision_id,
                    reason="autonomous_precheck_blocked",
                    clock=self._clock.now,
                )
                return _proof(candidate, "blocked", blocked, revision_id=revision_id)
        approval = ApprovalService(
            session, AuditService(session), clock=self._clock.now, plans=plans
        )
        pending = approval.create_for_plan_revision(
            revision_id=revision_id,
            organization_id=target.organization_id,
            user_id=target.user_id,
            approval_reason="Explicit automatic demo capability; exact immutable hash binding",
        )
        if use_autonomous:
            from app.services.autonomous_trading import (
                AUTONOMOUS_ACTOR_TYPE,
                AutonomousMode,
                autonomous_decision_metadata,
            )

            decided = approval.decide(
                pending.id,
                ApprovalDecisionRequest(action=ApprovalAction.APPROVE),
                principal_organization_id=target.organization_id,
                principal_user_id=target.user_id,
                channel=AuthorizationChannel.AUTONOMOUS,
                actor_type=AUTONOMOUS_ACTOR_TYPE,
                audit_metadata=autonomous_decision_metadata(
                    mode=AutonomousMode.BLOFIN_DEMO,
                    settings=self._settings,
                    limits=limits,
                    limits_note=(
                        "account ledger snapshot accepted at auto-approval; "
                        "the claim predicate remains the execution authority"
                    ),
                ),
            )
        else:
            decided = approval.decide(
                pending.id,
                ApprovalDecisionRequest(action=ApprovalAction.APPROVE),
                principal_organization_id=target.organization_id,
                principal_user_id=target.user_id,
                channel=AuthorizationChannel.API,
            )
        if decided.authorization is None:
            return _proof(candidate, "blocked", "authorization_missing", revision_id=revision_id)
        if use_autonomous:
            blocked, _limits_again = self._demo_auto_approval_refusal(
                session, target, envelope.plan
            )
            if blocked is not None:
                approval.revoke_authorization(
                    decided.authorization.authorization_id,
                    organization_id=target.organization_id,
                    user_id=target.user_id,
                    reason="post_approval_recheck",
                )
                return _proof(candidate, "blocked", blocked, revision_id=revision_id)
        if use_autonomous:
            from app.services.autonomous_trading import AUTONOMOUS_ACTOR_TYPE

            channel_refused = not stored_issuance_matches(
                decided.authorization,
                channel=AuthorizationChannel.AUTONOMOUS,
                actor_type=AUTONOMOUS_ACTOR_TYPE,
            )
        else:
            channel_refused = human_execution_refused(decided.authorization)
        if channel_refused:
            if getattr(decided.authorization, "state", None) is AuthorizationState.AVAILABLE:
                approval.revoke_authorization(
                    decided.authorization.authorization_id,
                    organization_id=target.organization_id,
                    user_id=target.user_id,
                    reason=CHANNEL_MISMATCH_REASON,
                )
            return _proof(
                candidate,
                "blocked",
                CHANNEL_MISMATCH_REASON,
                revision_id=revision_id,
            )
        blocked = _stored_plan_execution_refusal(self, session, target, plan)
        if blocked is not None:
            approval.revoke_authorization(
                decided.authorization.authorization_id,
                organization_id=target.organization_id,
                user_id=target.user_id,
                reason=blocked,
            )
            return _proof(candidate, "blocked", blocked, revision_id=revision_id)
        demo_equity = None
        if self._uses_demo_risk_v2():
            try:
                snapshot = self._get_provider().snapshot(
                    now=self._clock.now(),
                    symbol=target.symbol,
                    side=plan.side,
                    quantity=plan.quantity.value,
                )
            except Exception:
                return _proof(
                    candidate, "blocked", "demo_equity_unverified", revision_id=revision_id
                )
            demo_equity = snapshot.venue_equity
            refusal = self._check_demo_equity(
                session, target.organization_id, target.user_id, account_id, demo_equity
            )
            if refusal is not None:
                return _proof(candidate, "blocked", refusal, revision_id=revision_id)
        blocked = self._apply_planned_leverage(session, target, candidate, plan)
        if blocked is not None:
            approval.revoke_authorization(
                decided.authorization.authorization_id,
                organization_id=target.organization_id,
                user_id=target.user_id,
                reason=blocked,
            )
            session.commit()
            return _proof(candidate, "blocked", blocked, revision_id=revision_id)
        result = ExecutionService(
            session, self._settings, AuditService(session), canonical_runtime=self._runtime
        ).execute_paper_plan(
            _execute_request(
                target=target,
                account_id=account_id,
                revision_id=revision_id,
                authorization_id=decided.authorization.authorization_id,
                candidate_id=candidate.candidate_id,
                autonomous=use_autonomous,
            ),
            clock=self._clock.now,
            hooks=ExecutionClaimHooks(demo_v2_equity=demo_equity),
        )
        if result.outcome is ExecutionCommandOutcome.ALLOW and result.command_id is not None:
            from app.services.automated_paper_loop import _commit_risk_record

            _commit_risk_record(
                self,
                session,
                organization_id=target.organization_id,
                trade_id=str(candidate.candidate_id),
                now=self._clock.now(),
            )
        if result.outcome is not ExecutionCommandOutcome.ALLOW:
            if use_autonomous:
                approval.revoke_authorization(
                    decided.authorization.authorization_id,
                    organization_id=target.organization_id,
                    user_id=target.user_id,
                    reason="claim_blocked",
                )
            return _proof(
                candidate,
                "blocked",
                result.blocked_reason_code or "execution_blocked",
                revision_id=revision_id,
            )
        command_id = result.command_id
        effect = session.scalar(
            select(VenueSubmitEffect).where(VenueSubmitEffect.command_id == command_id)
        )
        if effect is None:
            raise ValueError("Durable demo effect missing.")
        if producer is not None:
            from app.services.blofin_activity_service import activity_provider

            producer.bind_entry(
                command_id, provider=self._activity_provider or activity_provider(self._settings)
            )
            session.commit()  # Verified position/binding is durable BEFORE dispatch leasing.
        dispatcher = self._dispatcher(session)
        if effect.state in {VenueSubmitEffectState.CREATED, VenueSubmitEffectState.LEASED}:
            owner = f"demo:{command_id}"
            effect = dispatcher.lease_effect(command_id=command_id, owner=owner)
            fence = int(effect.fencing_token)
            effect = dispatcher.authorize_dispatch(
                command_id=command_id, owner=owner, fencing_token=fence
            )
            if effect.state is VenueSubmitEffectState.DISPATCH_AUTHORIZED:
                dispatcher.attempt_governed_demo_send(
                    command_id=command_id,
                    owner=owner,
                    fencing_token=fence,
                    provider=self._get_provider(),
                    settings=self._settings,
                    plan=envelope.plan,
                )
        elif effect.state is VenueSubmitEffectState.DISPATCH_AUTHORIZED:
            dispatcher.recover_after_crash(command_id=command_id, owner="demo-recovery")
        session.commit()
        reason = self.reconcile_command(session, command_id=command_id)
        if producer is not None:
            try:
                producer.reconcile(command_id)
                session.commit()
            except ConflictError as error:
                if error.code != "experiment_account_unverified":
                    raise
                # A lost/stale identity after preflight keeps native reads
                # unavailable. It must not erase the committed uncertain send
                # identity or turn a safe dispatch refusal into another command.
                session.rollback()
        trade = session.scalar(
            select(JournalTrade).where(
                JournalTrade.organization_id == target.organization_id,
                JournalTrade.execution_lifecycle_id == command_id,
            )
        )
        return AutomatedPaperLoopProof(
            stage="filled" if trade is not None and trade.entry_price is not None else "dispatched",
            reason_code=reason,
            replayed=result.replayed,
            candidate_id=candidate.candidate_id,
            eligibility_id=envelope.lineage.eligibility_id,
            eligibility_state=envelope.lineage.eligibility_state.value,
            trade_plan_revision_id=revision_id,
            execution_command_id=command_id,
            paper_fill_id=_fill_id(session, command_id),
            journal_trade_id=trade.id if trade is not None else None,
            journal_status=trade.status.value if trade is not None else None,
        )

    def _apply_planned_leverage(
        self,
        session: Session,
        target: PaperScanTarget,
        candidate: Candidate,
        plan: object,
    ) -> str | None:
        """Write a configured plan's leverage once the plan has passed, before the entry.

        Called only after sizing, the stop-loss band, the exposure cap and
        approval accepted the stored plan, so a refused plan never writes. No-op
        for every other plan, or when the write is not allowed (the plan was then
        built on an exact read-back). The kill switch is re-read immediately
        before the write: the cycle's observation (unknown counts as on), the
        global flag, and a fresh read of the org switch (unreadable counts as on).
        Returns a block reason, or None to continue to the claim and the entry.
        """

        from app.services.autonomous_trading import kill_switch_refusal
        from app.services.demo_leverage_config import DemoLeverageValidationError

        assumption = getattr(getattr(plan, "risk_and_exits", None), "margin_assumption_id", None)
        if assumption != CONFIGURED_DEMO_MARGIN_ASSUMPTION:
            return None
        if not demo_leverage_write_allowed(self._settings):
            return None
        if not isinstance(plan, PlanSchema):
            return "demo_leverage_config_invalid"
        leverage, margin_mode = demo_plan_leverage(plan)
        if leverage is None:
            return "demo_leverage_config_invalid"
        # The owner's setting must still be what the plan was sized for.
        try:
            config = self._demo_leverage_settings(session, target)
        except DemoLeverageValidationError:
            return "demo_leverage_config_invalid"
        if config.leverage_decimal != leverage or config.margin_mode != margin_mode:
            return "demo_leverage_config_changed"
        observed_kill_switch = getattr(self, "_observed_kill_switch", None)
        killed = self._kill_switch_refusal(
            candidate, kill_switch_active=observed_kill_switch is not False
        )
        if killed is not None:
            return killed.reason_code
        fresh = kill_switch_refusal(self._settings, session, target.organization_id, observed=False)
        if fresh is not None:
            session.rollback()  # A failed read leaves the transaction unusable.
            return fresh
        session.commit()  # End the read; no DB transaction held over venue IO.
        try:
            # Owner-configured leverage and margin mode, demo host only, exact read-back.
            applied = self._get_provider().apply_configured_leverage(
                symbol=target.symbol, leverage=leverage, margin_mode=margin_mode
            )
        except Exception as exc:
            diagnostic = failure_diagnostics(exc, stage="leverage_write")
            return f"demo_{diagnostic['reason_code']}"
        _journal_leverage_write(
            session,
            organization_id=target.organization_id,
            user_id=target.user_id,
            applied=applied,
        )
        return None

    def _dispatcher(self, session: Session) -> VenueSubmitDispatcher:
        return VenueSubmitDispatcher(session, self._safety(session), clock=self._clock.now)

    def _safety(self, session: Session) -> SafetyEpochService:
        return SafetyEpochService(
            session, self._settings, RiskSettingsService(session, AuditService(session))
        )

    def _hold_profile_liquidation(
        self,
        session: Session,
        *,
        command: ExecutionCommand,
        effect: VenueSubmitEffect,
        liquidation_reason: str,
        protected: bool,
    ) -> None:
        """Arm the existing kill switch where it already applied, alert, label the read.

        A missing protection hold and a liquidation price through the stop use
        the same switch as the later unprotected fill. A liquidation price
        inside the 2x stop buffer only warns and alerts. An unreadable price is
        not stored as a price through the stop. This never closes or reduces
        the position and does not write leverage or margin mode.
        """

        disposition, arm_kill_switch = profile_liquidation_hold(
            liquidation_reason=liquidation_reason,
            protected=protected,
        )
        if liquidation_reason == "demo_post_fill_liquidation_unreadable":
            logger.warning(
                "BloFin demo liquidation price is unreadable after fill; "
                "command_id=%s protected=%s disposition=%s",
                command.id,
                protected,
                disposition,
            )
        through_stop = liquidation_reason == "demo_post_fill_liquidation_inside_stop"
        breached = through_stop or liquidation_reason == "demo_post_fill_liquidation_inside_buffer"
        if breached:
            logger.warning(
                "BloFin demo liquidation price breaches the stop or buffer after fill; "
                "command_id=%s disposition=%s",
                command.id,
                disposition,
            )
        if arm_kill_switch:
            reason = (
                "BloFin demo liquidation is through the stop; operator action required"
                if through_stop
                else "BloFin demo protection missing; operator action required"
            )
            KillSwitchService(session, AuditService(session), self._settings).activate(
                organization_id=command.organization_id,
                actor_user_id=command.user_id,
                payload=KillSwitchMutationRequest(confirm=True, reason=reason),
                source="demo_protection",
            )
        if breached:
            _alert_liquidation_through_stop(session, command, kill_switch_armed=arm_kill_switch)
        effect.reconciliation_disposition = disposition

    def reconcile_command(self, session: Session, *, command_id: UUID) -> str:
        """Read-only venue recovery runs despite the kill switch. Never resubmits."""
        with self._runtime.bind_session(session):
            command = session.get(ExecutionCommand, command_id)
            if command is None or (
                str(command.organization_id),
                str(command.user_id),
                str(command.account_id),
            ) != (
                self._settings.governed_blofin_demo_organization_id,
                self._settings.governed_blofin_demo_user_id,
                self._settings.governed_blofin_demo_account_id,
            ):
                return "demo_scope_mismatch"
            from app.services.owner_instruction_plans import load_plan_envelope

            # An owner instruction (Telegram) has no canonical envelope; its plan is
            # reconciled, laddered and journaled exactly like a bot plan.
            envelope = load_plan_envelope(
                session,
                self._runtime,
                command.revision_id,
                organization_id=command.organization_id,
                user_id=command.user_id,
            )
            if envelope.plan.execution_policy_version != DEMO_POLICY:
                return "demo_plan_required"
            completed = _resolved_lifecycle(session, command)
            if completed is not None:
                session.commit()
                return self._finish_closed(session, command, completed)
            effect = session.scalar(
                select(VenueSubmitEffect).where(VenueSubmitEffect.command_id == command_id)
            )
            if effect is None or effect.state in {
                VenueSubmitEffectState.CREATED,
                VenueSubmitEffectState.LEASED,
                VenueSubmitEffectState.PROVEN_UNSENT,
            }:
                if self._retire_orphaned_unsent(session, command, envelope.plan, effect):
                    return "demo_orphan_retired"
                return "demo_not_sent"
            if effect.reconciliation_disposition == "REJECTED":
                return "demo_rejected"
            client_order_id = effect.client_order_id
            session.commit()
            try:
                evidence = self._get_provider().reconcile(
                    plan=envelope.plan, client_order_id=client_order_id
                )
            except Exception:
                return self._ladder_without_entry_read(session, command, envelope.plan, effect)
            if evidence is None:
                if self._retire_venue_absent(session, command, envelope.plan, effect):
                    return "demo_venue_absent_retired"
                return "demo_ambiguous_operator_hold"
            self._safety(session).lock_epoch(
                organization_id=command.organization_id, account_id=command.account_id
            )
            completed = _resolved_lifecycle(session, command)
            if completed is not None:
                session.commit()
                return self._finish_closed(session, command, completed)
            if evidence.status in {"rejected"} and not evidence.fills:
                self._dispatcher(session).record_demo_order(command_id=command_id, rejected=True)
                session.commit()
                return "demo_rejected"
            self._dispatcher(session).record_demo_order(command_id=command_id)
            if (
                evidence.status == "live"
                and not evidence.fills
                and venue_trigger(envelope.plan) is not None
            ):
                return self._resting_trigger(session, command, envelope.plan)
            limit = venue_limit(envelope.plan)
            if limit is not None and evidence.status == "live" and not evidence.fills:
                return self._resting_limit(session, command, envelope.plan, limit, evidence)
            projector = CanonicalPaperExecutionService(
                session,
                self._settings,
                AuditService(session),
                self._runtime,
                safety_epochs=self._safety(session),
                clock=self._clock.now,
            )
            # These are reported fee amounts, never a normalized cost/net PnL.
            # Missing historical currency must not become inferred USDT money.
            fee_currency_verified = all(
                fact.fee_currency == envelope.plan.instrument_rules.settlement_currency
                for fact in evidence.fills
            )
            cumulative_fees = Decimal("0") if fee_currency_verified else None
            # Not settled: the first entry seen, or an open page Telegram has not taken yet.
            open_page_settled = not evidence.fills or _open_page_not_due(
                session, self._settings, command
            )
            for fact in sorted(evidence.fills, key=lambda item: (item.occurred_at, item.identity)):
                if cumulative_fees is not None:
                    cumulative_fees += fact.fee
                fill = self._dispatcher(session).apply_unique_fill(
                    command_id=command_id,
                    fill_quantity=fact.quantity,
                    fill_price=fact.price,
                    source_identity=fact.identity,
                    occurred_at=fact.occurred_at,
                    venue_source="blofin_demo",
                )
                projector.project_fill(
                    organization_id=command.organization_id,
                    user_id=command.user_id,
                    account_id=command.account_id,
                    command_id=command_id,
                    fill=fill,
                    revision_id=command.revision_id,
                    venue_fill_fee=fact.fee,
                    venue_fill_fee_currency=fact.fee_currency,
                    cumulative_fees=cumulative_fees,
                    demo_protection=evidence.protection_status,
                    demo_protection_order_ids=evidence.protection_order_ids,
                    demo_native_tpsl_id=evidence.native_tpsl_id,
                )
            exit_unavailable = False
            liquidation_hold: str | None = None
            if evidence.fills:
                projection = session.scalar(
                    select(ExecutionProjection).where(
                        ExecutionProjection.receipt_id == effect.receipt_id
                    )
                )
                if (
                    projection is not None
                    and cumulative_fees is not None
                    and projection.fees != cumulative_fees
                ):
                    projection.fees = cumulative_fees
                    projection.version = int(projection.version) + 1
                if evidence.status in {"canceled", "cancelled", "expired"}:
                    self._dispatcher(session).record_demo_terminal(command_id=command_id)
                if limit is not None:
                    self._note_limit_fill(session, command, envelope.plan, limit, evidence)
                if not open_page_settled:
                    _queue_trade_telegram(
                        session,
                        self._settings,
                        command,
                        envelope.plan,
                        opened=True,
                        filled_contracts=_filled_contracts(evidence),
                    )
                # Persist actual entry facts before separate bounded venue reads.
                # No DB transaction/epoch lock spans the exit provider IO.
                session.commit()
                if limit is not None and evidence.status == "partially_filled":
                    # Fail closed: keep what filled and cancel the rest now, so the stop
                    # and targets are sized on a position that no longer grows.
                    return self._resting_limit(session, command, envelope.plan, limit, evidence)
                assumption = envelope.plan.risk_and_exits.margin_assumption_id
                profile_fill = assumption == "verified-demo-read-leverage"
                configured_fill = assumption == "configured-demo-leverage"
                if profile_fill or configured_fill:
                    liquidation_reason = _demo_post_fill_liquidation(
                        self._get_provider(),
                        envelope.plan,
                        evidence.fills[-1].price,
                    )
                    # A cross position may omit liqPrice; for non-profile plans an
                    # unreadable price raises a warning alert, not a hold or close.
                    if configured_fill and liquidation_reason == (
                        "demo_post_fill_liquidation_unreadable"
                    ):
                        logger.warning(
                            "BloFin demo liquidation unreadable after configured fill; "
                            "command_id=%s",
                            command.id,
                        )
                        _alert_liquidation_unreadable(session, command)
                        liquidation_reason = None
                    if liquidation_reason is not None:
                        self._safety(session).lock_epoch(
                            organization_id=command.organization_id,
                            account_id=command.account_id,
                        )
                        self._hold_profile_liquidation(
                            session,
                            command=command,
                            effect=effect,
                            liquidation_reason=liquidation_reason,
                            protected=evidence.protected,
                        )
                        session.commit()
                        # Audit H-3: the hold is about margin, not the bot's exits. A
                        # stepped-exit trade still gets its exit proof and stop step,
                        # which only reduce the position (stop only while armed).
                        if not self._ladder_managed(envelope.plan):
                            return liquidation_reason
                        liquidation_hold = liquidation_reason
                try:
                    exit_evidence = self._get_provider().reconcile_exit(
                        plan=envelope.plan, entry=evidence
                    )
                except DemoPositionLineageError:
                    KillSwitchService(session, AuditService(session), self._settings).activate(
                        organization_id=command.organization_id,
                        actor_user_id=command.user_id,
                        payload=KillSwitchMutationRequest(
                            confirm=True,
                            reason="BloFin demo position differs from owned fills; operator hold",
                        ),
                        source="demo_protection",
                    )
                    if self._ladder_managed(envelope.plan):
                        # Audit H-3: no step on a position the bot cannot explain, but
                        # say so once; the BloFin backup stop is left in place.
                        _page_ladder_stopped(
                            self._settings, session, command, envelope.plan, "position_lineage"
                        )
                        self._refuse_demo_close(session, command, envelope.plan, "position_lineage")
                    session.commit()
                    return "demo_position_lineage_operator_hold"
                except Exception:
                    # Logged, not swallowed: a close that cannot be proven keeps the
                    # coin blocked, and the reason is needed to fix it (audit H-6).
                    logger.warning(
                        "demo_exit_proof_unavailable command_id=%s", command.id, exc_info=True
                    )
                    exit_evidence = None
                    exit_unavailable = True
                if exit_evidence is not None:
                    if self._demo_close(session, command).open:
                        # Fold the owner close's fills into the record first (reads only
                        # on a flat position: the step sends nothing without a position).
                        self._manage_demo_ladder(session, command, envelope.plan, evidence)
                    # Named by the recorded fills of our own ``cn`` orders, not by the
                    # request: an owner close finished it unless BloFin's stop fired too.
                    owner_closed = not any(
                        fill.category == "sl" for fill in exit_evidence.fills
                    ) and self._owner_close_recorded(session, command, exit_evidence)
                    try:
                        with session.begin_nested():
                            _, created = resolve_verified_demo_exit(
                                session,
                                runtime=self._runtime,
                                settings=self._settings,
                                epochs=self._safety(session),
                                command=command,
                                envelope=envelope,
                                evidence=exit_evidence,
                                exit_reason=OWNER_CLOSE_EXIT_REASON if owner_closed else None,
                            )
                        if created:  # a competing reconciler that lost does not page again
                            _queue_trade_telegram(
                                session, self._settings, command, envelope.plan, opened=False
                            )
                        session.commit()
                        return self._finish_closed(session, command, "demo_closed_reconciled")
                    except Exception:
                        KillSwitchService(session, AuditService(session), self._settings).activate(
                            organization_id=command.organization_id,
                            actor_user_id=command.user_id,
                            payload=KillSwitchMutationRequest(
                                confirm=True,
                                reason="BloFin demo exit projection requires operator review",
                            ),
                            source="demo_protection",
                        )
                        session.commit()  # Preserve previously committed entry facts.
                        return "demo_exit_projection_operator_hold"
                if not exit_unavailable and venue_trigger(envelope.plan) is not None:
                    # Only here: the exit proof found the trade still open.
                    slipped = self._trigger_fill_beyond_stop(
                        session, command, envelope.plan, evidence
                    )
                    if slipped is not None:
                        return slipped
                # A ladder entry has no attached TP/SL; the bot manages its exits.
                ladder_reason = self._manage_demo_ladder(session, command, envelope.plan, evidence)
                if ladder_reason is not None:
                    self._retire_trigger_stop(envelope.plan, evidence)
                if liquidation_hold is not None:
                    session.commit()  # The liquidation disposition stays the record.
                    return liquidation_hold
                if ladder_reason is not None:
                    effect.reconciliation_disposition = (
                        "DEMO_LADDER_" + (ladder_reason.removeprefix("demo_ladder_").upper()[:68])
                    )
                    session.commit()
                    return ladder_reason
            self._safety(session).lock_epoch(
                organization_id=command.organization_id, account_id=command.account_id
            )
            completed = _resolved_lifecycle(session, command)
            if completed is not None:
                session.commit()
                return self._finish_closed(session, command, completed)
            if evidence.fills and not evidence.protected:
                KillSwitchService(session, AuditService(session), self._settings).activate(
                    organization_id=command.organization_id,
                    actor_user_id=command.user_id,
                    payload=KillSwitchMutationRequest(
                        confirm=True,
                        reason="BloFin demo protection missing; operator action required",
                    ),
                    source="demo_protection",
                )
                reason = "demo_protection_failed_operator_hold"
                effect.reconciliation_disposition = (
                    "DEMO_PROTECTION_" + evidence.protection_status.upper()
                )
            else:
                reason = "demo_filled_protected" if evidence.fills else "demo_acknowledged_unfilled"
                effect.reconciliation_disposition = (
                    "DEMO_PROTECTED" if evidence.fills else "DEMO_UNFILLED"
                )
                if exit_unavailable:
                    reason = "demo_filled_protected_exit_unavailable"
                    effect.reconciliation_disposition = "DEMO_PROTECTED_EXIT_UNAVAILABLE"
            if evidence.status in {"canceled", "cancelled", "expired"}:
                self._dispatcher(session).record_demo_terminal(command_id=command_id)
                reason = (
                    "demo_cancelled_after_fill" if evidence.fills else "demo_cancelled_unfilled"
                )
                if limit is not None and not evidence.fills:
                    self._note_limit_unfilled(session, command, envelope.plan, limit)
            session.commit()
            return reason

    def _resting_limit(
        self,
        session: Session,
        command: ExecutionCommand,
        plan: PlanRevision,
        limit: VenueLimit,
        evidence: DemoOrderEvidence,
    ) -> str:
        """A Nested limit entry resting on BloFin, or partly filled.

        It stays claimed while it rests: its risk stays reserved and its coin taken, like
        any open entry. The bot cancels it at the signal's expiry, under any hold (the kill
        switch, which an equity stop arms; the daily loss lock; a paused bot), with the flag
        or demo data mode off, and at once after a partial fill (the filled part is kept).
        The reason is stored before the cancel goes out. The next reconcile reads the order
        back: ``canceled`` releases the reservation (or, partly filled, the exits are sized
        on the filled part); a fill that came first is adopted like any entry.
        """

        from app.services.demo_limit_entry import CANCEL_REQUESTED, PLACED, record_once

        reason = self._demo_ladder_hold(session, command)
        if reason is None and (
            getattr(self._settings, "governed_demo_nested_limit_entry", False) is not True
            or not demo_data_mode_enabled(self._settings)
        ):
            reason = "limit_entry_disabled"
        if reason is None and evidence.status == "partially_filled":
            reason = "partial_fill"
        if reason is None and self._clock.now() >= limit.rest_until:
            reason = "expired"
        if evidence.status == "live":
            record_once(session, self._settings, command, plan, limit, PLACED)
        if reason is not None:
            record_once(
                session, self._settings, command, plan, limit, CANCEL_REQUESTED, reason=reason
            )
        session.commit()
        if reason is None:
            return "demo_limit_resting"
        try:
            self._get_provider().cancel_limit_entry(plan=plan, evidence=evidence)
        except Exception:
            logger.warning("demo_limit_cancel_failed command_id=%s", command.id, exc_info=True)
            return "demo_limit_cancel_unconfirmed"
        logger.info("demo_limit_cancel command_id=%s reason=%s", command.id, reason)
        return "demo_limit_cancel_requested"

    def _note_limit_fill(
        self,
        session: Session,
        command: ExecutionCommand,
        plan: PlanRevision,
        limit: VenueLimit,
        evidence: DemoOrderEvidence,
    ) -> None:
        """The first fill seen of a limit entry: price, size, BloFin's fee, partial or not,
        and whether it came after the signal expired (the bot was down at the expiry)."""

        from app.services.demo_limit_entry import FILLED, record_once

        filled = sum((fill.quantity for fill in evidence.fills), Decimal("0"))
        average = sum((f.quantity * f.price for f in evidence.fills), Decimal("0")) / filled
        record_once(
            session,
            self._settings,
            command,
            plan,
            limit,
            FILLED,
            filled_contracts=str(filled),
            average_price=str(average),
            fees=str(sum((fill.fee for fill in evidence.fills), Decimal("0"))),
            fee_currency=",".join(sorted({f.fee_currency or "" for f in evidence.fills})),
            partial=str(filled < plan.quantity.value).lower(),
            after_expiry=str(
                min(f.occurred_at for f in evidence.fills) >= limit.rest_until
            ).lower(),
        )

    def _note_limit_unfilled(
        self, session: Session, command: ExecutionCommand, plan: PlanRevision, limit: VenueLimit
    ) -> None:
        """BloFin shows the limit entry cancelled with nothing filled: no trade."""

        from app.services.demo_limit_entry import CANCEL_REQUESTED, UNFILLED, record_once, recorded

        requested = recorded(session, command, CANCEL_REQUESTED)
        reason = "cancelled_on_venue" if requested is None else str(requested.get("reason", ""))
        record_once(session, self._settings, command, plan, limit, UNFILLED, reason=reason)

    def _resting_trigger(
        self,
        session: Session,
        command: ExecutionCommand,
        plan: PlanRevision,
    ) -> str:
        """A Telegram level instruction resting on BloFin as a trigger order.

        It stays claimed (its risk is reserved and the coin is taken) while it rests.
        Read-only recovery runs despite the kill switch; this one cancel does too,
        because a resting trigger would otherwise open a position later: the kill
        switch, the daily loss lock, the venue-trigger flag off and the plan's expiry
        each cancel it. The next reconcile reads it back as ``canceled`` (releasing
        the reservation) or ``effective`` (adopted like any bot entry).
        """

        from app.db.telegram_trade_instructions import (
            STATE_ARMED,
            STATE_ENTERED,
            STATE_RECEIVED,
            STATE_TRIGGERED,
            TelegramTradeInstructionRow,
        )
        from app.telegram_trade_instructions.composition import execution_refusal
        from app.telegram_trade_instructions.inbound import TRIGGER_RECOVERY_SECONDS

        hold = self._demo_ladder_hold(session, command)
        # The owner's instruction row (linked right after the claim): a cancelled,
        # expired or failed one may not fill, nor one whose arming never finished
        # (still ``received`` well after the message: the process died mid-arming).
        instruction = session.execute(
            select(
                TelegramTradeInstructionRow.state, TelegramTradeInstructionRow.received_at
            ).where(
                TelegramTradeInstructionRow.execution_command_id == command.id,
                TelegramTradeInstructionRow.organization_id == command.organization_id,
            )
        ).first()
        state = None if instruction is None else instruction[0]
        arming_lost = state == STATE_RECEIVED and (
            self._clock.now() - instruction[1] > timedelta(seconds=TRIGGER_RECOVERY_SECONDS)
        )
        reason: str | None = None
        if hold in {"kill_switch_active", "daily_loss_lock"}:
            reason = hold
        elif (
            not self._settings.telegram_trade_venue_triggers_enabled
            or not demo_data_mode_enabled(self._settings)
            or execution_refusal(self._settings) is not None
        ):
            reason = "venue_triggers_disabled"
        elif arming_lost or state not in {
            None,
            STATE_RECEIVED,
            STATE_ARMED,
            STATE_TRIGGERED,
            STATE_ENTERED,
        }:
            reason = "instruction_closed"
        elif self._clock.now() >= plan.valid_until:
            reason = "expired"
        session.commit()
        if reason is None:
            return "demo_trigger_resting"
        try:
            status = self._get_provider().cancel_trigger(plan=plan)
        except Exception:
            logger.warning("demo_trigger_cancel_failed command_id=%s", command.id, exc_info=True)
            return "demo_trigger_cancel_unconfirmed"
        logger.info(
            "demo_trigger_cancel command_id=%s reason=%s state=%s",
            command.id,
            reason,
            status.state,
        )
        return f"demo_trigger_cancel_{status.state}"

    def _trigger_fill_beyond_stop(
        self,
        session: Session,
        command: ExecutionCommand,
        plan: PlanRevision,
        evidence: DemoOrderEvidence,
    ) -> str | None:
        """A trigger's market order can slip in a fast market. Filled beyond the stop
        (the trade is already lost): close it at once with one reduce-only market order;
        the exit proof then closes the record. Outside the zone but before the stop: kept
        (the owner is told the actual R). None when there is nothing to do.

        Called only after the exit proof found the trade open. The position is read
        fresh (a stop that fired meanwhile leaves it flat: nothing is sent), and the one
        attempt is a stored audit event, so a restart never sends it again."""

        filled = sum((fill.quantity for fill in evidence.fills), Decimal("0"))
        if filled <= 0 or evidence.status not in {"filled", "canceled", "cancelled"}:
            return None
        average = sum((f.quantity * f.price for f in evidence.fills), Decimal("0")) / filled
        stop = plan.risk_and_exits.stop.value
        is_long = plan.side.value == "BUY"
        if (is_long and average > stop) or (not is_long and average < stop):
            return None
        action = "trigger_fill_beyond_stop_close"
        if self._audited(session, command, action):
            return None  # tried once already: the stops and the exit proof take it on
        session.commit()  # no transaction across the venue IO
        provider = self._get_provider()
        try:
            if provider.trigger_position(plan=plan) == 0:
                return None  # a stop closed it first; the exit proof records that
        except Exception:
            logger.warning("demo_trigger_position_unreadable command_id=%s", command.id)
            return "demo_trigger_fill_beyond_stop_position_unreadable"
        self._audit_trigger(session, command, plan, action)
        session.commit()  # the attempt is stored before the order goes out
        if not self._audited(session, command, action):
            # Unrecorded, a restart could send it twice: the stops close it instead.
            logger.warning("demo_trigger_slippage_unrecorded command_id=%s", command.id)
            return "demo_trigger_fill_beyond_stop_unrecorded"
        try:
            provider.close_trigger_fill(plan=plan, entry=evidence)
        except Exception:
            logger.warning(
                "demo_trigger_slippage_close_failed command_id=%s", command.id, exc_info=True
            )
            _alert_ladder_problem(self._settings, session, command, plan, "close_place_failed")
            session.commit()
            return "demo_trigger_fill_beyond_stop_close_failed"
        logger.warning(
            "demo_trigger_fill_beyond_stop command_id=%s average=%s stop=%s",
            command.id,
            average,
            stop,
        )
        return "demo_trigger_fill_beyond_stop_closing"

    def _audited(self, session: Session, command: ExecutionCommand, action: str) -> bool:
        return (
            session.scalar(
                select(AuditLog.id)
                .where(
                    AuditLog.organization_id == command.organization_id,
                    AuditLog.resource_type == "venue_trigger",
                    AuditLog.resource_id == str(command.id),
                    AuditLog.redacted_metadata["operation"].as_string() == action,
                )
                .limit(1)
            )
            is not None
        )

    def _audit_trigger(
        self,
        session: Session,
        command: ExecutionCommand,
        plan: PlanRevision,
        action: str,
        **metadata: str,
    ) -> None:
        from app.schemas.audit import AuditRecordCreate
        from app.schemas.common import AuditEventType

        AuditService(session).record(
            AuditRecordCreate(
                request_id=f"vt:{action[:20]}:{command.id}",
                trace_id=f"vt:{action[:20]}:{command.id}",
                event_type=AuditEventType.DEMO_LIFECYCLE_RECONCILED,
                resource_type="venue_trigger",
                action=action,
                user_id=command.user_id,
                organization_id=command.organization_id,
                resource_id=str(command.id),
                metadata={
                    "operator_job": "governed_demo_reconcile_pending",
                    "operation": action,
                    "instrument": plan.execution_instrument,
                    **metadata,
                },
            )
        )

    def sweep_released_triggers(self, session: Session, *, force: bool = False) -> tuple[str, ...]:
        """Low-frequency sweep (every ``LATE_TRIGGER_SWEEP``) of BloFin triggers whose
        claim was released as venue-absent, until their instruction expires.

        A response lost for longer than the send window is released; if the order still
        lands later it would rest (or fill) with no claim. Found resting: cancelled (and
        read back), the owner told. Found filled: adopted with a fresh claim on the same
        plan terms, so the governed loop manages it like any bot entry; a claim BLOCK
        closes it at once with one reduce-only order. The outcome is a stored audit
        event, so each one is handled once.
        """

        now = self._clock.now()
        if not force and _LATE_SWEEP_AT and now - _LATE_SWEEP_AT[0] < LATE_TRIGGER_SWEEP:
            return ()
        _LATE_SWEEP_AT[:] = [now]
        from app.services.mappers.trade_plan_mapper import trade_plan_revision_to_schema
        from app.services.owner_instruction_plans import OWNER_INSTRUCTION_AUTHORITY

        rows = session.execute(
            select(ExecutionCommand, TradePlanRevision)
            .join(TradePlanRevision, TradePlanRevision.id == ExecutionCommand.revision_id)
            .join(VenueSubmitEffect, VenueSubmitEffect.command_id == ExecutionCommand.id)
            .where(
                ExecutionCommand.organization_id
                == UUID(self._settings.governed_blofin_demo_organization_id),
                ExecutionCommand.account_id == UUID(self._settings.governed_blofin_demo_account_id),
                ExecutionCommand.outcome == ExecutionCommandOutcome.ALLOW,
                TradePlanRevision.plan_authority == OWNER_INSTRUCTION_AUTHORITY,
                # Past the expiry too: a POST that left before it can land within the
                # venue margin, and the last sweep must still see it.
                TradePlanRevision.valid_until > now - VENUE_ABSENCE_MARGIN - LATE_TRIGGER_SWEEP,
                VenueSubmitEffect.state == VenueSubmitEffectState.PROVEN_UNSENT,
                VenueSubmitEffect.dispatch_authorized_at.is_not(None),
            )
            .order_by(ExecutionCommand.created_at)
            .limit(20)
        ).all()
        found = [(command, trade_plan_revision_to_schema(row)) for command, row in rows]
        session.commit()
        outcomes: list[str] = []
        for command, plan in found:
            if venue_trigger(plan) is None or self._audited(
                session, command, "late_trigger_resolved"
            ):
                continue
            try:
                outcome = self._resolve_late_trigger(session, command, plan)
            except Exception:
                session.rollback()
                logger.warning("demo_late_trigger_failed command_id=%s", command.id, exc_info=True)
                continue
            if outcome is not None:
                outcomes.append(outcome)
        return tuple(outcomes)

    def _resolve_late_trigger(
        self, session: Session, command: ExecutionCommand, plan: PlanRevision
    ) -> str | None:
        provider = self._get_provider()
        status = provider.trigger_status(plan=plan)
        if status.state == "live":
            status = provider.cancel_trigger(plan=plan)
            if status.state == "canceled":
                return self._late_resolved(
                    session, command, plan, "cancelled", "BloFin showed it late; it was cancelled"
                )
        if status.state != "effective":
            return None  # absent, cancelled or unproven: asked again next sweep
        new_command = self._claim_late_fill(session, command, plan)
        if new_command is not None:
            return self._late_resolved(
                session,
                command,
                plan,
                "adopted",
                "BloFin filled it late; the bot took the trade over",
                adopted_by=str(new_command),
            )
        evidence = provider.reconcile(plan=plan, client_order_id=trigger_client_order_id(plan))
        if evidence is None or not evidence.fills:
            return None
        # The coin may also hold another trade (that is usually why the claim blocked):
        # only the late fill's own quantity is closed, reduce-only, never the net
        # position. The attempt is stored first, so a crash never sends it twice.
        if not self._audited(session, command, "late_trigger_close"):
            self._audit_trigger(session, command, plan, "late_trigger_close")
            session.commit()
            if not self._audited(session, command, "late_trigger_close"):
                return None  # unrecorded: asked again next sweep
            if provider.trigger_position(plan=plan) > 0:
                provider.close_trigger_fill(plan=plan, entry=evidence)
        return self._late_resolved(
            session,
            command,
            plan,
            "closed",
            "BloFin filled it late and the risk check refused it now; it was closed at market",
        )

    def _claim_late_fill(
        self, session: Session, command: ExecutionCommand, plan: PlanRevision
    ) -> UUID | None:
        """A fresh claim on the same plan terms (same trigger, so the same BloFin id),
        recorded as sent without any POST. None when the claim blocks."""

        from app.db.models import TradePlanRevision as PlanRow
        from app.schemas.execution_protocol import ExecutePaperPlanRequest
        from app.schemas.trade_plan import (
            AuthorizationChannel,
            AuthorizationDecision,
            TradePlanRevisionSemantic,
        )
        from app.services.approval_service import ApprovalService, assert_human_may_execute
        from app.services.execution_claim import ExecutionClaimHooks, PaperPlanClaimService
        from app.telegram_trade_instructions.owner_plan import insert_owner_plan

        # The same terms and validity (it starts before the fill, so the fill is read
        # as this plan's), under new plan ids derived from the released command: a
        # sweep that crashed half-way resumes the same plan, approval, authorization
        # and claim (each step reuses what exists) instead of starting another.
        payload = plan.model_dump(
            mode="python",
            include=set(TradePlanRevisionSemantic.model_fields),
        )
        payload.update(
            plan_id=uuid5(_LATE_NAMESPACE, f"late-plan:{command.id}"),
            revision_id=uuid5(_LATE_NAMESPACE, f"late-revision:{command.id}"),
        )
        semantic = TradePlanRevisionSemantic.model_validate(payload)
        equity = self._get_provider().read_demo_equity()
        row = session.get(PlanRow, semantic.revision_id) or insert_owner_plan(session, semantic)
        audit = AuditService(session)
        approval = ApprovalService(session, audit, clock=self._clock.now)
        pending = approval.create_for_plan_revision(
            revision_id=row.id,
            organization_id=row.organization_id,
            user_id=row.user_id,
            approval_reason="Owner Telegram instruction filled late on BloFin",
        )
        authorization = approval.issue_authorization(
            approval_id=pending.id,
            decision=AuthorizationDecision.APPROVE,
            organization_id=row.organization_id,
            user_id=row.user_id,
            channel=AuthorizationChannel.TELEGRAM,
        )
        assert_human_may_execute(authorization)
        session.commit()
        result = PaperPlanClaimService(
            session,
            self._settings,
            self._safety(session),
            clock=self._clock.now,
            hooks=ExecutionClaimHooks(demo_v2_equity=equity),
        ).claim(
            ExecutePaperPlanRequest(
                organization_id=row.organization_id,
                user_id=row.user_id,
                account_id=row.account_id,
                revision_id=row.id,
                authorization_id=authorization.authorization_id,
                idempotency_key=f"telegram-instruction-late:{command.id}",
            )
        )
        session.commit()
        if result.outcome is not ExecutionCommandOutcome.ALLOW or result.command_id is None:
            logger.warning(
                "demo_late_trigger_claim_blocked command_id=%s reason=%s",
                command.id,
                result.blocked_reason_code,
            )
            return None
        effect = session.scalar(
            select(VenueSubmitEffect).where(VenueSubmitEffect.command_id == result.command_id)
        )
        if effect is not None and effect.state is VenueSubmitEffectState.CREATED:
            self._dispatcher(session).adopt_late_venue_order(command_id=result.command_id)
        session.commit()
        return result.command_id

    def _late_resolved(
        self,
        session: Session,
        command: ExecutionCommand,
        plan: PlanRevision,
        outcome: str,
        words: str,
        **metadata: str,
    ) -> str:
        self._audit_trigger(
            session, command, plan, "late_trigger_resolved", outcome=outcome, **metadata
        )
        _tell_owner_late_trigger(self._settings, session, command, plan, words)
        session.commit()
        logger.warning("demo_late_trigger command_id=%s outcome=%s", command.id, outcome)
        return f"demo_late_trigger_{outcome}"

    def _retire_trigger_stop(self, plan: PlanRevision, evidence: DemoOrderEvidence) -> None:
        """One stop per trade, as for a bot ladder: once the bot's backup stop rests,
        the fired trigger's attached stop (BloFin's own TP/SL) is cancelled. Without a
        backup stop it stays as the trade's exchange-side stop."""

        if (
            not attached_stop_entry(plan)
            or not evidence.fills
            or not evidence.order_id
            or evidence.order_id in _TRIGGER_STOPS_RETIRED
            or not getattr(self._settings, "governed_demo_ladder_backup_stop", False)
        ):
            return
        try:
            provider = self._get_provider()
            venue = provider.partial_exit_venue(
                plan, entry_client_order_id=evidence.client_order_id
            )
            if venue.backup_stop() is None:
                return  # keep the attached stop until the backup stop rests
            if provider.cancel_trigger_attached_stop(plan=plan, entry_order_id=evidence.order_id):
                _TRIGGER_STOPS_RETIRED.add(evidence.order_id)
        except Exception:
            logger.warning(
                "demo_trigger_attached_stop_kept order_id=%s", evidence.order_id, exc_info=True
            )

    def _ladder_managed(self, plan: PlanRevision) -> bool:
        """The bot, not an attached BloFin TP/SL, manages this plan's exits."""

        # Without fills a ladder plan reads as a LadderRefusal, any other plan as None.
        return partial_exits_enabled(self._settings, BLOFIN_DEMO_VENUE) and (
            demo_entry_terms(plan, ()) is not None
        )

    def _ladder_without_entry_read(
        self,
        session: Session,
        command: ExecutionCommand,
        plan: PlanRevision,
        effect: VenueSubmitEffect,
    ) -> str:
        """Audit H-3: an unreadable entry order does not stop a stepped-exit trade's exits.

        A finished entry's recorded fills cannot change, so the stop and target
        step runs from them; the step reads the BloFin position itself and holds
        on any mismatch. Recorded fills without a finished entry cannot size the
        exits safely: no step and one page. Nothing here touches the backup stop.
        """

        reason = "demo_reconciliation_unavailable"
        if not self._ladder_managed(plan):
            return reason
        logger.warning("demo_entry_read_failed command_id=%s", command.id, exc_info=True)
        fills, status = _recorded_entry(session, command, plan, effect)
        if status is None:
            if fills:
                _page_ladder_stopped(self._settings, session, command, plan, "entry_unreadable")
                self._refuse_demo_close(session, command, plan, "entry_unreadable")
            session.commit()
            return reason
        recorded = DemoOrderEvidence(
            order_id="",
            client_order_id=effect.client_order_id,
            status=status,
            fills=fills,
            protected=False,
            protection_status="unavailable",
        )
        self._manage_demo_ladder(session, command, plan, recorded)
        session.commit()
        return reason

    def _demo_ladder_hold(self, session: Session, command: ExecutionCommand) -> str | None:
        from app.db.models import AccountRiskAccountingState
        from app.workers.repository import WorkerHeartbeatRepository

        kill_switch = KillSwitchService(session, AuditService(session), self._settings)

        def paused() -> bool:
            row = WorkerHeartbeatRepository(session).get_by_name(self._settings.worker_name)
            return bool(row is not None and row.paused)

        def daily_locked() -> bool:
            return bool(
                session.scalar(
                    select(AccountRiskAccountingState.daily_locked).where(
                        AccountRiskAccountingState.organization_id == command.organization_id,
                        AccountRiskAccountingState.account_id == command.account_id,
                    )
                )
            )

        return demo_ladder_hold_reason(
            kill_blocked=lambda: kill_switch.is_execution_blocked(
                organization_id=command.organization_id
            ),
            paused=paused,
            daily_locked=daily_locked,
        )

    def _demo_ladder_store(
        self, session: Session, command: ExecutionCommand, terms: PartialExitTerms
    ) -> DemoExitStore:
        return PositionExitDemoStore(
            session, organization_id=command.organization_id, base=terms.open_state()
        )

    def _manage_demo_ladder(
        self,
        session: Session,
        command: ExecutionCommand,
        plan: PlanRevision,
        evidence: DemoOrderEvidence,
    ) -> str | None:
        """One bot-managed partial-exit step, or None for the existing path.

        None unless the demo partial-exit flag is on and the plan is a ladder,
        so with the flag off nothing here reads or writes anything.
        """

        if not partial_exits_enabled(self._settings, BLOFIN_DEMO_VENUE):
            return None
        terms = demo_entry_terms(plan, evidence.fills)
        if terms is None:
            return None
        if evidence.status not in {"filled", "canceled", "cancelled", "expired"}:
            return "demo_ladder_entry_open"  # a live entry remainder can still add size
        if isinstance(terms, LadderRefusal):
            self._arm_ladder_kill_switch(session, command, f"ladder unmanageable: {terms.reason}")
            self._refuse_demo_close(session, command, plan, "ladder_unmanageable")
            if evidence.fills:  # no fill, nothing of ours to guard
                self._protect_unsplittable(session, command, plan, evidence)
            return "demo_ladder_unmanageable_operator_hold"
        _clear_ladder_stopped(command.id)  # the step runs again; a new stop pages again
        # The kill switch, pause and loss lock still let a crossed stop close
        # (the manager blocks targets only); any other hold touches no venue.
        hold = self._demo_ladder_hold(session, command)
        if hold is not None and hold not in STOP_ONLY_HOLD_REASONS:
            return f"demo_ladder_held_{hold}"  # an owner's close waits too
        # The owner's "Close now": runs under the kill switch, pause and loss lock.
        close = self._demo_close(session, command)
        close_requested = close.open
        recorder: _AddedRecorder | None = None
        try:
            store: DemoExitStore = self._demo_ladder_store(session, command, terms)
            if demo_ladder_pages_enabled(self._settings):
                # What this step newly records gets a message (nothing a replay,
                # a restart or a competing worker recorded).
                recorder = _AddedRecorder(store)
                store = recorder
            backup_stop = bool(getattr(self._settings, "governed_demo_ladder_backup_stop", False))
            # With the backup stop off, nothing changes: no entry identity is passed.
            venue = (
                self._get_provider().partial_exit_venue(
                    plan, entry_client_order_id=evidence.client_order_id
                )
                if backup_stop
                else self._get_provider().partial_exit_venue(plan)
            )
            bars: tuple[object, ...] = ()
            now = self._clock.now()
            if not close_requested:
                # The owner's close-at-level (Telegram): the mark reached it -> close now.
                close = self._demo_close_at(session, command, plan, venue, close, now)
                close_requested = close.open
            if terms.runner_rule is not None:
                try:
                    bars = venue.closed_bars(
                        evaluated_at=now, limit=terms.runner_rule.lookback_bars + 2
                    )
                except Exception:
                    logger.warning("demo_ladder_bars_unavailable command_id=%s", command.id)
            partials = self._owner_partials(session, command)
            manager = GovernedDemoPartialExitManager(
                settings=self._settings,
                venue=venue,
                store=store,
                hold=lambda organization_id: self._demo_ladder_hold(session, command),
                backup_stop=backup_stop,
                breakeven=bool(getattr(self._settings, "governed_demo_ladder_breakeven", True)),
                resting_targets=getattr(
                    self._settings, "governed_demo_ladder_resting_targets", False
                )
                is True,
            )
            report = manager.step(
                DemoLadderPosition(command.organization_id, command.id, terms),
                bars=bars,  # type: ignore[arg-type]
                evaluated_at=now,
                close_requested=close_requested,
                owner_attempts=close.attempts,
                owner_cancelled_resting=close.cancelled_resting,
                owner_stops=self._owner_stops(session, command),
                owner_partials=partials,
                partial_blocked=self._partial_blocked(plan, venue, partials, backup_stop),
            )
        except Exception:
            logger.warning("demo_ladder_step_failed command_id=%s", command.id, exc_info=True)
            session.rollback()
            _alert_ladder_problem(self._settings, session, command, plan, "step_failed")
            return "demo_ladder_unavailable"
        for problem in report.alerts:
            _alert_ladder_problem(self._settings, session, command, plan, problem)
        self._tell_owner_stop_skips(session, command, plan, manager.owner_skips)
        self._follow_owner_partial(session, command, plan, terms, report, store, now)
        if report.status == "held" and report.reason == "venue_position_mismatch":
            since = _MISMATCH_SINCE.setdefault(command.id, now)
            if now - since >= MISMATCH_ALERT_AFTER:
                _alert_ladder_problem(self._settings, session, command, plan, "position_mismatch")
        else:
            _MISMATCH_SINCE.pop(command.id, None)
        logger.info(
            "demo_ladder_step command_id=%s status=%s reason=%s placed=%s alerts=%s",
            command.id,
            report.status,
            report.reason,
            ",".join(report.placed),
            ",".join(report.alerts),
        )
        if recorder is not None:
            self._queue_ladder_update(session, command, plan, terms, recorder)
        if close_requested:
            self._follow_owner_close(
                session, command, plan, report, now, close.stuck_since, close.stuck_spells
            )
        if report.status == "held":
            reason = report.reason.split(":", 1)[0]
            if reason in OPERATOR_HOLD_REASONS or reason == "fill_refused":
                self._arm_ladder_kill_switch(session, command, f"ladder held: {report.reason}")
                if close_requested and reason in OWNER_CLOSE_REFUSALS:
                    self._refuse_demo_close(session, command, plan, reason)
                return "demo_ladder_operator_hold"
            return f"demo_ladder_held_{reason}"
        if report.status == "closed":
            return "demo_ladder_flat_awaiting_exit_proof"
        return f"demo_ladder_{report.status}"

    def _tell_owner_stop_skips(
        self,
        session: Session,
        command: ExecutionCommand,
        plan: PlanRevision,
        skips: Sequence[object],
    ) -> None:
        """The ladder did not apply an owner's stop move: record it once and tell the owner
        ("Stop move not applied: <reason>"). Fail-soft; a database error is re-raised."""

        if not skips:
            return
        from app.services.demo_ladder_telegram import queue_owner_stop_skipped_telegram
        from app.services.demo_owner_requests import (
            owner_stop_requests,
            record_owner_stop_skip,
        )

        try:
            requests = {
                request.sequence: request
                for request in owner_stop_requests(
                    session, organization_id=command.organization_id, command_id=command.id
                )
            }
            for skip in skips:
                request = requests.get(getattr(skip, "sequence", 0))
                if request is None:
                    continue
                if record_owner_stop_skip(
                    session,
                    command=command,
                    request=request,
                    reason=str(getattr(skip, "reason", "")),
                    detail=str(getattr(skip, "detail", "")),
                    at=self._clock.now(),
                ):
                    queue_owner_stop_skipped_telegram(
                        session,
                        self._settings,
                        organization_id=command.organization_id,
                        trade_key=command.id,
                        sequence=request.sequence,
                        symbol=plan.execution_instrument,
                        detail=str(getattr(skip, "detail", "")),
                    )
            session.commit()
        except SQLAlchemyError:
            raise
        except Exception:
            logger.warning(
                "demo_stop_move_skip_notice_failed command_id=%s", command.id, exc_info=True
            )

    def _demo_close(self, session: Session, command: ExecutionCommand) -> DemoCloseState:
        """The owner's close request for this trade. An unreadable record reads as none."""

        try:
            return demo_close_state(
                session, organization_id=command.organization_id, command_id=command.id
            )
        except SQLAlchemyError:
            raise
        except Exception:
            logger.warning("demo_close_request_unreadable command_id=%s", command.id)
            return DemoCloseState()

    def _owner_stops(
        self, session: Session, command: ExecutionCommand
    ) -> tuple[OwnerStopTarget, ...]:
        """The owner's stop move requests (Telegram). Unreadable reads as none."""

        from app.services.demo_owner_requests import owner_stop_requests

        try:
            requests = owner_stop_requests(
                session, organization_id=command.organization_id, command_id=command.id
            )
        except SQLAlchemyError:
            raise
        except Exception:
            logger.warning("demo_stop_move_request_unreadable command_id=%s", command.id)
            return ()
        return tuple(
            OwnerStopTarget(r.sequence, r.stop, r.breakeven, r.requested_at) for r in requests
        )

    def _owner_partials(
        self, session: Session, command: ExecutionCommand
    ) -> tuple[OwnerPartialTarget, ...]:
        """The owner's open partial close requests (Telegram). Unreadable reads as none."""

        from app.services.demo_owner_requests import open_partial_closes

        try:
            return open_partial_closes(
                session, organization_id=command.organization_id, command_id=command.id
            )
        except SQLAlchemyError:
            raise
        except Exception:
            logger.warning("demo_partial_close_request_unreadable command_id=%s", command.id)
            return ()

    @staticmethod
    def _partial_blocked(
        plan: PlanRevision,
        venue: object,
        partials: Sequence[OwnerPartialTarget],
        backup_stop: bool,
    ) -> str | None:
        """Why an owner partial close must not run, or None.

        A ladder entry carries no TP/SL, and the bot's backup stop is "the whole position"
        (size -1), which BloFin shrinks with the position (measured on the demo, 26 Nov).
        A fired trigger entry also carries BloFin's own attached stop until the backup stop
        rests and replaces it; how that one is sized after a part is closed was never
        measured, so a partial close waits for the backup stop (and is refused if it is
        not on)."""

        if not partials or not attached_stop_entry(plan):
            return None
        if not backup_stop:
            return "attached_stop"
        try:
            return None if venue.backup_stop() is not None else "attached_stop"  # type: ignore[attr-defined]
        except Exception:
            return "attached_stop"

    def _follow_owner_partial(
        self,
        session: Session,
        command: ExecutionCommand,
        plan: PlanRevision,
        terms: PartialExitTerms,
        report: DemoStepReport,
        store: DemoExitStore,
        now: datetime,
    ) -> None:
        """Record what the step did for the owner's partial close and tell the owner once.

        Cancelled resting targets (for the close, or because they were larger than their
        leg) are recorded so they never count as failed resting attempts. ``done`` and
        ``refused`` are answered once per request (an audit event; the message follows only
        the first time), a send that raised is counted toward the retry cap."""

        from app.services.demo_ladder_telegram import queue_owner_partial_close_telegram
        from app.services.demo_owner_requests import (
            record_partial_answer,
            record_partial_cancelled,
        )

        partial = report.partial
        if partial is None and not report.resized_cancelled:
            return
        try:
            sequence = partial.sequence if partial is not None else 0
            record_partial_cancelled(
                session,
                command=command,
                sequence=sequence,
                order_ids=tuple(
                    sorted({*(partial.cancelled if partial else ()), *report.resized_cancelled})
                ),
                at=now,
            )
            if partial is not None and partial.status in ("done", "refused", "failed"):
                recorded = record_partial_answer(
                    session,
                    command=command,
                    sequence=partial.sequence,
                    kind=partial.status,
                    reason=partial.reason,
                    quantity=partial.quantity if partial.status == "done" else None,
                    price=partial.price,
                    at=now,
                )
                if recorded and partial.status != "failed":
                    after = store.load(command.id)
                    state = rebuild_position_state(
                        terms.open_state(), fills=after.fills, stop_moves=after.stop_moves
                    )
                    queue_owner_partial_close_telegram(
                        session,
                        self._settings,
                        organization_id=command.organization_id,
                        trade_key=command.id,
                        sequence=partial.sequence,
                        symbol=plan.execution_instrument,
                        state=state,
                        contract_multiplier=plan.instrument_rules.contract_multiplier,
                        done=partial.status == "done",
                        reason=partial.reason,
                        quantity=partial.quantity,
                        price=partial.price,
                    )
            session.commit()
        except SQLAlchemyError:
            raise
        except Exception:
            logger.warning(
                "demo_partial_close_follow_failed command_id=%s", command.id, exc_info=True
            )

    def _demo_close_at(
        self,
        session: Session,
        command: ExecutionCommand,
        plan: PlanRevision,
        venue: object,
        close: DemoCloseState,
        now: datetime,
    ) -> DemoCloseState:
        """Open the owner close once the mark reached the owner's close-at level.

        Returns the (possibly new) close state; any failure leaves it unchanged, so the
        normal protective step runs."""

        from app.services.demo_owner_requests import close_at_request, trigger_close_at

        try:
            request = close_at_request(
                session, organization_id=command.organization_id, command_id=command.id
            )
            if request is None:
                return close
            mark = venue.mark_price()  # type: ignore[attr-defined]
            if not isinstance(mark, Decimal) or not request.reached(mark):
                return close
            trigger_close_at(
                session,
                command=command,
                request=request,
                mark=mark,
                at=now,
                symbol=str(plan.execution_instrument),
            )
        except SQLAlchemyError:
            raise
        except Exception:
            logger.warning("demo_close_at_unreadable command_id=%s", command.id)
            return close
        logger.info("demo_close_at_reached command_id=%s", command.id)
        return self._demo_close(session, command)

    def _owner_close_recorded(
        self, session: Session, command: ExecutionCommand, exit_evidence: object
    ) -> bool:
        """A closing fill in the exit proof is a recorded fill of our own owner close."""

        try:
            rows = session.execute(
                select(PositionExitEventRow.event_key, PositionExitEventRow.evidence).where(
                    PositionExitEventRow.organization_id == command.organization_id,
                    PositionExitEventRow.execution_lifecycle_id == command.id,
                    PositionExitEventRow.venue == BLOFIN_DEMO_VENUE,
                    PositionExitEventRow.event_kind == "fill",
                )
            ).all()
        except SQLAlchemyError:
            raise
        except Exception:
            return False
        owner_orders = {
            key.split(":")[1]
            for key, evidence in rows
            if isinstance(evidence, dict)
            and evidence.get("reason") == OWNER_CLOSE_REASON
            and key.count(":") == 2
        }
        return any(
            getattr(fill, "order_id", None) in owner_orders
            for fill in getattr(exit_evidence, "fills", ())
        )

    def _follow_owner_close(
        self,
        session: Session,
        command: ExecutionCommand,
        plan: PlanRevision,
        report: DemoStepReport,
        now: datetime,
        stuck_since: datetime | None = None,
        stuck_spells: int = 0,
    ) -> None:
        """Record what the owner close did; refuse a request that cannot finish.

        Sent: recorded once, only when BloFin accepted the order. A send that raised
        counts as an attempt. Attempts used up, or a position mismatch or uncancellable
        target lasting ``OWNER_CLOSE_STUCK_AFTER``, refuse the request (one page) so it
        does not stay open; the normal stop and target management never stopped.

        ``stuck_since`` is when the request last became unable to send, read from its
        stored audit events before this step (``DemoCloseState.stuck_since``). Nothing is
        kept in memory, so a worker restart neither resets nor shortens the limit. The
        start of a stuck spell is recorded once. Its end is recorded once, and only when
        a close is sent again (accepted or raised): a step that sends nothing (a close in
        flight, an early hold) leaves the spell open, so a position that flaps between
        differing and idle still reaches the limit and writes no rows while it flaps.
        ``stuck_spells`` spells per request at most (``MAX_OWNER_CLOSE_STUCK_SPELLS``):
        the next one refuses the request instead of starting.
        """

        outcome = report.owner_close
        if report.owner_cancelled:  # never counted as failed resting attempts later
            self._note_demo_close(session, command, "cancelled", order_ids=report.owner_cancelled)
        if outcome in ("waiting", "mismatch"):
            if stuck_since is None and stuck_spells >= MAX_OWNER_CLOSE_STUCK_SPELLS:
                self._refuse_demo_close(session, command, plan, "owner_close_stuck_repeatedly")
            elif stuck_since is None:
                self._note_demo_close(session, command, "stuck", reason=outcome)
            elif now - stuck_since >= OWNER_CLOSE_STUCK_AFTER:
                reason = (
                    "venue_position_mismatch" if outcome == "mismatch" else "targets_not_cancelled"
                )
                self._refuse_demo_close(session, command, plan, reason)
            return
        if stuck_since is not None and outcome in ("sent", "failed"):
            self._note_demo_close(session, command, "unstuck")
        if outcome == "sent":
            self._note_demo_close(session, command, "sent", placed=report.owner_sent)
        elif outcome == "failed":
            self._note_demo_close(session, command, "failed")
        elif outcome == "exhausted":
            self._refuse_demo_close(session, command, plan, "owner_close_attempts_exhausted")
        elif outcome == "no_id":
            self._refuse_demo_close(session, command, plan, "owner_close_ids_exhausted")

    def _refuse_demo_close(
        self, session: Session, command: ExecutionCommand, plan: PlanRevision, reason: str
    ) -> None:
        """The bot cannot explain this position: an open owner's close is refused (once)."""

        if self._demo_close(session, command).open and self._note_demo_close(
            session, command, "refused", reason=reason
        ):
            _alert_ladder_problem(self._settings, session, command, plan, "owner_close_refused")

    def _note_demo_close(
        self,
        session: Session,
        command: ExecutionCommand,
        event: Literal["sent", "failed", "cancelled", "refused", "stuck", "unstuck"],
        *,
        reason: str | None = None,
        placed: tuple[str, ...] = (),
        order_ids: tuple[str, ...] = (),
    ) -> bool:
        return record_demo_close_event(
            session,
            command=command,
            event=event,
            at=self._clock.now(),
            reason=reason,
            client_order_ids=placed,
            order_ids=order_ids,
        )

    def _queue_ladder_update(
        self,
        session: Session,
        command: ExecutionCommand,
        plan: PlanRevision,
        terms: PartialExitTerms,
        recorder: _AddedRecorder,
    ) -> None:
        """Queue the take-profit / stop update for what this step newly recorded.

        The event is a fill id or stop-move key entering the durable record for the
        first time, and the message is queued on this session (sent after commit), so
        a replay or restart that records nothing new sends nothing. Fail-soft like
        ``_queue_trade_telegram``: a database error is re-raised, anything else logged.
        """

        try:
            after = recorder.load(command.id)
            state = rebuild_position_state(
                terms.open_state(), fills=after.fills, stop_moves=after.stop_moves
            )
            # Everything recorded but not added by this step counts as already announced.
            update = ladder_update(
                before_fill_ids=frozenset(f.fill_id for f in after.fills) - recorder.fill_ids,
                before_move_keys=frozenset(m.key for m in after.stop_moves) - recorder.move_keys,
                after=state,
            )
            if update is None:
                return
            queue_demo_ladder_update_telegram(
                session,
                self._settings,
                organization_id=command.organization_id,
                trade_key=command.id,
                update=update,
                symbol=plan.execution_instrument,
                strategy=_strategy_name(session, plan, command.organization_id),
                timeframe=plan.timeframe,
                contract_multiplier=plan.instrument_rules.contract_multiplier,
            )
        except SQLAlchemyError:
            raise
        except Exception:
            logger.warning(
                "demo_ladder_update_telegram_failed command_id=%s", command.id, exc_info=True
            )

    def _protect_unsplittable(
        self,
        session: Session,
        command: ExecutionCommand,
        plan: PlanRevision,
        evidence: DemoOrderEvidence,
    ) -> None:
        """Audit H-3: a fill that cannot be split into legs still gets its stop.

        The entry carries no attached stop, so the whole position is guarded at the
        plan's stop: the BloFin backup stop (flag on) and the bot's own check, which
        closes the whole position reduce-only once the stop is crossed. The kill
        switch is already armed; a crossed stop still closes under it, as in ``step``.
        Runs every cycle and is idempotent. A failure pages.
        """

        try:
            backup_stop = bool(getattr(self._settings, "governed_demo_ladder_backup_stop", False))
            provider = self._get_provider()
            venue = (
                provider.partial_exit_venue(plan, entry_client_order_id=evidence.client_order_id)
                if backup_stop
                else provider.partial_exit_venue(plan)
            )
            report = protect_unsplittable_position(
                venue,
                command_id=command.id,
                stop=plan.risk_and_exits.stop.value,
                long=plan.side is EntrySide.BUY,
                owned=sum((fill.quantity for fill in evidence.fills), Decimal("0")),
                backup_stop=backup_stop,
            )
        except Exception:
            logger.warning(
                "demo_ladder_unsplittable_failed command_id=%s", command.id, exc_info=True
            )
            session.rollback()
            _alert_ladder_problem(self._settings, session, command, plan, "step_failed")
            return
        for problem in report.alerts:
            _alert_ladder_problem(self._settings, session, command, plan, problem)
        logger.info(
            "demo_ladder_unsplittable command_id=%s status=%s reason=%s placed=%s alerts=%s",
            command.id,
            report.status,
            report.reason,
            ",".join(report.placed),
            ",".join(report.alerts),
        )

    def _arm_ladder_kill_switch(
        self, session: Session, command: ExecutionCommand, detail: str
    ) -> None:
        KillSwitchService(session, AuditService(session), self._settings).activate(
            organization_id=command.organization_id,
            actor_user_id=command.user_id,
            payload=KillSwitchMutationRequest(
                confirm=True,
                reason=f"BloFin demo partial exits need operator review; {detail}"[:200],
            ),
            source="demo_protection",
        )

    def _finish_closed(self, session: Session, command: ExecutionCommand, reason: str) -> str:
        """Retry stored admission after a durable close, including worker restart."""
        from app.experiments.native_producer import ORIGIN

        if reason != "demo_closed_reconciled":
            return reason
        origin = session.scalar(
            select(AuditLog.id).where(
                AuditLog.organization_id == command.organization_id,
                AuditLog.user_id == command.user_id,
                AuditLog.resource_type == "experiment_execution",
                AuditLog.resource_id == str(command.revision_id),
                AuditLog.redacted_metadata["operation"].as_string() == ORIGIN,
            )
        )
        if origin is None:
            session.commit()
            return reason
        membership = session.scalar(
            select(Membership).where(
                Membership.organization_id == command.organization_id,
                Membership.user_id == command.user_id,
            )
        )
        if membership is None or membership.role not in {
            MembershipRole.OWNER,
            MembershipRole.TRADER,
        }:
            session.commit()
            return "demo_closed_reconciled_sample_ownership_hold"
        tenant = TenantContext(
            organization_id=command.organization_id,
            user_id=command.user_id,
            email="",
            membership_role=membership.role,
        )
        try:
            with session.begin_nested():
                outcome = BloFinNativeOutcomeProducer(
                    session, self._settings, tenant, clock=self._clock.now
                ).reconcile(command.id)
            session.commit()
        except (ConflictError, ValueError):
            session.rollback()
            return "demo_closed_reconciled_sample_unavailable"
        return (
            "demo_closed_reconciled_sample_admitted"
            if outcome.closure_verified
            else "demo_closed_reconciled_sample_unavailable"
        )

    def _reconcile_isolated(self, session: Session, command_id: UUID) -> str:
        """One command's failure never stops the others (audit H-4)."""

        try:
            return self.reconcile_command(session, command_id=command_id)
        except Exception:
            logger.error(
                "governed_demo_reconcile_command_failed command_id=%s", command_id, exc_info=True
            )
            session.rollback()
            return "demo_reconcile_failed"

    def _past_send_window(
        self,
        plan: PlanRevision,
        *,
        command: ExecutionCommand | None = None,
        effect: VenueSubmitEffect | None = None,
    ) -> bool:
        """True once no POST can still pass its final gate, plus the venue margin.

        A BloFin trigger plan is valid until the instruction expires (hours), but its
        one POST must start within seconds of dispatch (or, never dispatched, of the
        claim): that bound ends its window, so a lost response or a crash before the
        POST does not hold the claim until the expiry."""

        deadline = plan.valid_until
        if venue_trigger(plan) is not None:
            from app.providers.exchange.governed_blofin_trigger import trigger_send_deadline

            anchor = effect.dispatch_authorized_at if effect is not None else None
            if anchor is None and command is not None:
                anchor = command.created_at
            deadline = trigger_send_deadline(plan, anchor=anchor)
        return self._clock.now() > deadline + VENUE_ABSENCE_MARGIN

    def _record_retirement(
        self, session: Session, command: ExecutionCommand, plan: PlanRevision, *, action: str
    ) -> None:
        from app.schemas.audit import AuditRecordCreate
        from app.schemas.common import AuditEventType

        AuditService(session).record(
            AuditRecordCreate(
                request_id=f"reconcile-retire-{command.id}",
                trace_id=f"reconcile-retire-{command.id}",
                event_type=AuditEventType.DEMO_LIFECYCLE_RECONCILED,
                resource_type="venue_submit_effect",
                action=action,
                user_id=command.user_id,
                organization_id=command.organization_id,
                resource_id=str(command.id),
                metadata={
                    "operator_job": "governed_demo_reconcile_pending",
                    "plan_valid_until": plan.valid_until.isoformat(),
                    "audit": "H-4",
                },
            )
        )

    def _retire_orphaned_unsent(
        self,
        session: Session,
        command: ExecutionCommand,
        plan: PlanRevision,
        effect: VenueSubmitEffect | None,
    ) -> bool:
        """Retire a created or leased command that never reached dispatch (audit H-4).

        Past plan expiry plus margin no send can pass its gate. ``fence_proven_unsent``
        refuses anything dispatch-authorized or uncertain, so a command that may have
        posted is never retired. Never raises: a refusal keeps the command.
        """

        if effect is None or effect.state not in {
            VenueSubmitEffectState.CREATED,
            VenueSubmitEffectState.LEASED,
        }:
            return False
        if not self._past_send_window(plan, command=command, effect=effect):
            return False
        try:
            with session.begin_nested():
                self._dispatcher(session).fence_proven_unsent(
                    command_id=command.id, release_reservation=True
                )
                self._record_retirement(session, command, plan, action="retire_orphaned_unsent")
            session.commit()
        except Exception:
            session.rollback()
            logger.warning("demo_orphan_retire_refused command_id=%s", command.id, exc_info=True)
            return False
        return True

    def _retire_venue_absent(
        self,
        session: Session,
        command: ExecutionCommand,
        plan: PlanRevision,
        effect: VenueSubmitEffect,
    ) -> bool:
        """Retire an ambiguous send BloFin has no trace of (audit H-4).

        Only after plan expiry plus margin, and only when order detail, pending
        orders and the complete order history all show no order for the client id.
        Any unreadable read, found order or missing client keeps the command.
        """

        if effect.state is not VenueSubmitEffectState.SEND_AMBIGUOUS:
            return False
        if not self._past_send_window(plan, command=command, effect=effect):
            return False
        client = getattr(self._get_provider(), "_client", None)
        if client is None:
            return False
        checked_at = self._clock.now()
        client_order_id = effect.client_order_id
        try:
            session.rollback()  # no transaction open across the venue reads
            if venue_trigger(plan) is not None:
                # An algo order is invisible to the order reads: complete paged reads of
                # the algo orders and their history must show none (else it is adopted
                # by the next reconcile).
                status = self._get_provider().trigger_status(plan=plan)
                if status.state != "absent":
                    return False
            elif (
                venue_order_trace(
                    client,
                    inst_id=plan.execution_instrument,
                    client_order_id=client_order_id,
                )
                is not None
            ):
                return False
            with session.begin_nested():
                self._dispatcher(session).release_venue_absent_send(
                    command_id=command.id, venue_checked_at=checked_at
                )
                self._record_retirement(session, command, plan, action="release_venue_absent_send")
            session.commit()
        except Exception:
            session.rollback()
            logger.warning("demo_venue_absent_retire_kept command_id=%s", command.id, exc_info=True)
            return False
        return True

    def sweep_demo_equity(self, session: Session) -> None:
        """Read demo venue equity once and run the account equity stop on it.

        Each reconcile runs this, and the Watcher runs it again when 00:00 UTC
        passes inside a long cycle. It reads the venue and never places an order.
        """

        if not self._uses_demo_risk_v2() or demo_posture_refusal(self._settings) is not None:
            return
        try:
            equity = self._get_provider().read_demo_equity()
        except Exception as exc:
            diagnostic = failure_diagnostics(exc, stage="balance")
            # Fixed labels and numeric codes only (failure_diagnostics never copies messages),
            # so a venue outage can be told apart from a key or permission problem.
            logger.warning(
                "demo_equity_sweep_failed reason=%s stage=%s endpoint=%s http_status=%s "
                "venue_error_code=%s",
                diagnostic["reason_code"],
                diagnostic.get("stage"),
                diagnostic.get("endpoint_name"),
                diagnostic.get("http_status"),
                diagnostic.get("venue_error_code"),
            )
            self._report_demo_equity_unreadable(session, str(diagnostic["reason_code"]))
            return
        if not valid_demo_equity(equity):
            self._report_demo_equity_unreadable(session, "equity_unusable")
            return
        note_demo_equity_read_ok(
            session,
            account_id=UUID(self._settings.governed_blofin_demo_account_id),
            now=self._clock.now(),
        )
        self._check_demo_equity(
            session,
            UUID(self._settings.governed_blofin_demo_organization_id),
            UUID(self._settings.governed_blofin_demo_user_id),
            UUID(self._settings.governed_blofin_demo_account_id),
            equity,
        )

    def _report_demo_equity_unreadable(self, session: Session, reason: str) -> None:
        """Log, and page while today's baseline is overdue. Never arms; entries stay refused."""

        try:
            report_demo_equity_unreadable(
                session,
                self._settings,
                organization_id=UUID(self._settings.governed_blofin_demo_organization_id),
                account_id=UUID(self._settings.governed_blofin_demo_account_id),
                now=self._clock.now(),
                reason=reason,
            )
            session.commit()
        except Exception:
            session.rollback()
            logger.error("demo_equity_unreadable_report_failed", exc_info=True)

    def reconcile_pending(self, session: Session) -> tuple[str, ...]:
        from app.experiments.models import ExperimentSampleRow
        from app.experiments.native_producer import ORIGIN

        if demo_posture_refusal(self._settings) is not None:
            return ()
        ids = list(
            session.scalars(
                select(ExecutionCommand.id)
                .join(TradePlanRevision, TradePlanRevision.id == ExecutionCommand.revision_id)
                .outerjoin(
                    GovernedDemoLifecycleResolution,
                    GovernedDemoLifecycleResolution.command_id == ExecutionCommand.id,
                )
                .where(
                    ExecutionCommand.organization_id
                    == UUID(self._settings.governed_blofin_demo_organization_id),
                    ExecutionCommand.user_id == UUID(self._settings.governed_blofin_demo_user_id),
                    ExecutionCommand.account_id
                    == UUID(self._settings.governed_blofin_demo_account_id),
                    ExecutionCommand.outcome == ExecutionCommandOutcome.ALLOW,
                    TradePlanRevision.execution_venue == "BLOFIN_DEMO",
                    TradePlanRevision.execution_policy_version == DEMO_POLICY,
                    # Commands that provably opened no position are finished: never
                    # sent, rejected by BloFin, or cancelled with nothing filled. Left
                    # in, they filled this 20-slot window for good (audit C-1).
                    ~select(VenueSubmitEffect.id)
                    .where(
                        VenueSubmitEffect.command_id == ExecutionCommand.id,
                        (VenueSubmitEffect.state == VenueSubmitEffectState.PROVEN_UNSENT)
                        | (
                            VenueSubmitEffect.reconciliation_disposition
                            == VenueSendDisposition.REJECTED.value
                        ),
                    )
                    .exists(),
                    ~select(ExecutionProjection.id)
                    .join(ExecutionReceipt, ExecutionReceipt.id == ExecutionProjection.receipt_id)
                    .where(
                        ExecutionReceipt.command_id == ExecutionCommand.id,
                        ExecutionProjection.state == ExecutionReceiptState.CANCELLED,
                    )
                    .exists(),
                    (
                        GovernedDemoLifecycleResolution.id.is_(None)
                        | (
                            select(AuditLog.id)
                            .where(
                                AuditLog.organization_id == ExecutionCommand.organization_id,
                                AuditLog.user_id == ExecutionCommand.user_id,
                                AuditLog.resource_type == "experiment_execution",
                                AuditLog.resource_id == ExecutionCommand.revision_id.cast(String),
                                AuditLog.redacted_metadata["operation"].as_string() == ORIGIN,
                            )
                            .exists()
                            & ~select(ExperimentSampleRow.id)
                            .where(
                                ExperimentSampleRow.organization_id
                                == ExecutionCommand.organization_id,
                                ExperimentSampleRow.source == "blofin_demo",
                                ExperimentSampleRow.source_record_id
                                == ExecutionCommand.id.cast(String),
                            )
                            .exists()
                        )
                    ),
                )
                .order_by(
                    # Commands with fills or a sent order first; created, leased and
                    # ambiguous ones that may be dead go last (audit H-4).
                    _may_have_no_trade_expr(),
                    GovernedDemoLifecycleResolution.id.is_not(None),
                    ExecutionCommand.created_at,
                )
                .limit(RECONCILE_WINDOW)
            )
        )
        session.commit()
        if len(ids) >= RECONCILE_WINDOW:
            # Newer commands wait while the window is full; say so (audit C-1, H-4).
            logger.warning("governed_demo_reconcile_window_full window=%s", RECONCILE_WINDOW)
            _page_window_full(self._settings, session)
        self.sweep_demo_equity(session)
        governed = tuple(self._reconcile_isolated(session, identity) for identity in ids)
        try:
            governed += self.sweep_released_triggers(session)
        except Exception:
            session.rollback()
            logger.warning("demo_late_trigger_sweep_failed", exc_info=True)
        # Aged manual demo entries are outside governed lineage but still gate
        # every governed entry via has_demo_entry_history; resolve proven-closed ones.
        from app.services.stale_demo_entry_reconciliation import (
            reconcile_stale_manual_demo_entries,
        )

        try:
            stale = reconcile_stale_manual_demo_entries(
                session, self._settings, clock=self._clock.now, provider=self._get_provider()
            )
        except Exception:
            session.rollback()
            logger.warning("stale_manual_demo_entry_reconciliation_failed", exc_info=True)
            stale = ()
        return governed + stale


def _may_have_no_trade_expr() -> ColumnElement[bool]:
    """True for a command with no fill and no sent order: sorts after live trades."""

    return and_(
        ~select(ExecutionFillFact.id)
        .where(ExecutionFillFact.command_id == ExecutionCommand.id)
        .exists(),
        select(VenueSubmitEffect.id)
        .where(
            VenueSubmitEffect.command_id == ExecutionCommand.id,
            VenueSubmitEffect.state.in_(
                (
                    VenueSubmitEffectState.CREATED,
                    VenueSubmitEffectState.LEASED,
                    VenueSubmitEffectState.SEND_AMBIGUOUS,
                )
            ),
        )
        .exists(),
    )


def _page_window_full(settings: Settings, session: Session) -> None:
    """Telegram page: unresolved commands fill the window, so newer trades wait (audit H-4).

    Uses the safety alert path; its per-key cooldown limits it to one page an hour.
    Never changes the reconcile outcome.
    """

    try:
        from app.services.paper_exit_monitor import ExitMonitorAlert
        from app.services.safety_alerts import queue_safety_alert

        queue_safety_alert(
            session,
            settings,
            ExitMonitorAlert(
                code="demo_reconcile_window_full",
                severity="critical",
                message=(
                    "\u26a0\ufe0f Demo trades need a look: the bot is checking "
                    f"{RECONCILE_WINDOW} unresolved trade records every cycle and newer "
                    "trades may wait. Check open positions and stops on BloFin."
                ),
                fields={
                    "dedup_key": (
                        f"demo_reconcile_window_full:{settings.governed_blofin_demo_account_id}"
                    ),
                    "organization_id": settings.governed_blofin_demo_organization_id,
                },
                telegram_verbatim=True,
                background=True,
            ),
        )
    except Exception:
        logger.warning("demo_reconcile_window_page_failed", exc_info=True)


def _journal_trade(session: Session, command: ExecutionCommand) -> JournalTrade | None:
    with session.no_autoflush:
        return JournalTradeRepository(session).find_by_execution_lifecycle(
            organization_id=command.organization_id, execution_lifecycle_id=command.id
        )


def _open_page_not_due(session: Session, settings: Settings, command: ExecutionCommand) -> bool:
    """True unless the open page is on and this command has no journaled entry yet, or
    its entry was journaled with the page due and Telegram has not taken it yet.

    A trade journaled with no ``open_page_due`` record (pages off then, or before the
    record existed) is never paged late.
    """

    if not demo_trade_pages_enabled(settings, DEMO_TRADE_OPENED):
        return True
    try:
        trade = _journal_trade(session, command)
        if trade is None or trade.entry_price is None:
            return False
        steps = open_page_steps(session, command)
    except SQLAlchemyError:
        raise  # an aborted transaction must fail the reconcile, never commit as success
    except Exception:
        logger.warning("demo_trade_telegram_lookup_failed command_id=%s", command.id, exc_info=True)
        return True
    return OPEN_PAGE_DUE not in steps or OPEN_PAGE_SENT in steps


def _strategy_name(session: Session, plan: PlanRevision, organization_id: UUID) -> str:
    """Strategy family for the Telegram page (e.g. "Nested Continuation").

    The stored strategy name carries the symbol, a spec hash and a version; the
    page shows only the family.
    """
    from app.services.owner_instruction_plans import (
        OWNER_INSTRUCTION_LABEL,
        is_owner_instruction,
    )

    if is_owner_instruction(plan):
        return OWNER_INSTRUCTION_LABEL
    if plan.strategy_version_id is None:
        return ""
    setup_type = session.scalar(
        select(UserStrategy.setup_type)
        .join(UserStrategyVersion, UserStrategyVersion.strategy_id == UserStrategy.id)
        .where(
            UserStrategyVersion.id == plan.strategy_version_id,
            UserStrategy.organization_id == organization_id,
        )
    )
    return "" if setup_type is None else strategy_family_name(setup_type)


def _ladder_target_coins(
    plan: PlanRevision, entry_price: Decimal | None, contracts: Decimal | None = None
) -> list[Decimal | None] | None:
    """Coins each planned target closes in the bot's ladder (lot-rounded leg sizes).

    For the open page's dollar figures, so they equal the later "TP hit" figures.
    ``contracts`` is the position size the ladder is built on (the filled entry when
    known, else the planned quantity). None when the plan is not a ladder (the page then
    uses the planned fractions) or the sizes cannot be worked out: the page then shows
    the targets with their R only, it is never dropped for this. A target merged into
    another leg has no size of its own.
    """

    try:
        if entry_price is None:
            return None
        size = plan.quantity.value if contracts is None else contracts
        terms = demo_entry_terms(plan, (SimpleNamespace(quantity=size, price=entry_price),))
        if not isinstance(terms, PartialExitTerms):
            return None
        multiplier = plan.instrument_rules.contract_multiplier
        legs = [terms.ladder.leg(target.order) for target in plan.risk_and_exits.targets]
        return [None if leg is None else leg.quantity * multiplier for leg in legs]
    except SQLAlchemyError:
        raise
    except Exception:
        logger.warning("demo_trade_opened_target_sizes_unavailable")
        return None


def _filled_contracts(evidence: DemoOrderEvidence | None) -> Decimal | None:
    """Contracts the entry has filled so far, or None when that is not known."""

    try:
        filled = sum((fill.quantity for fill in evidence.fills), Decimal("0"))  # type: ignore[union-attr]
    except Exception:
        return None
    return filled if filled.is_finite() and filled > 0 else None


def _queue_trade_telegram(
    session: Session,
    settings: Settings,
    command: ExecutionCommand,
    plan: PlanRevision,
    *,
    opened: bool,
    filled_contracts: Decimal | None = None,
) -> None:
    """Queue the opt-in open or final-close page; it sends only after commit.

    ``filled_contracts``: the entry's filled size, when known. The open page then sizes
    the position and its target legs from it (as the later take-profit messages do);
    otherwise from the planned quantity.

    Fail-soft for page errors: a formatting or queue error is logged and never
    changes the reconcile outcome. A database error is re-raised: it has aborted
    the trading transaction, so swallowing it would let ``session.commit()``
    silently roll back the close while the reconcile reports success.
    """

    code = DEMO_TRADE_OPENED if opened else DEMO_TRADE_CLOSED
    if not demo_trade_pages_enabled(settings, code):
        return
    try:
        with session.no_autoflush:
            trade = _journal_trade(session, command)
            if trade is None:
                return
            strategy = _strategy_name(session, plan, command.organization_id)
            stop = plan.risk_and_exits.stop.value
            targets = canonical_planned_targets(plan)
            # Coins held: contracts times the contract size, from the immutable plan
            # (the open page: from the filled entry when that is known).
            contracts = plan.quantity.value
            if opened and filled_contracts is not None:
                contracts = filled_contracts
            quantity = contracts * plan.instrument_rules.contract_multiplier
            if opened:
                # Durable before the page is built: a send or format failure is retried
                # by the next reconcile instead of being lost.
                record_open_page_due(session, command)
                queue_demo_trade_opened_telegram(
                    session,
                    settings,
                    trade,
                    strategy=strategy,
                    stop_price=stop,
                    targets=targets,
                    quantity=quantity,
                    risk_percent=plan_family_risk_percent(plan),
                    target_quantities=_ladder_target_coins(plan, trade.entry_price, contracts),
                    on_delivered=open_page_sent_recorder(session, command),
                )
            else:
                queue_demo_trade_closed_telegram(
                    session,
                    settings,
                    trade,
                    strategy=strategy,
                    stop_price=stop,
                    targets=targets,
                    quantity=quantity,
                )
    except SQLAlchemyError:
        raise
    except Exception:
        logger.warning(
            "demo_trade_telegram_queue_failed command_id=%s code=%s",
            command.id,
            code,
            exc_info=True,
        )


def _plan_window(settings: Settings) -> timedelta:
    """Configurable submit window for a governed demo plan (>= 10s)."""

    seconds = int(getattr(settings, "governed_demo_plan_valid_seconds", 60))
    ceiling = int(getattr(settings, "governed_demo_plan_valid_max_seconds", 300))
    ceiling = min(max(10, ceiling), 3600)
    return timedelta(seconds=min(max(10, seconds), ceiling))


DEMO_LEVERAGE_HARD_CAP = Decimal("10")
STOP_LOSS_BAND_FLOOR_PERCENT = Decimal("1")
STOP_LOSS_BAND_CEILING_PERCENT = Decimal("5")


def demo_max_leverage(settings: Settings) -> Decimal:
    """Configured leverage ceiling for demo plans: hard cap 10x; config may only lower it."""

    raw = getattr(settings, "governed_demo_max_leverage", DEMO_LEVERAGE_HARD_CAP)
    try:
        value = Decimal(str(raw))
    except Exception:
        return Decimal("1")
    if not value.is_finite() or value < 1:
        return Decimal("1")
    return min(value, DEMO_LEVERAGE_HARD_CAP)


def stop_loss_band(settings: Settings, equity: Decimal) -> tuple[Decimal | None, Decimal | None]:
    """Money band for one trade's stop-distance loss, from configurable percents."""

    low = getattr(settings, "governed_demo_stop_loss_min_percent", Decimal("1"))
    high = getattr(settings, "governed_demo_stop_loss_max_percent", Decimal("5"))
    if (
        not isinstance(equity, Decimal)
        or not equity.is_finite()
        or equity <= 0
        or not low.is_finite()
        or not high.is_finite()
        or low < STOP_LOSS_BAND_FLOOR_PERCENT
        or high < low
        or high > STOP_LOSS_BAND_CEILING_PERCENT
    ):
        return None, None
    return equity * low / Decimal("100"), equity * high / Decimal("100")


# A venue position that differs from the record is normal for one cycle (a fill in
# flight, a BloFin stop that just fired); longer means the trade is stuck (audit H-6).
MISMATCH_ALERT_AFTER = timedelta(minutes=5)
_MISMATCH_SINCE: dict[UUID, datetime] = {}
# Fired-trigger entries whose attached stop was cancelled for the backup stop.
_TRIGGER_STOPS_RETIRED: set[str] = set()
# The late-trigger sweep (claims released as venue-absent) runs at most this often.
LATE_TRIGGER_SWEEP = timedelta(minutes=5)
_LATE_NAMESPACE = UUID("8d0c2f4e-6a1b-4c3d-9e5f-7a8b9c0d1e2f")
_LATE_SWEEP_AT: list[datetime] = []


def _tell_owner_late_trigger(
    settings: Settings,
    session: Session,
    command: ExecutionCommand,
    plan: PlanRevision,
    words: str,
) -> None:
    """One Telegram page about a Telegram level order BloFin had not confirmed."""

    try:
        from app.services.demo_trade_telegram import _coin
        from app.services.paper_exit_monitor import ExitMonitorAlert
        from app.services.safety_alerts import queue_safety_alert

        side = "long" if plan.side is EntrySide.BUY else "short"
        trigger = venue_trigger(plan)
        level = "" if trigger is None else f" at {format(trigger.price.normalize(), ',f')}"
        queue_safety_alert(
            session,
            settings,
            ExitMonitorAlert(
                code="demo_late_trigger",
                severity="warning",
                message=(
                    f"\u26a0\ufe0f Telegram level order {_coin(plan.execution_instrument)} "
                    f"{side}{level}: BloFin had not confirmed it in time. {words}."
                ),
                fields={
                    "dedup_key": f"demo_late_trigger:{command.id}",
                    "organization_id": str(command.organization_id),
                },
                telegram_verbatim=True,
                background=True,
            ),
        )
    except Exception:
        logger.warning("demo_late_trigger_alert_failed command_id=%s", command.id, exc_info=True)


# An owner close that cannot be sent (position mismatch, a target that will not cancel)
# for this long is refused, so the request does not stay open (normal management runs).
# The start is a stored audit event (demo_close_requests), not process memory.
OWNER_CLOSE_STUCK_AFTER = timedelta(minutes=5)
# Stuck spells one request may start; the next one refuses it (a flapping position).
MAX_OWNER_CLOSE_STUCK_SPELLS = 3

_LADDER_PROBLEMS = {
    "position_mismatch": (
        "BloFin's position has not matched the bot's record for 5 minutes, for example a "
        "stop BloFin closed that the bot could not confirm; the coin stays blocked"
    ),
    "backup_stop_failed": "the backup stop on BloFin could not be placed or moved",
    "close_place_failed": "BloFin refused a closing order (a target or the stop)",
    "resting_target_place_failed": (
        "a take-profit order could not be rested on BloFin; that target is checked each "
        "cycle instead and can miss a short wick"
    ),
    "resting_cancel_failed": "a resting take-profit order on BloFin could not be cancelled",
    "backup_stop_cancel_failed": (
        "the backup stop on BloFin could not be cancelled after the owner's close emptied "
        "the position; the journal stays open until it is gone (cancel it on BloFin)"
    ),
    "owner_close_refused": (
        "your Close now request was refused (an operator hold, a position BloFin shows "
        "differently, or BloFin refusing the close); the bot keeps managing the stop and "
        "targets. Fix the cause, then request the close again"
    ),
    "step_failed": "the bot could not run its exit check (stop and targets) this cycle",
}

# Audit H-3: problems that stop the bot's own stop and target steps for a trade.
_LADDER_STOPPED = {
    "position_lineage": (
        "BloFin's position differs from the bot's own fills, so the bot stopped its stop "
        "and target steps for this trade and armed the kill switch"
    ),
    "entry_unreadable": (
        "the bot cannot read this trade's entry order on BloFin, so it stopped its stop "
        "and target steps for this trade"
    ),
}
_STOPPED_PAGED: set[tuple[UUID, str]] = set()


def _page_ladder_stopped(
    settings: Settings,
    session: Session,
    command: ExecutionCommand,
    plan: PlanRevision,
    problem: str,
) -> None:
    """One page per trade and problem, not one per cycle, while the steps stay stopped."""

    if (command.id, problem) in _STOPPED_PAGED:
        return
    _STOPPED_PAGED.add((command.id, problem))
    _alert_ladder_problem(settings, session, command, plan, problem)


class _AddedRecorder:
    """Wraps the exit store and remembers what THIS step's ``save`` newly added.

    "New" for the take-profit / stop message must mean "this step inserted it", not
    "it was missing from a snapshot read before the step". The step does venue I/O
    between that early read and its save; a second worker that records the same fill
    meanwhile would otherwise make this one announce it again (two identical "TP2
    hit" messages in the same minute). Each ``save`` first re-reads the record (the
    same view the repository's idempotent append uses), so a fill another worker
    already recorded is not added here.
    """

    def __init__(self, inner: DemoExitStore) -> None:
        self._inner = inner
        self.fill_ids: set[str] = set()
        self.move_keys: set[str] = set()

    def load(self, command_id: UUID) -> DemoExitRecord:
        return self._inner.load(command_id)

    def save(self, command_id: UUID, record: DemoExitRecord) -> None:
        current = self._inner.load(command_id)
        known_fills = {fill.fill_id for fill in current.fills}
        known_moves = {move.key for move in current.stop_moves}
        self.fill_ids |= {f.fill_id for f in record.fills if f.fill_id not in known_fills}
        self.move_keys |= {m.key for m in record.stop_moves if m.key not in known_moves}
        self._inner.save(command_id, record)


def _clear_ladder_stopped(command_id: UUID) -> None:
    for problem in _LADDER_STOPPED:
        _STOPPED_PAGED.discard((command_id, problem))


def _recorded_entry(
    session: Session, command: ExecutionCommand, plan: PlanRevision, effect: VenueSubmitEffect
) -> tuple[tuple[DemoFill, ...], str | None]:
    """Entry fills already recorded for this command, and the entry's final status.

    The status is None unless the record proves the entry finished: filled to
    the plan quantity, or cancelled after a partial fill. Exit sizing uses only
    quantity and price; reported fees are not needed and are not invented.
    """

    facts = session.scalars(
        select(ExecutionFillFact).where(
            ExecutionFillFact.command_id == command.id,
            ExecutionFillFact.venue_source == "blofin_demo",
        )
    ).all()
    fills = tuple(
        sorted(
            (
                DemoFill(
                    fact.source_fill_identity,
                    fact.quantity,
                    fact.price,
                    fact.occurred_at,
                    Decimal("0"),
                )
                for fact in facts
            ),
            key=lambda fill: (fill.occurred_at, fill.identity),
        )
    )
    projection = session.scalar(
        select(ExecutionProjection).where(ExecutionProjection.receipt_id == effect.receipt_id)
    )
    filled = sum((fill.quantity for fill in fills), Decimal("0"))
    if not fills or projection is None or projection.filled_quantity != filled:
        return fills, None
    if filled == plan.quantity.value:
        return fills, "filled"
    if projection.state is ExecutionReceiptState.PARTIALLY_FILLED_CANCELLED:
        return fills, "canceled"
    return fills, None


def _alert_ladder_problem(
    settings: Settings,
    session: Session,
    command: ExecutionCommand,
    plan: PlanRevision,
    problem: str,
) -> None:
    """Telegram page for a stepped-exit trade whose protection failed (audit H-2).

    Sent after commit; repeated every 15 minutes while the same problem continues.
    A problem that stops the steps (audit H-3) is sent once, by ``_page_ladder_stopped``.
    Never changes the reconcile outcome.
    """

    detail = _LADDER_PROBLEMS.get(problem) or _LADDER_STOPPED.get(problem)
    if detail is None:
        return
    if problem in _LADDER_STOPPED:
        footer = (
            "Any BloFin backup stop is left in place. Check the position on BloFin."
            if getattr(settings, "governed_demo_ladder_backup_stop", False)
            else "There is no BloFin backup stop for this trade. Check the position on BloFin."
        )
    else:
        footer = "The bot keeps managing the trade. If this repeats, check the position on BloFin."
    try:
        from app.services.demo_trade_telegram import _coin
        from app.services.paper_exit_monitor import ExitMonitorAlert
        from app.services.safety_alerts import queue_safety_alert

        side = "long" if plan.side is EntrySide.BUY else "short"
        trade = f"{_coin(plan.execution_instrument)} {side}"
        message = "\n".join(
            [
                f"\u26a0\ufe0f Demo trade needs a look: {trade}",
                f"Problem: {detail}.",
                footer,
            ]
        )
        queue_safety_alert(
            session,
            settings,
            ExitMonitorAlert(
                code="demo_trade_protection_failed",
                severity="critical",
                message=message,
                fields={
                    "dedup_key": f"demo_trade_protection_failed:{command.id}:{problem}",
                    "organization_id": str(command.organization_id),
                },
                telegram_verbatim=True,
                background=True,
            ),
        )
    except Exception:
        logger.warning("demo_ladder_alert_failed command_id=%s", command.id, exc_info=True)

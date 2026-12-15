"""Paper-only continuation after a Watcher CONFIRMED_SETUP Candidate.

The Watcher remains the setup authority. This module does not detect setups,
does not mint Candidates, and does not override risk. It sequences the existing
ActionEligibility, CanonicalTradePlanService, and internal paper fill services.

Paper internal only. Real trading, BloFin, exchange mutation, and Telegram are
outside this path. Duplicate calls converge on the same plan, fill, and journal.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import TYPE_CHECKING, cast
from uuid import UUID, uuid5

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import ExchangeMode, ExecutionMode, Settings
from app.db.models import AccountSafetyEpoch, ExecutionAccount, ExecutionFillFact, JournalTrade
from app.evidence_pipeline.types import AssembledCanonicalEvidence
from app.runtime.canonical import ProductionCanonicalRuntime
from app.schemas.approval import ApprovalDecisionRequest
from app.schemas.audit import AuditRecordCreate
from app.schemas.canonical_trade_plan import CanonicalTradePlanCommand
from app.schemas.common import (
    ActorType,
    ApprovalAction,
    AuditEventType,
    AuditResult,
    AuditSeverity,
    JournalTradeSource,
    JournalTradeStatus,
    TradeDirection,
)
from app.schemas.execution_protocol import ExecutePaperPlanRequest, ExecutionCommandOutcome
from app.schemas.trade_plan import (
    AuthorizationChannel,
    AuthorizationState,
    MarginMode,
    TradePlanRevisionCreate,
)
from app.services.approval_service import (
    CHANNEL_MISMATCH_REASON,
    ApprovalService,
    revoke_leftover_autonomous_authorizations,
    stored_issuance_matches,
)
from app.services.audit_service import AuditService
from app.services.canonical_trade_plan import CanonicalTradePlanService
from app.services.execution_service import ExecutionService
from app.services.internal_paper_plan_terms import (
    INTERNAL_PAPER_LOT_SIZE,
    INTERNAL_PAPER_MIN_NOTIONAL,
    INTERNAL_PAPER_TICK_SIZE,
    build_internal_paper_terms,
)
from app.services.risk.daily_risk_accounting import DailyRiskAccounting
from app.services.risk.engine import RiskEngine
from app.services.risk.settings_service import RiskSettingsService
from app.signal_fusion.action_eligibility import (
    AccountIdentity,
    ActionEligibilityCommand,
    ActionEligibilityService,
    MarketActionEvidence,
    PaperExecutionConfiguration,
    PortfolioState,
    RiskStateSnapshot,
    SafetyStateSnapshot,
)
from app.signal_fusion.assessment import SetupAssessment
from app.signal_fusion.candidate import Candidate
from app.signal_fusion.enums import (
    ActionEligibilityState,
    EligibilityReasonCode,
    SetupAssessmentState,
)
from app.signal_fusion.evaluator import first_slice_short_invalidation_price
from app.signal_fusion.evidence_window import CanonicalEvidenceWindowV1
from app.signal_fusion.ports import Clock
from app.signal_fusion.strategy_evaluation_policy import ExecutableStrategyPolicy
from app.workers.watcher_paper_targets import PaperScanTarget

if TYPE_CHECKING:
    from app.market_contracts.ohlcv import OhlcvBar
    from app.services.risk_policy.grader import GradeDecision
    from app.services.risk_policy.plan_sizing import ActiveProfile, ProfileOpenBook

_NAMESPACE = UUID("c44ea7de-0008-4000-8000-a070e1100001")
_POLICY_VERSION = "paper-internal-entry/v1"
_QUOTE_FRESH_SECONDS = 10
_LOT = INTERNAL_PAPER_LOT_SIZE
_TICK = INTERNAL_PAPER_TICK_SIZE
_MIN_NOTIONAL = INTERNAL_PAPER_MIN_NOTIONAL


@dataclass(frozen=True, slots=True)
class AutomatedPaperLoopProof:
    """Runtime proof of how far the paper continuation went. Empty ids mean no write."""

    stage: str
    reason_code: str
    replayed: bool = False
    candidate_id: UUID | None = None
    eligibility_id: UUID | None = None
    eligibility_state: str | None = None
    trade_plan_revision_id: UUID | None = None
    execution_command_id: UUID | None = None
    paper_fill_id: UUID | None = None
    journal_trade_id: UUID | None = None
    journal_status: str | None = None


def _global_kill_switch_active(settings: object) -> bool:
    """True only for an explicit boolean global kill switch."""

    return getattr(settings, "global_kill_switch_active", None) is True


def paper_loop_posture_refusal(settings: Settings) -> str | None:
    """Return a refusal code when this process may not place an internal paper fill."""

    if settings.execution_mode is not ExecutionMode.PAPER:
        return "execution_mode_refused"
    if settings.enable_real_trading or settings.real_trading_enabled:
        return "real_trading_refused"
    if settings.exchange_mode is not ExchangeMode.PAPER_INTERNAL:
        return "exchange_mode_refused"
    return None


class AutomatedPaperLoop:
    """Sequence existing paper authorities after one confirmed Candidate."""

    def __init__(
        self,
        runtime: ProductionCanonicalRuntime,
        settings: Settings,
        clock: Clock,
        *,
        internal_paper_db_enabled: bool | None = None,
        market_source: object | None = None,
    ) -> None:
        self._runtime = runtime
        self._settings = settings
        self._clock = clock
        # None keeps env-only checks for direct callers. The worker passes a
        # bool so approval re-reads the owner switch.
        self._paper_switch_enforced = internal_paper_db_enabled is not None
        # When set, an SFP, Nested or D-line fill replaces the scan quote with a
        # fresh aggTrades read. Tests that supply a fixture quote leave this empty.
        self._market_source = market_source

    def continue_confirmed_setup(
        self,
        session: Session,
        *,
        target: PaperScanTarget,
        candidate: Candidate,
        assessment: SetupAssessment,
        window: CanonicalEvidenceWindowV1,
        assembled: AssembledCanonicalEvidence,
        policy: ExecutableStrategyPolicy,
        kill_switch_active: bool,
    ) -> AutomatedPaperLoopProof:
        """Open one internal paper journal trade, or write nothing when a gate fails."""

        self._observed_kill_switch = kill_switch_active
        self._autonomous_settings = None
        # A killed loop must not spend a fresh aggTrades read.
        killed = self._kill_switch_refusal(candidate, kill_switch_active=kill_switch_active)
        if killed is not None:
            return killed
        assembled, fresh_failed = self._fresh_fill_evidence(assembled, policy)
        if fresh_failed:
            return _proof(candidate, "skipped", "stale_evidence")
        stopped = self._preface(
            target=target,
            candidate=candidate,
            assessment=assessment,
            window=window,
            assembled=assembled,
            policy=policy,
            kill_switch_active=kill_switch_active,
        )
        if stopped is not None:
            return stopped
        account = self._account(session, target)
        if account is None:
            return _proof(candidate, "skipped", "execution_account_missing")
        from app.services.autonomous_trading_guard import (
            autonomous_precheck_refusal,
            load_autonomous_strategy_status,
        )
        from app.services.autonomous_trading_settings_service import (
            AutonomousTradingSettingsService,
        )
        from app.services.demo_data_mode import demo_data_mode_enabled
        from app.services.risk.daily_risk_accounting import DailyRiskAccounting

        autonomous_settings = AutonomousTradingSettingsService(
            session, AuditService(session)
        ).resolve(organization_id=target.organization_id, user_id=target.user_id)
        snapshot = DailyRiskAccounting(
            session, _risk_settings(session), clock=lambda: self._clock.now()
        ).sync_from_portfolio(
            organization_id=target.organization_id,
            user_id=target.user_id,
        )
        autonomous_block = autonomous_precheck_refusal(
            autonomous_settings,
            target,
            snapshot,
            strategy_status=(
                None
                if autonomous_settings.using_defaults
                else load_autonomous_strategy_status(session, target)
            ),
            # Only the governed BloFin demo loop skips the paper-eligibility gate.
            require_paper_eligible=self._risk_policy_kind() != "demo",
            any_symbol=self._risk_policy_kind() == "demo"
            and demo_data_mode_enabled(getattr(self, "_settings", None)),
        )
        if autonomous_block is not None:
            return _proof(candidate, "blocked", autonomous_block)
        self._autonomous_settings = autonomous_settings
        with self._runtime.bind_session(session):
            return self._bound(
                session,
                target=target,
                candidate=candidate,
                assessment=assessment,
                window=window,
                assembled=assembled,
                policy=policy,
                account=account,
            )

    def _preface(
        self,
        *,
        target: PaperScanTarget,
        candidate: Candidate,
        assessment: SetupAssessment,
        window: CanonicalEvidenceWindowV1,
        assembled: AssembledCanonicalEvidence,
        policy: ExecutableStrategyPolicy,
        kill_switch_active: bool,
    ) -> AutomatedPaperLoopProof | None:
        killed = self._kill_switch_refusal(candidate, kill_switch_active=kill_switch_active)
        if killed is not None:
            return killed
        refusal = self._posture_refusal()
        if refusal is not None:
            return _proof(candidate, "blocked", refusal)
        if assessment.state is not SetupAssessmentState.CONFIRMED_SETUP:
            return _proof(candidate, "skipped", "setup_not_confirmed")
        lineage = _lineage_refusal(
            target=target,
            candidate=candidate,
            assessment=assessment,
            window=window,
            assembled=assembled,
            policy=policy,
        )
        if lineage is not None:
            return _proof(candidate, "blocked", lineage)
        evidence = _evidence_refusal(assembled, now=self._clock.now())
        if evidence is not None:
            return _proof(candidate, "skipped", evidence)
        refusal = paper_spec_refusal(
            policy.authored_spec, policy.evaluation_params, candidate.direction
        )
        if refusal is not None:
            return _proof(candidate, "skipped", refusal)
        return None

    def _fresh_fill_evidence(
        self,
        assembled: AssembledCanonicalEvidence,
        policy: ExecutableStrategyPolicy,
    ) -> tuple[AssembledCanonicalEvidence, bool]:
        """SFP, Nested and D-line fills and their action receipts skip the 10s quote cache.

        The scan quote is read once per assembly, possibly from the 10s public
        quote cache, so a later scope of the same symbol can carry a quote that
        is already older than ``_QUOTE_FRESH_SECONDS`` when the evidence gate
        runs. One fresh aggTrades read here replaces it.

        Returns the original assembly when the family is not SFP, Nested or
        D-line, no market source was supplied, or the caller has not built a
        policy yet. The second value is True only when the fresh aggTrades read
        fails closed. A missing policy must not look like that failure. The
        caller runs this only after the kill switch has already refused.
        """

        from app.market_contracts.errors import MarketContractError
        from app.schemas.nested_continuation import NestedContinuationSpec
        from app.strategy_brain.dline.live import DlineLiveSpec
        from app.strategy_brain.sfp.contracts import SfpSpec

        authored = getattr(policy, "authored_spec", None)
        if self._market_source is None or not isinstance(
            authored, (SfpSpec, NestedContinuationSpec, DlineLiveSpec)
        ):
            return assembled, False
        try:
            from app.evidence_pipeline.current_price import bind_paper_fill_quote

            return (
                bind_paper_fill_quote(
                    assembled,
                    self._market_source,  # type: ignore[arg-type]
                    evaluated_at=self._clock.now(),
                ),
                False,
            )
        except MarketContractError:
            return assembled, True

    def _kill_switch_refusal(
        self,
        candidate: Candidate,
        *,
        kill_switch_active: bool,
    ) -> AutomatedPaperLoopProof | None:
        """Refuse before any fill read when the switch is on or unreadable."""

        if kill_switch_active or _global_kill_switch_active(self._settings):
            return _proof(candidate, "blocked", "kill_switch_active")
        if not isinstance(getattr(self._settings, "global_kill_switch_active", None), bool):
            return _proof(candidate, "blocked", "kill_switch_unverified")
        return None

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
        existing = self._runtime.plan_store.get_by_candidate_scope(
            organization_id=target.organization_id,
            user_id=target.user_id,
            account_id=account.id,
            candidate_id=candidate.candidate_id,
        )
        if existing is not None:
            if existing.plan.execution_policy_version != self._policy_version():
                return _proof(candidate, "blocked", "existing_plan_not_paper_loop")
            return self._execute_existing(
                session,
                target=target,
                candidate=candidate,
                revision_id=existing.plan.revision_id,
                account_id=account.id,
                entry_occurred_at=assembled.trigger_bar.interval_end,
            )
        # A new intent: one open position per coin across every strategy.
        from app.services.autonomous_trading_guard import open_symbol_position_refusal

        occupied = open_symbol_position_refusal(
            session, target, candidate_id=candidate.candidate_id
        )
        if occupied is not None:
            return _proof(candidate, "blocked", occupied)
        eligibility = self._eligibility_service().evaluate(
            self._eligibility_command(
                session,
                settings=self._settings,
                target=target,
                candidate=candidate,
                assessment=assessment,
                window=window,
                assembled=assembled,
                account=account,
                now=self._clock.now(),
            )
        )
        state = eligibility.eligibility.state
        if state is not ActionEligibilityState.ELIGIBLE or not eligibility.paper_actionable:
            eligibility_reason = _eligibility_reason(eligibility.eligibility.reason_codes, state)
            self._audit(
                session,
                target=target,
                candidate=candidate,
                event_type=AuditEventType.RISK_BLOCK,
                result=AuditResult.BLOCKED,
                metadata={
                    "candidate_id": str(candidate.candidate_id),
                    "eligibility_id": str(eligibility.eligibility.eligibility_id),
                    "eligibility_state": state.value,
                    "eligibility_reason": eligibility_reason,
                    "trade_plan_revision_id": None,
                    "paper_fill_id": None,
                    "journal_trade_id": None,
                },
            )
            return AutomatedPaperLoopProof(
                stage="blocked",
                reason_code="risk_block"
                if _is_risk_block(eligibility_reason)
                else eligibility_reason,
                candidate_id=candidate.candidate_id,
                eligibility_id=eligibility.eligibility.eligibility_id,
                eligibility_state=state.value,
            )
        now = self._clock.now()
        demo_v2 = self._uses_demo_risk_v2()
        active = (
            None
            if demo_v2
            else _load_active_profile(
                session, target.organization_id, self._risk_policy_kind(), now
            )
        )
        records: list[object] = []
        open_exposure = Decimal("0")
        open_risk_percent = Decimal("0")
        open_positions: int | None = None
        remaining_daily: Decimal | None = None
        if demo_v2:
            pass  # The claim evaluates the demo ledger under lock.
        elif active is None:
            open_exposure = _open_exposure(session, target, now=now)
        else:
            funding_rate = self._verified_funding_rate()
            # The autonomous daily loss percent no longer shrinks the daily
            # cap (AT-ADR-152); only the profile limit bounds open risk.
            book = _profile_open_book(
                session,
                target,
                now=now,
                daily_loss_limit_percent=active.profile.daily_loss_limit_percent,
                include_book_buffer=self._risk_policy_kind() == "demo",
                funding_rate=funding_rate,
                live_verified=funding_rate is not None,
            )
            if isinstance(book, str):
                return AutomatedPaperLoopProof(
                    stage="skipped",
                    reason_code=book,
                    candidate_id=candidate.candidate_id,
                    eligibility_id=eligibility.eligibility.eligibility_id,
                    eligibility_state=state.value,
                )
            open_exposure = book.open_notional
            open_risk_percent = book.open_risk_percent
            open_positions = book.open_positions
            remaining_daily = book.remaining_daily_budget_percent
            from app.services.risk_policy.breaker_trip import persist_profile_breakers

            if persist_profile_breakers(
                session,
                organization_id=target.organization_id,
                user_id=target.user_id,
                account_id=account.id,
                profile=active.profile,
                now=now,
            ):
                return AutomatedPaperLoopProof(
                    stage="skipped",
                    reason_code="breaker_active",
                    candidate_id=candidate.candidate_id,
                    eligibility_id=eligibility.eligibility.eligibility_id,
                    eligibility_state=state.value,
                )
        autonomous = getattr(self, "_autonomous_settings", None)
        terms = self._plan_terms(
            candidate=candidate,
            assembled=assembled,
            policy=policy,
            account_id=account.id,
            equity=Decimal("0") if demo_v2 else _equity(session, target, now=now),
            now=now,
            eligibility_valid_until=eligibility.eligibility.valid_until,
            eligibility_id=eligibility.eligibility.eligibility_id,
            active_profile=active,
            open_exposure=open_exposure,
            open_risk_percent=open_risk_percent,
            open_positions=open_positions,
            remaining_daily_budget_percent=remaining_daily,
            breaker_refusing=_breaker_refusing(session, target.organization_id, now),
            risk_records=records,
            fixed_risk_percent=(
                autonomous.risk_per_trade_percent
                if autonomous is not None and not autonomous.using_defaults
                else None
            ),
        )
        if isinstance(terms, str):
            return AutomatedPaperLoopProof(
                stage="skipped",
                reason_code=terms,
                candidate_id=candidate.candidate_id,
                eligibility_id=eligibility.eligibility.eligibility_id,
                eligibility_state=state.value,
            )
        from app.strategy_brain.sfp.contracts import SfpSpec

        if isinstance(policy.authored_spec, SfpSpec):
            # Nearest structure can sit inside 1R. The existing gross floor still
            # refuses that entry; record the skip instead of rolling the candidate back.
            from app.services.planned_reward_risk import PlannedRewardRiskError, planned_reward_risk

            try:
                planned_reward_risk(terms)
            except PlannedRewardRiskError as exc:
                return AutomatedPaperLoopProof(
                    stage="skipped",
                    reason_code=exc.reason,
                    candidate_id=candidate.candidate_id,
                    eligibility_id=eligibility.eligibility.eligibility_id,
                    eligibility_state=state.value,
                )
        # The open row is written only after the claim accepts. A refused claim
        # must not leave an outcome of open.
        self._pending_risk_records = records
        envelope = self._plan_service().create(
            _plan_command(
                target=target,
                candidate=candidate,
                account_id=account.id,
                eligibility_id=eligibility.eligibility.eligibility_id,
                terms=terms,
            )
        )
        return self._execute_existing(
            session,
            target=target,
            candidate=candidate,
            revision_id=envelope.plan.revision_id,
            account_id=account.id,
            eligibility_id=eligibility.eligibility.eligibility_id,
            eligibility_state=state.value,
            entry_occurred_at=assembled.trigger_bar.interval_end,
        )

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
        plans = self._plan_service()
        envelope = plans.get_scoped(
            revision_id,
            organization_id=target.organization_id,
            user_id=target.user_id,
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
        if eligibility_id is None:
            eligibility_id = envelope.lineage.eligibility_id
        if eligibility_state is None:
            eligibility_state = envelope.lineage.eligibility_state.value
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
        blocked = self._autonomous_approval_refusal(session, target.organization_id)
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
        from app.services.autonomous_trading import (
            AUTONOMOUS_ACTOR_TYPE,
            AutonomousMode,
            autonomous_decision_metadata,
        )

        approval = ApprovalService(
            session,
            AuditService(session),
            clock=self._clock.now,
            plans=plans,
        )
        pending = approval.create_for_plan_revision(
            revision_id=revision_id,
            organization_id=target.organization_id,
            user_id=target.user_id,
            approval_reason="paper-internal hash binding; no semantic change",
        )
        decided = approval.decide(
            pending.id,
            ApprovalDecisionRequest(action=_approve_action(), modified_fields=None),
            principal_organization_id=target.organization_id,
            principal_user_id=target.user_id,
            channel=AuthorizationChannel.AUTONOMOUS,
            actor_type=AUTONOMOUS_ACTOR_TYPE,
            audit_metadata=autonomous_decision_metadata(
                mode=AutonomousMode.INTERNAL_PAPER,
                settings=self._settings,
                limits=None,
                limits_note=("account ledger limits are enforced at claim, not at this approval"),
            ),
        )
        if decided.authorization is None:
            return _proof(candidate, "blocked", "authorization_missing", revision_id=revision_id)
        blocked = self._autonomous_approval_refusal(session, target.organization_id)
        if blocked is not None:
            approval.revoke_authorization(
                decided.authorization.authorization_id,
                organization_id=target.organization_id,
                user_id=target.user_id,
                reason="post_approval_recheck",
            )
            return _proof(candidate, "blocked", blocked, revision_id=revision_id)
        if not stored_issuance_matches(
            decided.authorization,
            channel=AuthorizationChannel.AUTONOMOUS,
            actor_type=AUTONOMOUS_ACTOR_TYPE,
        ):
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
        execution = ExecutionService(
            session,
            self._settings,
            AuditService(session),
            canonical_runtime=self._runtime,
        )
        result = execution.execute_paper_plan(
            _execute_request(
                target=target,
                account_id=account_id,
                revision_id=revision_id,
                authorization_id=decided.authorization.authorization_id,
                candidate_id=candidate.candidate_id,
                autonomous=True,
            ),
            clock=self._clock.now,
        )
        if result.outcome is ExecutionCommandOutcome.ALLOW and result.command_id is not None:
            _commit_risk_record(
                self,
                session,
                organization_id=target.organization_id,
                trade_id=str(candidate.candidate_id),
                now=self._clock.now(),
            )
            already_open = _find_open_journal(
                session,
                organization_id=target.organization_id,
                command_id=result.command_id,
                candidate_id=candidate.candidate_id,
            )
            if already_open is not None:
                return AutomatedPaperLoopProof(
                    stage="filled",
                    reason_code="open_journal",
                    replayed=True,
                    candidate_id=candidate.candidate_id,
                    eligibility_id=eligibility_id,
                    eligibility_state=eligibility_state,
                    trade_plan_revision_id=revision_id,
                    execution_command_id=result.command_id,
                    paper_fill_id=_fill_id(session, result.command_id),
                    journal_trade_id=already_open.id,
                    journal_status=_journal_status_value(already_open),
                )
        if result.outcome is not ExecutionCommandOutcome.ALLOW or result.command_id is None:
            approval.revoke_authorization(
                decided.authorization.authorization_id,
                organization_id=target.organization_id,
                user_id=target.user_id,
                reason="claim_blocked",
            )
            self._audit(
                session,
                target=target,
                candidate=candidate,
                event_type=AuditEventType.PAPER_ORDER_REJECTED,
                result=AuditResult.BLOCKED,
                metadata=_audit_ids(
                    candidate=candidate,
                    eligibility_id=eligibility_id,
                    revision_id=revision_id,
                    command_id=result.command_id,
                    fill_id=None,
                    journal_id=None,
                    extra={"blocked_reason_code": result.blocked_reason_code},
                ),
            )
            return AutomatedPaperLoopProof(
                stage="blocked",
                reason_code=result.blocked_reason_code or "execution_blocked",
                replayed=result.replayed,
                candidate_id=candidate.candidate_id,
                eligibility_id=eligibility_id,
                eligibility_state=eligibility_state,
                trade_plan_revision_id=revision_id,
                execution_command_id=result.command_id,
            )
        from app.services.paper_exit_monitor import fill_entry_time

        trigger_end = self._clock.now() if entry_occurred_at is None else entry_occurred_at
        filled = execution.apply_paper_plan_fill(
            command_id=result.command_id,
            fill_quantity=envelope.plan.quantity.value,
            fill_price=envelope.plan.basis_policy.execution_price.value,
            source_identity=f"paper-internal:{candidate.candidate_id}",
            occurred_at=fill_entry_time(trigger_end=trigger_end, clock=self._clock.now()),
            venue_source="paper_internal",
        )
        trade = _open_journal(
            session,
            organization_id=target.organization_id,
            command_id=result.command_id,
            candidate_id=candidate.candidate_id,
        )
        self._audit(
            session,
            target=target,
            candidate=candidate,
            event_type=AuditEventType.JOURNAL_TRADE_CREATED,
            result=AuditResult.SUCCESS,
            metadata=_audit_ids(
                candidate=candidate,
                eligibility_id=eligibility_id,
                revision_id=revision_id,
                command_id=result.command_id,
                fill_id=filled.fill_id,
                journal_id=trade.id,
            ),
        )
        return AutomatedPaperLoopProof(
            stage="filled",
            reason_code="open_journal",
            replayed=result.replayed or filled.replayed,
            candidate_id=candidate.candidate_id,
            eligibility_id=eligibility_id,
            eligibility_state=eligibility_state,
            trade_plan_revision_id=revision_id,
            execution_command_id=result.command_id,
            paper_fill_id=filled.fill_id,
            journal_trade_id=trade.id,
            journal_status=trade.status.value
            if isinstance(trade.status, JournalTradeStatus)
            else str(trade.status),
        )

    def _autonomous_approval_refusal(self, session: Session, organization_id: UUID) -> str | None:
        """Re-check mode and kill switch immediately before auto-approval."""

        from app.services.autonomous_trading import (
            AutonomousMode,
            continuation_refusal,
            kill_switch_refusal,
        )

        refusal = continuation_refusal(self._settings, expected=AutonomousMode.INTERNAL_PAPER)
        if refusal is not None:
            return refusal
        if self._paper_switch_enforced:
            from app.services.autonomous_paper_switch import read_internal_paper_switch

            enabled = read_internal_paper_switch(session, organization_id)
            if enabled is None:
                return "autonomous_paper_toggle_unverified"
            if not enabled:
                return "autonomous_paper_disarmed"
        observed = getattr(self, "_observed_kill_switch", None)
        if observed is not None and not isinstance(observed, bool):
            return "kill_switch_unverified"
        return kill_switch_refusal(
            self._settings,
            session,
            organization_id,
            observed=observed if isinstance(observed, bool) else None,
        )

    def _posture_refusal(self) -> str | None:
        refusal = paper_loop_posture_refusal(self._settings)
        if refusal is not None:
            return refusal
        from app.services.autonomous_trading import AutonomousMode, continuation_refusal

        return continuation_refusal(self._settings, expected=AutonomousMode.INTERNAL_PAPER)

    def _policy_version(self) -> str:
        return _POLICY_VERSION

    def _uses_demo_risk_v2(self) -> bool:
        return False

    def _risk_policy_kind(self) -> str:
        return "internal_paper"

    def _verified_funding_rate(self) -> Decimal | None:
        """Paper has no venue funding read. Demo overrides this with a live GET."""

        return None

    def _account(self, session: Session, target: PaperScanTarget) -> ExecutionAccount | None:
        return _paper_account(session, target)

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
        return _eligibility_command(
            session,
            settings=settings,
            target=target,
            candidate=candidate,
            assessment=assessment,
            window=window,
            assembled=assembled,
            account=account,
            now=now,
        )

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
        return _plan_terms(
            candidate=candidate,
            assembled=assembled,
            policy=policy,
            account_id=account_id,
            equity=equity,
            now=now,
            eligibility_valid_until=eligibility_valid_until,
            eligibility_id=eligibility_id,
            active_profile=active_profile,
            open_exposure=open_exposure,
            open_risk_percent=open_risk_percent,
            open_positions=open_positions,
            remaining_daily_budget_percent=remaining_daily_budget_percent,
            breaker_refusing=breaker_refusing,
            risk_records=risk_records,
            fixed_risk_percent=fixed_risk_percent,
            internal_paper_sfp=True,
            side_aware_fill=True,
            spread_haircut=self._fill_spread_haircut(assembled),
            min_stop_atr_floor=self._settings.sfp_min_stop_atr_multiple,
        )

    def _fill_spread_haircut(self, assembled: AssembledCanonicalEvidence) -> Decimal:
        """Per-asset mid haircut. A supplied bid/ask still bypasses it."""

        from app.services.paper_fill import paper_fill_spread_haircut_for_symbol

        quote = getattr(assembled, "current_price", None)
        symbol = getattr(quote, "provider_symbol", None) if quote is not None else None
        return paper_fill_spread_haircut_for_symbol(
            symbol if isinstance(symbol, str) else None,
            major_haircut=self._settings.paper_fill_major_spread_haircut,
            default_haircut=self._settings.paper_fill_spread_haircut,
        )

    def _eligibility_service(self) -> ActionEligibilityService:
        return ActionEligibilityService(store=self._runtime.eligibility_store, clock=self._clock)

    def _plan_service(self) -> CanonicalTradePlanService:
        return CanonicalTradePlanService(
            store=self._runtime.plan_store,
            lifecycle=self._runtime.lifecycle,
            eligibility=self._eligibility_service(),
            clock=self._clock,
        )

    def _audit(
        self,
        session: Session,
        *,
        target: PaperScanTarget,
        candidate: Candidate,
        event_type: AuditEventType,
        result: AuditResult,
        metadata: dict[str, object],
    ) -> None:
        AuditService(session).record(
            AuditRecordCreate(
                request_id=f"paper-loop:{candidate.candidate_id}",
                trace_id=f"paper-loop:{target.scan_scope}",
                event_type=event_type,
                resource_type="automated_paper_loop",
                actor_type=ActorType.SYSTEM,
                action=event_type.value,
                result=result,
                severity=AuditSeverity.INFO
                if result is AuditResult.SUCCESS
                else AuditSeverity.HIGH,
                user_id=target.user_id,
                organization_id=target.organization_id,
                resource_id=str(candidate.candidate_id),
                metadata=metadata,
            )
        )


def _proof(
    candidate: Candidate,
    stage: str,
    reason_code: str,
    *,
    revision_id: UUID | None = None,
) -> AutomatedPaperLoopProof:
    return AutomatedPaperLoopProof(
        stage=stage,
        reason_code=reason_code,
        candidate_id=candidate.candidate_id,
        trade_plan_revision_id=revision_id,
    )


def _lineage_refusal(
    *,
    target: PaperScanTarget,
    candidate: Candidate,
    assessment: SetupAssessment,
    window: CanonicalEvidenceWindowV1,
    assembled: AssembledCanonicalEvidence,
    policy: ExecutableStrategyPolicy,
) -> str | None:
    orgs = {
        target.organization_id,
        candidate.organization_id,
        assessment.organization_id,
        window.organization_id,
        assembled.organization_id,
        policy.organization_id,
    }
    if len(orgs) != 1:
        return "wrong_tenant"
    versions = {
        target.strategy_version_id,
        candidate.strategy_version_id,
        assessment.strategy_version_id,
        window.strategy_version_id,
        policy.strategy_version_id,
    }
    setups = {
        target.compiled_setup_definition_id,
        candidate.setup_definition_id,
        assessment.setup_definition_id,
        window.compiled_setup_definition_id,
    }
    hashes = {
        target.compiled_content_hash,
        candidate.executable_setup.content_hash,
        window.compiled_setup_content_hash,
        policy.compiled_content_hash,
    }
    if len(versions) != 1 or len(setups) != 1 or len(hashes) != 1:
        return "wrong_strategy_lineage"
    if candidate.evidence_window_hash != window.content_hash:
        return "wrong_strategy_lineage"
    if assembled.evidence_window_hash != window.content_hash:
        return "wrong_strategy_lineage"
    if policy.fusion_policy.policy_version != candidate.fusion_policy_version:
        return "wrong_strategy_lineage"
    return None


def _evidence_refusal(assembled: AssembledCanonicalEvidence, *, now: datetime) -> str | None:
    if assembled.replay:
        return "evidence_not_live"
    quote = assembled.current_price
    if quote is None:
        return "evidence_unavailable"
    if quote.fallback_used or quote.is_mock or not quote.is_live:
        return "evidence_not_live"
    if not quote.usable_as_current_market_price:
        return "stale_evidence"
    age = (now - quote.source_time).total_seconds()
    if age < 0 or age > _QUOTE_FRESH_SECONDS:
        return "stale_evidence"
    if quote.freshness.valid_until <= now:
        return "stale_evidence"
    clocks = assembled.clocks
    if not clocks.closed_evidence_valid or not clocks.quote_fresh:
        return "stale_evidence"
    if assembled.trigger_bar.finality.value != "final":
        return "stale_evidence"
    return None


def _paper_account(session: Session, target: PaperScanTarget) -> ExecutionAccount | None:
    return session.scalar(
        select(ExecutionAccount)
        .where(
            ExecutionAccount.organization_id == target.organization_id,
            ExecutionAccount.user_id == target.user_id,
            ExecutionAccount.enabled.is_(True),
        )
        .order_by(ExecutionAccount.created_at.asc(), ExecutionAccount.id.asc())
        .limit(1)
    )


def _profile_open_book(
    session: Session,
    target: PaperScanTarget,
    *,
    now: datetime,
    daily_loss_limit_percent: Decimal,
    include_book_buffer: bool = False,
    funding_rate: Decimal | None = None,
    live_verified: bool = False,
) -> ProfileOpenBook | str:
    """Server figures for one profile-sized plan. Never invents a full daily budget."""

    from app.db.models import Position
    from app.schemas.common import PositionStatus
    from app.services.risk_policy.plan_sizing import (
        ProfileOpenBook,
        canonical_open_stop_positions,
        open_risk_from_stops,
        remaining_daily_budget_percent,
    )

    accounting = DailyRiskAccounting(session, _risk_settings(session), clock=lambda: now)
    snapshot = accounting.sync_from_portfolio(
        organization_id=target.organization_id,
        user_id=target.user_id,
    )
    remaining = remaining_daily_budget_percent(
        daily_loss_limit_percent=daily_loss_limit_percent,
        equity=snapshot.account_equity,
    )
    if isinstance(remaining, str):
        return remaining
    rows = list(
        session.scalars(
            select(Position).where(
                Position.organization_id == target.organization_id,
                Position.user_id == target.user_id,
                Position.status == PositionStatus.OPEN,
            )
        ).all()
    )
    canonical = canonical_open_stop_positions(
        [
            (row.size, row.entry_price, row.planned_stop_price)
            for row in _canonical_open_lifecycles(session, target)
        ]
    )
    if isinstance(canonical, str):
        return canonical
    # Same open rows on both sides of the notional check. Closed lifecycles
    # and closed positions are excluded. Snapshot exposure is not used here:
    # a later canonical exposure rule may count closed reconciled demo rows,
    # and that figure must not fail every open-risk plan.
    priced = [
        *[(row.size, row.entry_price, row.stop_loss) for row in rows],
        *canonical,
    ]
    open_notional = Decimal("0")
    for size, entry, _stop in priced:
        if isinstance(size, Decimal) and isinstance(entry, Decimal):
            open_notional += size * entry
    measured = open_risk_from_stops(
        equity=snapshot.account_equity,
        positions=priced,
        open_notional=open_notional,
        include_book_buffer=include_book_buffer,
        funding_rate=funding_rate,
        live_verified=live_verified,
    )
    if isinstance(measured, str):
        return measured
    open_risk, count = measured
    return ProfileOpenBook(
        open_risk_percent=open_risk,
        open_notional=open_notional,
        open_positions=count,
        remaining_daily_budget_percent=remaining,
    )


def _stored_plan_terms(plan: object) -> tuple[Decimal, Decimal, Decimal, Decimal] | None:
    quantity = getattr(getattr(plan, "quantity", None), "value", None)
    basis = getattr(plan, "basis_policy", None)
    entry = getattr(getattr(basis, "execution_price", None), "value", None)
    exits = getattr(plan, "risk_and_exits", None)
    stop = getattr(getattr(exits, "stop", None), "value", None)
    rules = getattr(plan, "instrument_rules", None)
    multiplier = getattr(rules, "contract_multiplier", None)
    terms = (quantity, entry, stop, multiplier)
    if not all(isinstance(value, Decimal) and value.is_finite() and value > 0 for value in terms):
        return None
    return (
        cast(Decimal, quantity),
        cast(Decimal, entry),
        cast(Decimal, stop),
        cast(Decimal, multiplier),
    )


def _stored_plan_execution_refusal(
    loop: AutomatedPaperLoop,
    session: Session,
    target: PaperScanTarget,
    plan: object,
) -> str | None:
    """Re-check the equity-stop entry gate and current limits before approval.

    An equity-stop baseline that became overdue after the plan was sized
    still refuses. When a profile is active, the stored quantity is priced
    again against the current open book.
    """

    now = _execution_moment(loop)
    if now is None or plan is None:
        return "stored_plan_limits_uncomputed"
    if loop._uses_demo_risk_v2():
        return None  # The governed loop revalidates against the venue and locked ledger.
    if _breaker_refusing(session, target.organization_id, now):
        return "breaker_active"
    active = _load_active_profile(session, target.organization_id, loop._risk_policy_kind(), now)
    if active is None:
        return None
    from app.services.risk_policy.plan_sizing import (
        stored_plan_limit_refusal,
        stored_sizing_grade_cap,
    )

    funding_rate = loop._verified_funding_rate()
    book = _profile_open_book(
        session,
        target,
        now=now,
        daily_loss_limit_percent=active.profile.daily_loss_limit_percent,
        include_book_buffer=loop._risk_policy_kind() == "demo",
        funding_rate=funding_rate,
        live_verified=funding_rate is not None,
    )
    if isinstance(book, str):
        return book
    terms = _stored_plan_terms(plan)
    if terms is None:
        return "stored_plan_limits_uncomputed"
    quantity, entry, stop, multiplier = terms
    grade_cap = stored_sizing_grade_cap(plan, active.profile)
    if grade_cap is None:
        return "stored_plan_limits_uncomputed"
    return stored_plan_limit_refusal(
        quantity=quantity,
        entry=entry,
        stop=stop,
        contract_multiplier=multiplier,
        equity=_equity(session, target, now=now),
        book=book,
        profile=active.profile,
        execution_channel=loop._risk_policy_kind(),
        include_book_buffer=loop._risk_policy_kind() == "demo",
        sizing_grade_cap=grade_cap,
        funding_rate=funding_rate,
        live_verified=funding_rate is not None,
    )


def _canonical_open_lifecycles(session: Session, target: PaperScanTarget) -> list[JournalTrade]:
    """Open paper and demo lifecycles that are not already a Position row.

    The same scope as daily-risk exposure, so stop risk can explain that
    notional. A missing stop is refused by the caller.
    """

    return list(
        session.scalars(
            select(JournalTrade).where(
                JournalTrade.organization_id == target.organization_id,
                JournalTrade.user_id == target.user_id,
                JournalTrade.source.in_(
                    (JournalTradeSource.PAPER_EXECUTION, JournalTradeSource.MANUAL_DEMO_TEST)
                ),
                JournalTrade.execution_lifecycle_id.is_not(None),
                JournalTrade.linked_position_id.is_(None),
                JournalTrade.status == JournalTradeStatus.OPEN,
            )
        ).all()
    )


def _open_exposure(session: Session, target: PaperScanTarget, *, now: datetime) -> Decimal:
    accounting = DailyRiskAccounting(session, _risk_settings(session), clock=lambda: now)
    snapshot = accounting.sync_from_portfolio(
        organization_id=target.organization_id,
        user_id=target.user_id,
    )
    return snapshot.open_exposure_notional


def _execution_moment(loop: AutomatedPaperLoop) -> datetime | None:
    """Clock reading for a stored-plan recheck. A missing time is not guessed."""

    clock = getattr(loop, "_clock", None)
    now = getattr(clock, "now", None)
    if not callable(now):
        return None
    moment = now()
    if not isinstance(moment, datetime):
        return None
    return moment


def _missing_stored_plan_proof(
    loop: AutomatedPaperLoop,
    session: Session,
    target: PaperScanTarget,
    candidate: Candidate,
    revision_id: UUID,
    *,
    plan: object,
) -> AutomatedPaperLoopProof | None:
    """Block a stored-plan execution whose clock or plan cannot be read.

    When the clock is present and the plan is missing, leftover autonomous
    authorizations for that revision are revoked before the refusal. A missing
    clock is not a moment at which those rows can be revoked.
    """

    moment = _execution_moment(loop)
    if plan is not None and moment is not None:
        return None
    if plan is None and moment is not None:
        revoke_leftover_autonomous_authorizations(
            session,
            organization_id=target.organization_id,
            user_id=target.user_id,
            revision_id=revision_id,
            reason="stored_plan_limits_uncomputed",
            clock=loop._clock.now,
        )
    return _proof(candidate, "blocked", "stored_plan_limits_uncomputed", revision_id=revision_id)


def _breaker_refusing(session: Session, organization_id: UUID, now: datetime) -> bool:
    """Refuse on an overdue equity-stop baseline (AT-ADR-152).

    An account whose 00:00 UTC baseline is for an earlier day past the
    grace window refuses new entries even when the sweep has not run. The
    peak drawdown latch and the daily and consecutive pauses no longer
    refuse; the armed kill switch is checked separately.
    """

    from app.services.risk_policy.equity_stop import entry_baseline_overdue

    return entry_baseline_overdue(session, organization_id=organization_id, now=now)


def _commit_risk_record(
    loop: AutomatedPaperLoop,
    session: Session,
    *,
    organization_id: UUID,
    trade_id: str,
    now: datetime,
) -> None:
    records = getattr(loop, "_pending_risk_records", None)
    if not isinstance(records, list) or not records:
        return
    _persist_risk_record(
        session,
        organization_id=organization_id,
        trade_id=trade_id,
        records=records,
        now=now,
    )
    loop._pending_risk_records = []


def _persist_risk_record(
    session: Session,
    *,
    organization_id: UUID,
    trade_id: str,
    records: list[object],
    now: datetime,
) -> None:
    if not records:
        return
    from app.db.risk_policy import RiskPolicyTradeRecord
    from app.services.risk_policy.persistence import RiskPolicyService
    from app.services.risk_policy.records import TradeRiskRecord

    record = records[-1]
    if not isinstance(record, TradeRiskRecord):
        return
    existing = session.scalar(
        select(RiskPolicyTradeRecord.id).where(
            RiskPolicyTradeRecord.organization_id == organization_id,
            RiskPolicyTradeRecord.trade_id == trade_id,
        )
    )
    if existing is not None:
        return
    RiskPolicyService(session, AuditService(session)).record_trade(
        organization_id=organization_id,
        trade_id=trade_id,
        record=record,
        now=now,
    )


def _equity(session: Session, target: PaperScanTarget, *, now: datetime) -> Decimal:
    accounting = DailyRiskAccounting(session, _risk_settings(session), clock=lambda: now)
    snapshot = accounting.sync_from_portfolio(
        organization_id=target.organization_id,
        user_id=target.user_id,
    )
    return snapshot.account_equity


def _risk_settings(session: Session) -> RiskSettingsService:
    return RiskSettingsService(session, AuditService(session))


def _eligibility_command(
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
    demo_equity: Decimal | None = None,
) -> ActionEligibilityCommand:
    quote = assembled.current_price
    if quote is None:
        raise ValueError("Paper loop eligibility requires a current price.")
    if demo_equity is None:
        accounting = DailyRiskAccounting(session, _risk_settings(session), clock=lambda: now)
        snapshot = accounting.sync_from_portfolio(
            organization_id=target.organization_id,
            user_id=target.user_id,
        )
        equity, exposure = snapshot.account_equity, snapshot.open_exposure_notional
        risk_id = uuid5(
            _NAMESPACE,
            f"risk:{account.id}:{snapshot.day.isoformat()}:{snapshot.daily_locked}:"
            f"{snapshot.realized_pnl}:{snapshot.trade_count}",
        )
        risk = RiskStateSnapshot(
            risk_snapshot_id=risk_id,
            organization_id=target.organization_id,
            user_id=target.user_id,
            account_id=account.id,
            daily_locked=snapshot.daily_locked,
            daily_loss_limit=snapshot.daily_loss_limit,
            realized_pnl_today=snapshot.realized_pnl,
            trades_today=snapshot.trade_count,
        )
    else:
        # The locked demo ledger evaluates capacity at the claim.
        equity, exposure = demo_equity, Decimal("0")
        risk = RiskStateSnapshot(
            risk_snapshot_id=uuid5(_NAMESPACE, f"demo-risk:{account.id}:{now.isoformat()}"),
            organization_id=target.organization_id,
            user_id=target.user_id,
            account_id=account.id,
        )
    epoch_row = session.scalar(
        select(AccountSafetyEpoch).where(
            AccountSafetyEpoch.organization_id == target.organization_id,
            AccountSafetyEpoch.account_id == account.id,
        )
    )
    epoch = 1 if epoch_row is None else int(epoch_row.epoch)
    venue_state_id = uuid5(
        _NAMESPACE,
        f"venue:{window.content_hash}:{quote.price}:{quote.source_time.isoformat()}",
    )
    return ActionEligibilityCommand(
        candidate=candidate,
        assessment=assessment,
        evidence_window=window,
        account=AccountIdentity(
            organization_id=target.organization_id,
            user_id=target.user_id,
            account_id=account.id,
            account_active=bool(account.enabled),
        ),
        portfolio=PortfolioState(
            organization_id=target.organization_id,
            account_id=account.id,
            account_equity=equity,
            open_exposure_notional=exposure,
        ),
        risk=risk,
        safety=SafetyStateSnapshot(
            organization_id=target.organization_id,
            account_id=account.id,
            safety_epoch=epoch,
            kill_switch_active=False,
            global_kill_switch_active=bool(settings.global_kill_switch_active),
            kill_switch_unavailable=False,
        ),
        market_action=MarketActionEvidence(
            venue_state_id=venue_state_id,
            evidence_venue=candidate.evidence_venue,
            execution_venue=candidate.evidence_venue,
            evidence_price=quote.price,
            execution_price=quote.price,
            required_action_evidence_fresh=True,
            action_evidence_valid_until=quote.freshness.valid_until,
            basis_fresh=True,
            symbol=target.symbol,
        ),
        configuration=PaperExecutionConfiguration(
            execution_mode=ExecutionMode.PAPER,
            enable_real_trading=False,
            exchange_mode=ExchangeMode.PAPER_INTERNAL,
        ),
        correlation_id=candidate.correlation_id,
    )


def _sfp_structural_plan(
    assembled: AssembledCanonicalEvidence,
    spec: object,
    *,
    atr_multiple_floor: Decimal = Decimal("0"),
) -> tuple[Decimal, Decimal, Decimal, UUID] | str:
    """Read the confirmed SFP plan. Sizing and tick rounding stay with the caller."""

    from app.schemas.nested_continuation import BrainSetupState
    from app.signal_fusion.enums import EvidenceRole
    from app.strategy_brain.sfp.contracts import SfpSpec
    from app.strategy_brain.sfp.detector import detect_sfp
    from app.strategy_brain.sfp_runtime.assessment import select_detection

    if not isinstance(spec, SfpSpec):
        return "execution_policy_unsupported"
    observations = tuple(
        observation
        for observation, role in zip(
            assembled.assessment_command.public_observations,
            assembled.assessment_command.selected_roles,
            strict=True,
        )
        if role is EvidenceRole.STRUCTURE
    )
    scan = detect_sfp(
        assembled.bundle.bars_15m,
        observations,
        spec,
        evaluated_at=assembled.evaluated_at,
        tick_size=assembled.bundle.tick_size,
        atr_multiple_floor=atr_multiple_floor,
    )
    detection = select_detection(scan, assembled.bundle.bars_15m)
    if detection is None or detection.state is not BrainSetupState.CONFIRMED:
        return "setup_not_confirmed"
    plan = detection.trade_plan
    if plan is None:
        return "sfp_trade_plan_invalid"
    return plan.entry, plan.stop, plan.take_profit, detection.setup_id


# Stepped exits for Nested and SFP on the governed demo (strategy spec v1, Nov 2026):
# TP1 at about 1R (15%, then break-even), TP2 50% at the strategy's structure target,
# TP3 20% at the next structure level (merged into TP2 when there is none), and a 15%
# runner trailing the last closed candles.
_STRUCTURE_LADDER_FORMULAS = {
    "nested": ("nested-tp1-r-multiple", "nested-tp2-measured-move", "nested-tp3-extension-1618"),
    "sfp": ("sfp-tp1-r-multiple", "sfp-tp2-nearest-opposing", "sfp-tp3-next-opposing"),
}
_NESTED_TP3_EXTENSION = Decimal("1.618")
_TP1_MAX_SHARE_OF_TP2 = Decimal("0.6")


def structure_ladder_legs(
    *,
    family: str,
    is_long: bool,
    entry: Decimal,
    stop: Decimal,
    tp2: Decimal,
    tp3: Decimal | None,
    tp1_r: Decimal = Decimal("1"),
    runner_lookback_bars: int = 5,
) -> tuple[tuple[tuple[Decimal, Decimal, str], ...], dict[str, object]] | str:
    """TP1/TP2/TP3 legs and the closed-candle runner for a Nested or SFP plan.

    TP1 sits ``tp1_r`` R from the entry, but never past 60% of the way to TP2, so
    the ladder stays ordered. Prices are raw; the demo planner rounds them to the
    venue tick.
    """

    from app.services.partial_exits.runner import RUNNER_RULE_ID, RUNNER_RULE_VERSION

    sign = Decimal(1) if is_long else Decimal(-1)
    risk = (entry - stop) * sign
    reach = (tp2 - entry) * sign
    if risk <= 0:
        return "invalidated_by_price"
    if reach <= 0:
        return "invalidation_unavailable"
    f1, f2, f3 = _STRUCTURE_LADDER_FORMULAS[family]
    tp1 = entry + sign * min(tp1_r * risk, reach * _TP1_MAX_SHARE_OF_TP2)
    legs: list[tuple[Decimal, Decimal, str]] = [(tp1, Decimal("0.15"), f1)]
    if tp3 is not None and (tp3 - tp2) * sign > 0:
        legs += [(tp2, Decimal("0.5"), f2), (tp3, Decimal("0.2"), f3)]
    else:
        legs.append((tp2, Decimal("0.7"), f2))
    return tuple(legs), {
        "enabled": True,
        "activation_target_order": len(legs),
        "remaining_quantity_fraction": "0.15",
        "rule_id": RUNNER_RULE_ID,
        "rule_version": RUNNER_RULE_VERSION,
        "expression": f"lookback_bars={runner_lookback_bars}",
    }


_FIRST_LEVEL_FORMULAS = (
    "nested-tp1-r-multiple",
    "nested-tp2-first-structure-level",
    "nested-tp3-next-structure-level",
)
_HTF_FACTOR = 4  # 15m -> 1h, 30m -> 2h, 1h -> 4h: the next chart up is 4x the trigger
_HTF_PIVOT_WIDTH = 2


def htf_swing_levels(bars: tuple[OhlcvBar, ...], *, is_long: bool) -> list[Decimal]:
    """Confirmed swing highs (long) or lows (short) of the next chart up.

    The higher chart is built from the trigger candles: four consecutive candles that
    start on a boundary of the higher chart make one higher candle (UTC-aligned, as
    the exchange draws them). Incomplete blocks are dropped. A swing needs
    ``_HTF_PIVOT_WIDTH`` higher candles on each side with a lower high (long) or a
    higher low (short).
    """

    if len(bars) < _HTF_FACTOR:
        return []
    step = bars[1].interval_start - bars[0].interval_start if len(bars) > 1 else None
    if step is None or step.total_seconds() <= 0:
        return []
    block = step * _HTF_FACTOR
    epoch = datetime(1970, 1, 1, tzinfo=bars[0].interval_start.tzinfo)
    highs: list[Decimal] = []
    lows: list[Decimal] = []
    i = 0
    while i + _HTF_FACTOR <= len(bars):
        start = bars[i].interval_start
        if (start - epoch) % block:
            i += 1
            continue
        group = bars[i : i + _HTF_FACTOR]
        if any(group[k].interval_start != start + step * k for k in range(_HTF_FACTOR)):
            i += 1
            continue
        highs.append(max(b.high for b in group))
        lows.append(min(b.low for b in group))
        i += _HTF_FACTOR
    w = _HTF_PIVOT_WIDTH
    values = highs if is_long else [-low for low in lows]
    swings = [
        values[j]
        for j in range(w, len(values) - w)
        if values[j] > max(*values[j - w : j], *values[j + 1 : j + w + 1])
    ]
    return swings if is_long else [-v for v in swings]


def first_level_ladder_legs(
    *,
    is_long: bool,
    entry: Decimal,
    stop: Decimal,
    measured_move: Decimal,
    htf_levels: list[Decimal],
    tp1_r: Decimal = Decimal("0.75"),
    runner_lookback_bars: int = 5,
) -> tuple[tuple[tuple[Decimal, Decimal, str], ...], dict[str, object]] | str:
    """Nested ladder as chosen by the three-year backtest (26 Nov 2026).

    TP1 15% at ``tp1_r`` R; TP2 50% at the first of the measured move and the
    higher-chart swings beyond TP1; TP3 20% at the next one beyond TP2 (merged into
    TP2 at 70% when there is none); TP2 = TP1 + 1R when no level lies beyond TP1;
    15% runner on a closed-candle trail.
    """

    from app.services.partial_exits.runner import RUNNER_RULE_ID, RUNNER_RULE_VERSION

    sign = Decimal(1) if is_long else Decimal(-1)
    risk = (entry - stop) * sign
    if risk <= 0:
        return "invalidated_by_price"
    tp1 = entry + sign * tp1_r * risk

    def beyond(ref: Decimal) -> list[Decimal]:
        return sorted({p for p in (measured_move, *htf_levels) if (p - ref) * sign > 0},
                      key=lambda p: p * sign)  # fmt: skip

    levels = beyond(tp1)
    tp2 = levels[0] if levels else tp1 + sign * risk
    rest = beyond(tp2)
    f1, f2, f3 = _FIRST_LEVEL_FORMULAS
    legs: list[tuple[Decimal, Decimal, str]] = [(tp1, Decimal("0.15"), f1)]
    if rest:
        legs += [(tp2, Decimal("0.5"), f2), (rest[0], Decimal("0.2"), f3)]
    else:
        legs.append((tp2, Decimal("0.7"), f2))
    return tuple(legs), {
        "enabled": True,
        "activation_target_order": len(legs),
        "remaining_quantity_fraction": "0.15",
        "rule_id": RUNNER_RULE_ID,
        "rule_version": RUNNER_RULE_VERSION,
        "expression": f"lookback_bars={runner_lookback_bars}",
    }


def nested_extension_target(
    bars: tuple[OhlcvBar, ...], event: object, *, is_long: bool
) -> Decimal | None:
    """The 1.618 extension of the Nested impulse (anchor to impulse extreme)."""

    try:
        impulse = bars[event.impulse_index]
        anchor = bars[event.anchor_index]
    except (IndexError, AttributeError, TypeError):
        return None
    if is_long:
        span = impulse.high - anchor.low
        return impulse.high + _NESTED_TP3_EXTENSION * span if span > 0 else None
    span = anchor.high - impulse.low
    return impulse.low - _NESTED_TP3_EXTENSION * span if span > 0 else None


def sfp_next_opposing_level(
    assembled: AssembledCanonicalEvidence,
    spec: object,
    *,
    is_long: bool,
    entry: Decimal,
    tp2: Decimal,
) -> Decimal | None:
    """The nearest fresh opposing level clearly beyond TP2 (at least a quarter of the
    entry-to-TP2 distance further), from the same closed-evidence levels as the plan."""

    from app.signal_fusion.enums import EvidenceRole
    from app.strategy_brain.sfp.levels import derive_levels, level_evidence_fresh

    observations = tuple(
        observation
        for observation, role in zip(
            assembled.assessment_command.public_observations,
            assembled.assessment_command.selected_roles,
            strict=True,
        )
        if role is EvidenceRole.STRUCTURE
    )
    levels = derive_levels(
        assembled.bundle.bars_15m,
        observations,
        spec.parameters,
        evaluated_at=assembled.evaluated_at,
    )
    sign = Decimal(1) if is_long else Decimal(-1)
    gap = abs(tp2 - entry) / 4
    beyond = [
        level.price
        for level in levels
        if level.kind.support != is_long
        and level_evidence_fresh(level)
        and (level.price - tp2) * sign > gap
    ]
    if not beyond:
        return None
    return min(beyond, key=lambda price: abs(price - tp2))


def _sfp_quote_refusal(
    *,
    quote: Decimal,
    stop: Decimal,
    target: Decimal,
    is_long: bool,
) -> str | None:
    """Refuse a live quote that is already through the plan, or a rebased sub-1R.

    The structural entry stays the confirmation close. The paper fill is this
    side-aware price, with the same stop and target. A fill on the stop or the
    target has no remaining distance. Exactly 1R is still allowed.
    """

    beyond = (quote <= stop or quote >= target) if is_long else (quote >= stop or quote <= target)
    if beyond:
        return "sfp_quote_beyond_plan"
    reward = (target - quote) if is_long else (quote - target)
    risk = (quote - stop) if is_long else (stop - quote)
    if reward < risk:
        return "sfp_quote_reward_risk_below_minimum"
    return None


_DLINE_TARGET_FORMULAS = {
    "tp1": "dline-tp1-half-to-structure",
    "tp2": "dline-tp2-structure-extreme",
    "tp3": "dline-tp3-htf-swing",
}


def dline_quote_refusal(
    signal: object, *, entry: Decimal, stop: Decimal, spec: object
) -> str | None:
    """Recheck the D-line minimum reward/risk to TP2 at the executable entry."""

    long = signal.direction is TradeDirection.LONG
    tp2 = signal.targets[1].price
    risk = (entry - stop) if long else (stop - entry)
    reward = (tp2 - entry) if long else (entry - tp2)
    if risk <= 0 or reward <= 0:
        return "dline_quote_beyond_plan"
    if reward / risk < spec.parameters.minimum_reward_risk:
        return "dline_quote_reward_risk_below_minimum"
    return None


def dline_ladder(
    signal: object, spec: object
) -> tuple[tuple[tuple[Decimal, Decimal, str], ...], dict[str, object] | None]:
    """TP1/TP2/TP3 legs plus the closed-candle runner of the shared partial exits."""

    from app.services.partial_exits.runner import RUNNER_RULE_ID, RUNNER_RULE_VERSION

    ladder = tuple((t.price, t.fraction, _DLINE_TARGET_FORMULAS[t.label]) for t in signal.targets)
    if signal.runner_fraction <= 0:
        return ladder, None
    return ladder, {
        "enabled": True,
        "activation_target_order": len(ladder),
        "remaining_quantity_fraction": str(signal.runner_fraction),
        "rule_id": RUNNER_RULE_ID,
        "rule_version": RUNNER_RULE_VERSION,
        "expression": f"lookback_bars={spec.parameters.runner_trail_lookback_bars}",
    }


def dline_notes(signal: object, spec: object, *, demo: bool = False) -> str:
    p = spec.parameters
    parts = [
        f"D-line attempt={signal.attempt}",
        f"line={signal.line_id}",
        f"touches={signal.touch_count}",
        f"angle={signal.angle_degrees}",
        f"confidence={signal.confidence}",
        f"htf={signal.htf_timeframe.value}:{signal.htf_trend}",
        f"entry_mode={p.entry_mode}",
        f"breakout_fraction={p.breakout_fraction if p.entry_mode == 'split' else 1}",
        f"retest_limit={signal.retest_limit}",
        f"retest_expires_at={signal.retest_expires_at.isoformat()}",
    ]
    if demo and p.entry_mode == "split":
        parts.append("retest_leg=not_sent_demo_market_entries_only")
    return "; ".join(parts)[:1000]


def paper_spec_refusal(
    spec: object,
    evaluation_params: object,
    direction: TradeDirection | None,
) -> str | None:
    """Refuse every family the paper and demo plan builders do not know.

    Nested, SFP and D-line run in both directions (D-line on the governed demo
    only, see ``_plan_terms``). First-slice runs shorts only, with its own
    evaluation params. Anything else, in either direction, is
    ``spec_not_paper_executable``: it is never coerced into first-slice and
    never reduced to a single-target plan. ``direction=None`` checks the
    family only.
    """

    from app.schemas.nested_continuation import NestedContinuationSpec
    from app.schemas.strategy_pattern_spec import FirstSliceAuthoredPatternSpec
    from app.signal_fusion.first_slice_adapter import FirstSliceEvaluationParams
    from app.strategy_brain.dline.live import DlineLiveSpec
    from app.strategy_brain.sfp.contracts import SfpSpec

    if isinstance(spec, (NestedContinuationSpec, SfpSpec, DlineLiveSpec)):
        return None
    if not isinstance(spec, FirstSliceAuthoredPatternSpec):
        return "spec_not_paper_executable"
    if direction is None:
        return None
    if direction is not TradeDirection.SHORT:
        return "direction_not_paper_executable"
    if not isinstance(evaluation_params, FirstSliceEvaluationParams):
        return "execution_policy_unsupported"
    return None


def _plan_terms(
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
    accept_unprofiled_minimum: bool = False,
    fixed_risk_percent: Decimal | None = None,
    internal_paper_sfp: bool = False,
    governed_demo_sfp: bool = False,
    governed_demo_dline: bool = False,
    structure_ladder: bool = False,
    structure_ladder_tp1_r: Decimal = Decimal("1"),
    nested_ladder_targets: str = "measured_move",
    nested_signal_entry: bool = False,
    side_aware_fill: bool = False,
    spread_haircut: Decimal = Decimal("0"),
    min_stop_atr_floor: Decimal = Decimal("0"),
) -> TradePlanRevisionCreate | str:
    from app.schemas.nested_continuation import NestedContinuationSpec
    from app.strategy_brain.detector import detect_nested
    from app.strategy_brain.dline.live import DlineLiveSpec
    from app.strategy_brain.records import scoped_setup_id
    from app.strategy_brain.sfp.contracts import SfpSpec

    spec = policy.authored_spec
    # Only the two explicitly authorized paper/demo callers opt in.
    if isinstance(spec, SfpSpec) and not (internal_paper_sfp or governed_demo_sfp):
        return "sfp_execution_plan_not_authorized"
    # D-line collects data on the governed BloFin demo only (owner decision 2026-11-22).
    if isinstance(spec, DlineLiveSpec) and not governed_demo_dline:
        return "dline_execution_demo_only"
    if paper_spec_refusal(spec, None, None) is not None:
        # Unknown families are refused here too, never coerced to first-slice.
        return "spec_not_paper_executable"
    quote = assembled.current_price
    if quote is None:
        return "evidence_unavailable"
    is_long = candidate.direction is TradeDirection.LONG
    # Demo keeps the raw quote and replaces the entry from its own book.
    # Internal paper fills a long at the ask and a short at the bid.
    fill_quote = quote.price
    if side_aware_fill:
        from app.services.paper_fill import paper_fill_price

        filled = paper_fill_price(quote, is_long=is_long, spread_haircut=spread_haircut)
        if filled is None:
            return "evidence_unavailable"
        fill_quote = filled
    sfp = isinstance(spec, SfpSpec)
    nested = isinstance(spec, NestedContinuationSpec)
    dline_signal = None
    structural_setup_id: UUID | None = None
    nested_target: Decimal | None = None
    nested_event: object | None = None
    sfp_target: Decimal | None = None
    entry: Decimal
    stop: Decimal | None
    if sfp:
        resolved = _sfp_structural_plan(assembled, spec, atr_multiple_floor=min_stop_atr_floor)
        if isinstance(resolved, str):
            return resolved
        entry, stop, sfp_target, structural_setup_id = resolved
    elif isinstance(spec, DlineLiveSpec):
        from app.strategy_brain.dline.runtime import current_signal_from_assembly

        dline_signal = current_signal_from_assembly(assembled, spec)
        if dline_signal is None:
            return "setup_not_confirmed"
        entry = fill_quote
        stop = dline_signal.stop
        structural_setup_id = dline_signal.setup_id
    elif isinstance(spec, NestedContinuationSpec):
        events = detect_nested(assembled.bundle.bars_15m, spec, evaluated_at=assembled.evaluated_at)
        if not events or events[-1].state.value != "CONFIRMED":
            return "setup_not_confirmed"
        # A governed demo limit entry rests at the signal price (the confirmation close),
        # so its stop distance and stepped targets are built from there, as in the lab.
        signal_close = events[-1].entry if nested_signal_entry else None
        if nested_signal_entry and signal_close is None:
            return "setup_not_confirmed"
        entry = fill_quote if signal_close is None else signal_close
        stop = events[-1].stop
        nested_target = events[-1].targets[0] if events[-1].targets else None
        nested_event = events[-1]
        structural_setup_id = events[-1].setup_id
    else:
        from app.signal_fusion.first_slice_adapter import FirstSliceEvaluationParams

        entry = fill_quote
        if not isinstance(policy.evaluation_params, FirstSliceEvaluationParams):
            return "execution_policy_unsupported"
        stop = first_slice_short_invalidation_price(
            trigger=assembled.trigger_bar,
            bars_15m=assembled.bundle.bars_15m,
            tick_size=assembled.bundle.tick_size,
            params=policy.evaluation_params,
        )
    if stop is None:
        return "invalidation_unavailable"
    stop = (
        _floor_to_lot(stop, assembled.bundle.tick_size)
        if is_long
        else _ceil_to_tick(stop, assembled.bundle.tick_size)
    )
    if sfp and not governed_demo_sfp:
        if sfp_target is None:
            return "sfp_trade_plan_invalid"
        refusal = _sfp_quote_refusal(
            quote=fill_quote, stop=stop, target=sfp_target, is_long=is_long
        )
        if refusal is not None:
            return refusal
        # Fill at the side-aware live quote. Stop and target stay structural.
        entry = fill_quote
    if (is_long and stop >= entry) or (not is_long and stop <= entry):
        return "invalidated_by_price"
    distance = abs(stop - entry)
    ladder = None
    runner = None
    if dline_signal is not None:
        refusal = dline_quote_refusal(dline_signal, entry=entry, stop=stop, spec=spec)
        if refusal is not None:
            return refusal
        ladder, runner = dline_ladder(dline_signal, spec)
    if dline_signal is not None:
        target = dline_signal.targets[0].price
    elif sfp:
        target = sfp_target
    elif nested:
        target = nested_target
    else:
        target = entry - distance
    if (
        target is None
        or target <= 0
        or (is_long and target <= entry)
        or (not is_long and target >= entry)
    ):
        return "invalidation_unavailable"
    if structure_ladder and ladder is None and nested and nested_ladder_targets == "first_level":
        built = first_level_ladder_legs(
            is_long=is_long,
            entry=entry,
            stop=stop,
            measured_move=target,
            htf_levels=htf_swing_levels(assembled.bundle.bars_15m, is_long=is_long),
            tp1_r=structure_ladder_tp1_r,
        )
        if isinstance(built, str):
            return built
        ladder, runner = built
    if structure_ladder and ladder is None and (sfp or nested):
        # Demo-only stepped exits (the governed demo caller opts in per family).
        # The single structure target stays the sizing reward and becomes TP2.
        tp3 = (
            nested_extension_target(assembled.bundle.bars_15m, nested_event, is_long=is_long)
            if nested
            else sfp_next_opposing_level(assembled, spec, is_long=is_long, entry=entry, tp2=target)
        )
        built = structure_ladder_legs(
            family="nested" if nested else "sfp",
            is_long=is_long,
            entry=entry,
            stop=stop,
            tp2=target,
            tp3=tp3,
            tp1_r=structure_ladder_tp1_r,
        )
        if isinstance(built, str):
            return built
        ladder, runner = built
    leverage = Decimal("1")
    margin_mode = MarginMode.CROSS
    sizing_grade = None
    sizing_cap = None
    if active_profile is None:
        quantity = _quantity(equity=equity, entry=entry, distance=distance)
        if quantity is None:
            if not accept_unprofiled_minimum:
                return "size_below_minimum"
            # Geometry only. GovernedBloFinDemoLoop replaces this with
            # size_for_profile and does not submit the placeholder.
            quantity = _LOT
    else:
        from app.services.risk_policy.plan_sizing import ActiveProfile, size_for_profile

        if not isinstance(active_profile, ActiveProfile):
            return "risk_profile_unavailable"
        if open_positions is None or remaining_daily_budget_percent is None:
            return "open_book_uncomputed"
        if open_exposure > 0 and open_risk_percent <= 0:
            return "open_risk_uncomputed"
        grade, atr = _grade_for_plan(candidate, assembled)
        sized = size_for_profile(
            active=active_profile,
            grade=grade,
            equity=equity,
            entry=entry,
            stop=stop,
            target=target,
            direction="long" if is_long else "short",
            atr=atr,
            lot_step=_LOT,
            min_quantity=_LOT,
            open_risk_percent=open_risk_percent,
            open_notional=open_exposure,
            open_positions=open_positions,
            remaining_daily_budget_percent=remaining_daily_budget_percent,
            breaker_refusing=breaker_refusing,
            execution_channel="internal_paper",
            fixed_risk_percent=fixed_risk_percent,
        )
        if isinstance(sized, str):
            return sized
        quantity = sized.quantity
        leverage = sized.leverage
        margin_mode = MarginMode.ISOLATED
        sizing_grade = sized.grade
        sizing_cap = (
            fixed_risk_percent
            if fixed_risk_percent is not None
            else active_profile.profile.risk_percent(sized.grade)
        )
        if risk_records is not None:
            risk_records.append(sized.record)
    observed = quote.source_time
    if observed > now:
        return "stale_evidence"
    age = (now - observed).total_seconds()
    freshness = max(_QUOTE_FRESH_SECONDS + 1, int(age) + 1)
    valid_until = min(candidate.valid_until, eligibility_valid_until)
    if valid_until <= now:
        return "candidate_expired"
    terms = build_internal_paper_terms(
        candidate=candidate,
        account_id=account_id,
        entry=entry,
        stop=stop,
        target=target,
        quantity=quantity,
        observed=observed,
        leverage=leverage,
        margin_mode=margin_mode,
        now=now,
        valid_until=valid_until,
        freshness=freshness,
        symbol=quote.provider_symbol,
        tick_size=assembled.bundle.tick_size,
        target_formula=(
            "sfp-nearest-opposing-structure"
            if sfp
            else "nested-measured-impulse"
            if nested
            else "paper-internal-1r"
        ),
        ladder=ladder,
        runner=runner,
        presentation={
            "channel": AuthorizationChannel.API.value,
            "display_title": (
                "Internal paper SFP structure plan"
                if sfp
                else "D-line checklist plan"
                if dline_signal is not None
                else "Internal paper confirmed setup"
            ),
            **({"notes": dline_notes(dline_signal, spec)} if dline_signal is not None else {}),
            "strategy_id": str(policy.strategy_id),
            "strategy_version_id": str(candidate.strategy_version_id),
            "setup_id": str(
                scoped_setup_id(
                    policy.organization_id,
                    policy.strategy_version_id,
                    structural_setup_id,
                )
            )
            if structural_setup_id is not None
            else str(candidate.setup_definition_id),
            "evidence_reference": candidate.evidence_window_hash,
            "decision_reference": str(eligibility_id),
        },
    )
    if sizing_grade is not None and sizing_cap is not None:
        from app.services.risk_policy.plan_sizing import with_profile_sizing_grade

        return with_profile_sizing_grade(terms, sizing_grade, sizing_cap)
    return terms


def _grade_for_plan(
    candidate: Candidate, assembled: AssembledCanonicalEvidence
) -> tuple[GradeDecision, Decimal | None]:
    """Grade from bars already on the assembly. Does not fetch another price."""

    from app.services.risk_policy.grader import GradeDecision
    from app.services.risk_policy.plan_sizing import grade_from_bars

    direction = "long" if candidate.direction is TradeDirection.LONG else "short"
    try:
        return grade_from_bars(
            direction=direction,
            symbol=candidate.evidence_instrument.symbol
            if hasattr(candidate.evidence_instrument, "symbol")
            else str(candidate.evidence_instrument),
            timeframe=candidate.timeframe.value,
            bars=assembled.bundle.bars_15m,
        )
    except (AttributeError, TypeError, ValueError):
        return GradeDecision(None, "deterministic-grade/v1", None, None, "grade_unavailable"), None


def _load_active_profile(
    session: Session, organization_id: UUID, kind_value: str, now: datetime
) -> ActiveProfile | None:
    from app.services.risk_policy.persistence import RiskPolicyService
    from app.services.risk_policy.plan_sizing import ActiveProfile
    from app.services.risk_policy.profile import PolicyKind

    profile, row, _scheduled = RiskPolicyService(session, AuditService(session)).read(
        organization_id=organization_id, kind=PolicyKind(kind_value), now=now
    )
    if row is None:
        return None
    return ActiveProfile(profile=profile, version_id=row.id)


def _quantity(*, equity: Decimal, entry: Decimal, distance: Decimal) -> Decimal | None:
    limits = RiskEngine().limits
    risk_pct = limits.max_position_pct_of_equity
    notional_cap = equity * risk_pct / Decimal("100")
    if notional_cap < _MIN_NOTIONAL or distance <= 0 or entry <= 0:
        return None
    risk_cash = equity * Decimal("1") / Decimal("100")
    raw = min(risk_cash / distance, notional_cap / entry)
    quantity = _floor_to_lot(raw, _LOT)
    if quantity < _LOT or quantity * entry < _MIN_NOTIONAL:
        return None
    if quantity * entry > notional_cap:
        return None
    return quantity


def _floor_to_lot(quantity: Decimal, lot: Decimal) -> Decimal:
    steps = (quantity / lot).to_integral_value(rounding=ROUND_FLOOR)
    return steps * lot


def _ceil_to_tick(value: Decimal, tick: Decimal) -> Decimal:
    steps = (value / tick).to_integral_value(rounding=ROUND_CEILING)
    return steps * tick


def _plan_command(
    *,
    target: PaperScanTarget,
    candidate: Candidate,
    account_id: UUID,
    eligibility_id: UUID,
    terms: TradePlanRevisionCreate,
) -> CanonicalTradePlanCommand:
    return CanonicalTradePlanCommand(
        organization_id=target.organization_id,
        user_id=target.user_id,
        account_id=account_id,
        candidate_id=candidate.candidate_id,
        eligibility_id=eligibility_id,
        terms=terms,
        idempotency_key=f"paper-loop:{candidate.candidate_id}",
        correlation_id=candidate.correlation_id,
    )


def _execute_request(
    *,
    target: PaperScanTarget,
    account_id: UUID,
    revision_id: UUID,
    authorization_id: UUID,
    candidate_id: UUID,
    autonomous: bool = False,
) -> ExecutePaperPlanRequest:
    """Build one paper execution request.

    Human and API approvals keep ``paper-exec:{candidate_id}`` so an existing
    human binding still replays. An autonomous attempt appends the authorization
    id. The canonical payload hash includes that id, so a committed blocked
    command for a revoked or expired authorization would conflict with the
    reissued authorization if both reused the candidate key. The plan-entry
    claim still admits one ALLOW per revision across keys, authorizations, and
    workers. A consumed authorization is reused, so an allowed binding stays
    single-use.
    """

    key = f"paper-exec:{candidate_id}"
    if autonomous:
        key = f"paper-exec:{candidate_id}:{authorization_id}"
    return ExecutePaperPlanRequest(
        organization_id=target.organization_id,
        user_id=target.user_id,
        account_id=account_id,
        authorization_id=authorization_id,
        revision_id=revision_id,
        idempotency_key=key,
    )


def _approve_action() -> ApprovalAction:
    return ApprovalAction.APPROVE


def _find_open_journal(
    session: Session,
    *,
    organization_id: UUID,
    command_id: UUID,
    candidate_id: UUID,
) -> JournalTrade | None:
    trade = session.scalar(
        select(JournalTrade).where(
            JournalTrade.organization_id == organization_id,
            JournalTrade.execution_lifecycle_id == command_id,
        )
    )
    if trade is None or trade.candidate_id != candidate_id:
        return None
    if _journal_status(trade) is not JournalTradeStatus.OPEN:
        return None
    return trade


def _fill_id(session: Session, command_id: UUID) -> UUID | None:
    return session.scalar(
        select(ExecutionFillFact.id).where(ExecutionFillFact.command_id == command_id)
    )


def _journal_status(trade: JournalTrade) -> JournalTradeStatus:
    if isinstance(trade.status, JournalTradeStatus):
        return trade.status
    return JournalTradeStatus(str(trade.status))


def _journal_status_value(trade: JournalTrade) -> str:
    status = trade.status
    if isinstance(status, JournalTradeStatus):
        return status.value
    return str(status)


def _open_journal(
    session: Session,
    *,
    organization_id: UUID,
    command_id: UUID,
    candidate_id: UUID,
) -> JournalTrade:
    trade = session.scalar(
        select(JournalTrade).where(
            JournalTrade.organization_id == organization_id,
            JournalTrade.execution_lifecycle_id == command_id,
        )
    )
    if trade is None or trade.candidate_id != candidate_id:
        raise ValueError("Internal paper fill did not open the candidate journal trade.")
    if _journal_status(trade) is not JournalTradeStatus.OPEN:
        raise ValueError("Internal paper fill did not leave the journal trade open.")
    return trade


# Only these eligibility reasons are risk limits. Stale data, venue, basis,
# account, configuration and candidate blocks keep their own reason code.
_RISK_BLOCK_REASONS = frozenset(
    {
        EligibilityReasonCode.BLOCKED_KILL_SWITCH.value,
        EligibilityReasonCode.BLOCKED_DAILY_LOSS.value,
        EligibilityReasonCode.BLOCKED_WEEKLY_LOSS.value,
        EligibilityReasonCode.BLOCKED_COOLDOWN.value,
        EligibilityReasonCode.BLOCKED_EXPOSURE.value,
        EligibilityReasonCode.BLOCKED_PORTFOLIO_CONFLICT.value,
    }
)


def _eligibility_reason(
    reason_codes: tuple[EligibilityReasonCode, ...], state: ActionEligibilityState
) -> str:
    """The dominant eligibility reason, or the state when no specific code is set."""
    specific = [code.value for code in reason_codes if code is not EligibilityReasonCode.ELIGIBLE]
    return specific[0] if specific else state.value


def _is_risk_block(reason: str) -> bool:
    return reason in _RISK_BLOCK_REASONS


def _audit_ids(
    *,
    candidate: Candidate,
    eligibility_id: UUID | None,
    revision_id: UUID | None,
    command_id: UUID | None,
    fill_id: UUID | None,
    journal_id: UUID | None,
    extra: dict[str, object] | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "candidate_id": str(candidate.candidate_id),
        "eligibility_id": None if eligibility_id is None else str(eligibility_id),
        "trade_plan_revision_id": None if revision_id is None else str(revision_id),
        "execution_command_id": None if command_id is None else str(command_id),
        "paper_fill_id": None if fill_id is None else str(fill_id),
        "journal_trade_id": None if journal_id is None else str(journal_id),
        "exchange_mode": ExchangeMode.PAPER_INTERNAL.value,
        "execution_venue": "PAPER_INTERNAL",
    }
    if extra:
        payload.update(extra)
    return payload

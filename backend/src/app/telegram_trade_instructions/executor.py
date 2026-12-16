"""The only path from a Telegram instruction to an order: the governed BloFin DEMO path.

"Now": one fresh governed demo snapshot, the owner plan (bot sizing and
refusals), owner approval on channel TELEGRAM, the unchanged
``PaperPlanClaimService`` (kill switch, safety epoch, demo risk v2 caps, daily
loss, one entry per coin; its BLOCK is final), then the governed dispatcher's
single POST. The governed loop then reconciles the fill, runs the ladder,
backup stop and journal and pages TP/stop/close like any bot trade.

Levels (Option 1): watched on the demo WebSocket feed (``ConditionMonitor``) and
entered the same way the moment the level and its conditions are met.

Levels (Option 2, ``TELEGRAM_TRADE_VENUE_TRIGGERS_ENABLED``): a level with no
conditions to watch (a with-the-move level, or one marked ``instant``) rests on
BloFin as one trigger order with its stop attached, so BloFin fills it within
milliseconds of the touch whatever our worker is doing. It is sized and claimed
at ARMING through the same unchanged claim (its risk is reserved and the coin
taken while it rests; a BLOCK refuses arming), because once it rests BloFin
fills it with no further check of ours. The governed loop reconciles it like a
bot entry once it fires (``providers/exchange/governed_blofin_trigger.py``). One
instruction has exactly one route, chosen here and stored on the row: a venue
trigger is never watched, a watched level never rests on BloFin.

Exchange-data conditions (``market_conditions``): a level is watched (never rests
on BloFin) and the monitor checks the data at each close; a "now" entry checks
it once before the entry (``MarketConditionsFeed.check_now``) and is not entered
when it does not hold. With the feature off they are refused at arming.

Every call re-checks ``execution_refusal`` (demo host only, paper mode, real
trading off, pinned demo account). Nothing here can reach a live venue.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import structlog
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.providers.exchange.blofin_client import BloFinClient
from app.providers.exchange.governed_blofin import (
    DemoVenueSnapshot,
    GovernedBloFinDemoProvider,
)
from app.schemas.trade_plan import EntrySide
from app.telegram_trade_instructions.conditions import (
    Decision,
    WatchedInstruction,
    watch_conditions,
)
from app.telegram_trade_instructions.contracts import EntryKind, RiskSpec, Side
from app.telegram_trade_instructions.inbound import ArmResult, StageClock
from app.telegram_trade_instructions.levels import StructureLevels
from app.telegram_trade_instructions.market_conditions import DataCheck
from app.telegram_trade_instructions.market_data import MarketConditionsFeed
from app.telegram_trade_instructions.messages import InstructionView
from app.telegram_trade_instructions.validation import (
    ArmedPlan,
    MarketReference,
    PlannedTarget,
    Refusal,
    risk_budget_usd,
)
from app.telegram_trade_instructions.venue import VenueTriggerState
from app.telegram_trade_instructions.warm_state import BookRows, WarmDemoState, WarmSnapshot

logger = structlog.get_logger(__name__)

_EQUITY_TTL_SECONDS = 30.0
# A triggered level must reach its claim, and its send, within this many seconds of
# the trigger; later it aborts and fences its command. Well under the inbound
# recovery timeout (TRIGGER_RECOVERY_SECONDS), so recovery never races an entry.
ENTRY_DEADLINE_SECONDS = 60
# Plain words for the claim and planner refusal codes the owner is most likely to see.
_REFUSAL_WORDS = {
    "safety_epoch_blocking": "the kill switch or a safety hold is on",
    "demo_account_already_claimed": "a demo position or order is already open for that coin",
    "insufficient_daily_loss_allocation": "the daily loss limit is reached",
    "insufficient_daily_trade_allocation": "the account's daily trade limit is reached",
    "demo_depth_exceeds_risk_limit": "the size would risk more than allowed",
    "demo_risk_grade_blocked": "the bot's risk settings block ungraded entries",
    "demo_risk_settings_changed": "the bot's leverage settings changed; try again",
    "demo_risk_model_v2_disabled": "demo risk model v2 is off",
    "demo_equity_unverified": "the demo balance could not be read",
    "demo_fees_exceed_risk_limit": "the stop is too close for fees",
    "demo_margin_exceeds_available": "not enough demo margin",
    "demo_size_below_minimum": "the size is below BloFin's minimum",
    "planned_reward_risk_below_minimum": (
        "the targets are too close for this stop (on average they must be at least as far "
        "as the stop). Give farther targets or a closer stop"
    ),
    "entry_deadline": "the entry took too long after the trigger, so it was stopped",
    "demo_price_invalidates_setup": "the price is already beyond the stop",
    "demo_quote_stale": "the demo price is stale",
    "demo_quote_depth_insufficient": "not enough demo order book depth",
    "trigger_level_passed": "the price is already past your level; use 'now'",
    "trigger_at_last_price": "the price is exactly at your level right now; use 'now'",
    "trigger_refused": "BloFin refused the resting order",
    "trigger_not_sent": "a check right before sending it to BloFin refused it",
}

# Snapshot refusals the configured-leverage write answers (a coin BloFin still has on its
# default leverage, or a margin mode that differs from the bot's setting).
_LEVERAGE_FIXABLE = frozenset(
    {"leverage_mismatch", "leverage_not_one", "margin_mode_not_isolated", "margin_mode_not_cross"}
)

OnEvent = Callable[[UUID, ArmResult, str], None]
TryTrigger = Callable[[UUID], bool]


def refusal_words(code: str) -> str:
    return _REFUSAL_WORDS.get(code, "a safety check refused it")


@dataclass(slots=True)
class _Pending:
    plan: ArmedPlan
    risk_usd: Decimal


class GovernedDemoInstructionExecutor:
    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        provider_factory: Callable[[], GovernedBloFinDemoProvider],
        levels: StructureLevels | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._factory = session_factory
        self._provider_factory = provider_factory
        self._provider: GovernedBloFinDemoProvider | None = None
        self._levels = levels or StructureLevels()
        self._clock = clock
        self._monotonic = monotonic
        self._equity: tuple[float, Decimal] | None = None
        self._lock = threading.Lock()
        self._pending: dict[UUID, _Pending] = {}
        self._monitor: object | None = None
        self._on_event: OnEvent | None = None
        self._try_trigger: TryTrigger | None = None
        # Met, between the pending pop and the row's armed -> triggered CAS.
        self._firing: set[UUID] = set()
        # Fast path ("now" trades): warm governed reads and the WebSocket book.
        self._warm: WarmDemoState | None = None
        self._ticks: dict[str, Decimal] = {}
        self._books: Callable[[str], BookRows | None] | None = None
        # Started/stopped by the Telegram runtime only while it holds the lease
        # (attach_lifecycle). Without a lifecycle (tests) it is always active.
        self._active = True
        # Serializes activate/deactivate with their start/stop calls (main cycle and
        # the inbound lane thread can both change it).
        self._lifecycle = threading.Lock()
        self._starts: list[Callable[[], None]] = []
        self._stops: list[Callable[[], None]] = []
        # Exchange-data conditions (TELEGRAM_MARKET_CONDITIONS_ENABLED); None = refused.
        self._market: MarketConditionsFeed | None = None

    # ------------------------------------------------------------ wiring

    def attach_monitor(self, monitor: object) -> None:
        """A ``ConditionMonitor`` built with ``on_met=self.on_condition_met``."""

        self._monitor = monitor

    def attach_market(self, market: MarketConditionsFeed) -> None:
        self._market = market

    def data_note(self, instruction_id: UUID) -> str | None:
        """The last exchange-data check of a watched instruction, in plain words."""

        read = getattr(self._monitor, "data_check", None)
        found = read(instruction_id) if callable(read) else None
        return found.text() if isinstance(found, DataCheck) else None

    def attach_events(self, on_event: OnEvent) -> None:
        """Status updates after the reply (condition met, entered, skipped)."""

        self._on_event = on_event

    def attach_warm(
        self, warm: WarmDemoState, *, books: Callable[[str], BookRows | None] | None = None
    ) -> None:
        """Fast path: snapshot from warm reads, book from ``books`` (the demo WebSocket)."""

        self._warm = warm
        self._books = books

    def keep_warm(self) -> None:
        """One cheap public GET on the order client, so its pooled connection stays open."""

        instrument = f"{self._settings.telegram_trade_coins[0].upper()}-USDT"
        self._client().request(
            "GET", "/api/v1/market/books", params={"instId": instrument, "size": "1"}
        )

    def attach_lifecycle(self, *, start: Callable[[], None], stop: Callable[[], None]) -> None:
        """Background parts (the demo feed) that run only while active."""

        self._starts.append(start)
        self._stops.append(stop)
        self._active = False

    @property
    def active(self) -> bool:
        return self._active

    def activate(self) -> None:
        """Start the feed (Telegram runtime, lease held, kill switch off, flag on)."""

        with self._lifecycle:
            with self._lock:
                if self._active:
                    return
                self._active = True
            for start in self._starts:
                start()
        logger.info("telegram_instruction_executor_active")

    def deactivate(self) -> None:
        """Stop the feed and every watch: this replica no longer holds the lease (or the
        kill switch is on, or it shuts down). Rows stay armed in the database and the
        lease holder resumes them; a watch left here could not win the trigger CAS
        legitimately, so none is kept."""

        with self._lifecycle:
            with self._lock:
                if not self._active:
                    return
                self._active = False
                self._pending.clear()
            forget_all = getattr(self._monitor, "forget_all", None)
            if callable(forget_all):
                forget_all()
            for stop in self._stops:
                try:
                    stop()
                except Exception:
                    logger.warning("telegram_instruction_stop_failed", exc_info=True)
        logger.info("telegram_instruction_executor_inactive")

    def attach_trigger(self, try_trigger: TryTrigger) -> None:
        """The row's armed -> triggered compare-and-set, run before every level entry."""

        self._try_trigger = try_trigger

    # ------------------------------------------------------------ InstructionExecutor

    def cached_price(self, instrument: str) -> Decimal | None:
        """The live feed's price with no venue call (the parser's ``185,190`` hint)."""

        feed = getattr(self._monitor, "feed", None)
        if feed is None:
            return None
        try:
            reference: MarketReference = feed.reference(instrument)
        except LookupError:
            return None
        return reference.price if reference.is_live else None

    def structure_stop(self, instrument: str, *, is_long: bool, price: Decimal) -> Decimal | None:
        """The last swing low (long) or high (short) beyond ``price``: a stop the owner
        described as "under the low". None when the chart has none."""

        try:
            return self._levels.stop_level(instrument=instrument, is_long=is_long, price=price)
        except Exception:
            return None

    def tick_size(self, instrument: str) -> Decimal | None:
        """The instrument's price tick (warm read, else one cached public read), or None."""

        if self._warm is not None:
            warm_tick = self._warm.tick_size(instrument)
            if warm_tick is not None:
                return warm_tick
        cached = self._ticks.get(instrument)
        if cached is not None:
            return cached
        try:
            from app.providers.exchange.governed_blofin import demo_instrument_terms

            symbol = instrument.replace("-", "")
            tick = demo_instrument_terms(
                self._client().request(
                    "GET", "/api/v1/market/instruments", params={"instId": instrument}
                ),
                symbol=symbol,
            )[0]
        except Exception:
            return None
        self._ticks[instrument] = tick
        return tick

    def reference(self, instrument: str) -> MarketReference:
        monitor = self._monitor
        feed = getattr(monitor, "feed", None)
        if feed is not None:
            for read in ("book_reference", "reference"):
                method = getattr(feed, read, None)
                if not callable(method):
                    continue
                try:
                    reference: MarketReference = method(instrument)
                except LookupError:
                    continue
                if reference.is_live:
                    return reference
        quote = self._client().request(
            "GET", "/api/v1/market/books", params={"instId": instrument, "size": "1"}
        )
        row = quote[0] if isinstance(quote, list) and quote else quote
        asks = row.get("asks") if isinstance(row, dict) else None
        bids = row.get("bids") if isinstance(row, dict) else None
        if not asks or not bids:
            raise LookupError(f"no demo book for {instrument}")
        mid = (Decimal(str(asks[0][0])) + Decimal(str(bids[0][0]))) / 2
        return MarketReference(
            price=mid, observed_at=self._clock(), source="blofin_demo_book", is_live=True
        )

    def risk_budget(self, risk: RiskSpec) -> Decimal | Refusal:
        from app.db.models import BotRiskSettings

        with self._factory() as session:
            config = session.get(BotRiskSettings, 1)
            percent = None if config is None else Decimal(config.risk_per_trade_pct)
        if percent is None:
            return Refusal("risk_settings_missing", "The bot's risk per trade is not set.")
        equity = self._warm.equity() if self._warm is not None else None
        if equity is None:
            equity = self._equity_value()
        if equity is None:
            return Refusal("equity_unverified", "The demo balance could not be read.")
        return risk_budget_usd(risk, equity=equity, risk_per_trade_percent=percent)

    def arm(
        self, plan: ArmedPlan, *, instruction_id: UUID, risk_usd: Decimal, stages: StageClock
    ) -> ArmResult:
        refusal = _execution_refusal(self._settings)
        if refusal is not None:
            return ArmResult(state="refused", reason=refusal, message="Telegram trading is off.")
        data = plan.instruction.conditions.data
        if data and self._market is None:
            return ArmResult(
                state="refused",
                reason="market_conditions_off",
                message="Exchange-data conditions (funding, open interest, long/short "
                "ratio, CVD) are switched off.",
            )
        if plan.instruction.kind is EntryKind.NOW:
            if data:
                assert self._market is not None
                check = self._market.check_now(plan.instruction.coin, data)
                stages.mark("market_data")
                if not check.met:
                    return ArmResult(
                        state="refused",
                        reason=check.reason,
                        message="the exchange data did not hold, so nothing was entered.\n"
                        + check.text(),
                    )
                result = self.enter_now(
                    plan, instruction_id=instruction_id, risk_usd=risk_usd, stages=stages
                )
                return replace(result, data_note=check.text())
            return self.enter_now(
                plan, instruction_id=instruction_id, risk_usd=risk_usd, stages=stages
            )
        if self.venue_route(plan):
            return self._rest_on_venue(
                plan, instruction_id=instruction_id, risk_usd=risk_usd, stages=stages
            )
        return self._watch(plan, instruction_id=instruction_id, risk_usd=risk_usd)

    def venue_route(self, plan: ArmedPlan) -> bool:
        """Option 2 routing: a level with nothing to watch (no volume, candle or
        slice-through guard; ``instant`` drops the default guards) rests on BloFin.

        Only in demo data mode (one entry per coin): outside it the one-entry gate is
        account-wide, so a trigger resting for hours would block every bot entry. The
        level is then watched by the bot (Option 1) instead."""

        from app.services.demo_data_mode import demo_data_mode_enabled

        instruction = plan.instruction
        if (
            not self._settings.telegram_trade_venue_triggers_enabled
            or not demo_data_mode_enabled(self._settings)
            or instruction.kind is not EntryKind.LEVEL
            or plan.trigger_direction is None
        ):
            return False
        guards = watch_conditions(
            instruction.conditions, side=instruction.side, trigger_direction=plan.trigger_direction
        )
        return guards is None

    def cancel(self, view: InstructionView) -> bool:
        with self._lock:
            self._pending.pop(view.instruction_id, None)
        forget = getattr(self._monitor, "forget", None)
        if callable(forget):
            forget(view.instruction_id)
        return True

    # ------------------------------------------------------------ levels

    def watching(self, instruction_id: UUID) -> bool:
        with self._lock:
            return instruction_id in self._pending or instruction_id in self._firing

    def resume(
        self, plan: ArmedPlan, *, instruction_id: UUID, risk_usd: Decimal, armed_at: datetime
    ) -> bool:
        """Watch an armed row again after a restart, with the guards it was armed with
        and its original arming time (a stop traded meanwhile still skips it)."""

        if (
            _execution_refusal(self._settings) is not None
            or self._monitor is None
            or not self._active
        ):
            return False
        if self.watching(instruction_id):
            return True
        self._start_watch(plan, instruction_id=instruction_id, risk_usd=risk_usd, armed_at=armed_at)
        logger.info("telegram_instruction_watch_resumed", coin=plan.instruction.coin)
        return True

    def _watch(self, plan: ArmedPlan, *, instruction_id: UUID, risk_usd: Decimal) -> ArmResult:
        if self._monitor is None or not self._active:
            return ArmResult(
                state="refused",
                reason="feed_unavailable",
                message="Level instructions need the live demo price feed, which is off.",
            )
        instruction = plan.instruction
        assert instruction.level is not None and plan.trigger_direction is not None
        conditions = watch_conditions(
            instruction.conditions, side=instruction.side, trigger_direction=plan.trigger_direction
        ) or replace(instruction.conditions, raw=False)
        watched_plan = replace(plan, instruction=replace(instruction, conditions=conditions))
        self._start_watch(
            watched_plan, instruction_id=instruction_id, risk_usd=risk_usd, armed_at=self._clock()
        )
        return ArmResult(state="armed", plan=watched_plan)

    def _start_watch(
        self, plan: ArmedPlan, *, instruction_id: UUID, risk_usd: Decimal, armed_at: datetime
    ) -> None:
        monitor = self._monitor
        instruction = plan.instruction
        assert monitor is not None
        assert instruction.level is not None and plan.trigger_direction is not None
        watched = WatchedInstruction(
            side=instruction.side,
            level=instruction.level,
            stop=instruction.stop,
            trigger_direction=plan.trigger_direction,
            conditions=instruction.conditions,
            armed_at=armed_at,
        )
        with self._lock:
            self._pending[instruction_id] = _Pending(plan, risk_usd)
        self._levels_prewarm(instruction.instrument)
        monitor.watch(instruction_id, instruction.instrument, watched)  # type: ignore[attr-defined]

    def recover_trigger(self, instruction_id: UUID) -> tuple[str, UUID | None]:
        """A row left ``triggered`` (crash between the trigger CAS and the entry).

        Read the claim made under ``telegram-instruction:<id>`` and its venue send:
        ``("entered", command)`` when the order went out (the governed loop owns it
        from here, reconciling by client id), ``("unsent", None)`` when nothing was
        or can be sent, ``("pending", command)`` while the send is still being
        reconciled by client id (asked again next cycle).
        """

        from sqlalchemy import select

        from app.db.models import ExecutionIdempotencyBinding, VenueSubmitEffect
        from app.schemas.execution_protocol import (
            ExecutionCommandOutcome,
            VenueSubmitEffectState,
        )

        key = f"telegram-instruction:{instruction_id}"
        with self._factory() as session:
            binding = session.scalar(
                select(ExecutionIdempotencyBinding).where(
                    ExecutionIdempotencyBinding.opaque_key == key
                )
            )
            if binding is None or binding.command_id is None:
                return "unsent", None
            if binding.outcome is not ExecutionCommandOutcome.ALLOW:
                return "unsent", None
            command_id = binding.command_id
            effect = session.scalar(
                select(VenueSubmitEffect).where(VenueSubmitEffect.command_id == command_id)
            )
        if effect is None or effect.state is VenueSubmitEffectState.PROVEN_UNSENT:
            return "unsent", None
        if effect.state in {VenueSubmitEffectState.CREATED, VenueSubmitEffectState.LEASED}:
            # Not dispatched yet: fence it so a slow entry can no longer lease,
            # authorize or POST it, then (only then) it is unsent.
            return ("unsent", None) if self._fence_unsent(command_id) else ("pending", command_id)
        if effect.state is VenueSubmitEffectState.SEND_ATTEMPTED:
            if effect.reconciliation_disposition == "REJECTED":
                return "unsent", None
            return "entered", command_id
        # Authorized or ambiguous: resolved by client id once the venue-absence
        # window after the plan's expiry has passed (no endless pending).
        return self._resolve_by_client_id(command_id)

    def _dispatcher(self, session: Session) -> object:
        from app.services.audit_service import AuditService
        from app.services.risk.settings_service import RiskSettingsService
        from app.services.safety_epoch import SafetyEpochService
        from app.services.venue_submit_dispatcher import VenueSubmitDispatcher

        audit = AuditService(session)
        epochs = SafetyEpochService(session, self._settings, RiskSettingsService(session, audit))
        return VenueSubmitDispatcher(session, epochs, clock=self._clock)

    def _fence_unsent(self, command_id: UUID) -> bool:
        """The existing fence for a never-dispatched effect (no provider request)."""

        with self._factory() as session:
            try:
                self._dispatcher(session).fence_proven_unsent(  # type: ignore[attr-defined]
                    command_id=command_id, release_reservation=True
                )
                session.commit()
            except Exception:
                session.rollback()
                logger.info("telegram_instruction_fence_refused", exc_info=True)
                return False
        return True

    def _resolve_by_client_id(self, command_id: UUID) -> tuple[str, UUID | None]:
        """After plan expiry plus the venue-absence margin: an order with this client id
        on BloFin is adopted; none (all three venue reads complete) releases the send as
        venue-absent through the dispatcher's own recovery. Unreadable stays pending."""

        from sqlalchemy import select

        from app.db.models import ExecutionCommand, VenueSubmitEffect
        from app.db.models import TradePlanRevision as PlanRow
        from app.providers.exchange.demo_reconciliation import venue_order_trace
        from app.schemas.execution_protocol import VenueSubmitEffectState
        from app.services.venue_submit_dispatcher import VENUE_ABSENCE_MARGIN

        with self._factory() as session:
            command = session.get(ExecutionCommand, command_id)
            plan = None if command is None else session.get(PlanRow, command.revision_id)
            effect = session.scalar(
                select(VenueSubmitEffect).where(VenueSubmitEffect.command_id == command_id)
            )
            if command is None or plan is None or effect is None:
                return "pending", command_id
            if self._clock() <= plan.valid_until + VENUE_ABSENCE_MARGIN:
                return "pending", command_id
            try:
                if effect.state is VenueSubmitEffectState.DISPATCH_AUTHORIZED:
                    self._dispatcher(session).recover_after_crash(  # type: ignore[attr-defined]
                        command_id=command_id, owner="telegram-recovery"
                    )
                session.commit()
            except Exception:
                session.rollback()
                logger.info("telegram_instruction_recover_ambiguous_failed", exc_info=True)
                return "pending", command_id
            client_order_id, instrument = effect.client_order_id, plan.execution_instrument
        checked_at = self._clock()
        try:
            trace = venue_order_trace(
                self._client(), inst_id=instrument, client_order_id=client_order_id
            )
        except Exception:
            logger.info("telegram_instruction_trace_unreadable", exc_info=True)
            return "pending", command_id
        if trace is not None and trace.endswith("_unreadable"):
            # A full or malformed pending page proves neither presence nor absence.
            return "pending", command_id
        if trace is not None:
            return "entered", command_id
        with self._factory() as session:
            try:
                self._dispatcher(session).release_venue_absent_send(  # type: ignore[attr-defined]
                    command_id=command_id, venue_checked_at=checked_at
                )
                session.commit()
            except Exception:
                session.rollback()
                logger.info("telegram_instruction_release_absent_refused", exc_info=True)
                return "pending", command_id
        return "unsent", None

    def on_condition_met(self, instruction_id: UUID, decision: Decision) -> None:
        with self._lock:
            if not self._active:
                return
            pending = self._pending.pop(instruction_id, None)
            if pending is None:
                return
            self._firing.add(instruction_id)
        try:
            # The row decides: armed -> triggered, or nothing is sent (cancelled,
            # expired, or another replica or feed tick already triggered it).
            if self._try_trigger is not None and not self._try_trigger(instruction_id):
                logger.info("telegram_instruction_trigger_lost", coin=pending.plan.instruction.coin)
                return
        finally:
            with self._lock:
                self._firing.discard(instruction_id)
        stages = StageClock()
        deadline = self._clock() + timedelta(seconds=ENTRY_DEADLINE_SECONDS)
        result = self.enter_now(
            pending.plan,
            instruction_id=instruction_id,
            risk_usd=pending.risk_usd,
            stages=stages,
            deadline=deadline,
        )
        if self._on_event is not None:
            self._on_event(instruction_id, result, decision.reason)

    def on_condition_note(self, instruction_id: UUID, check: DataCheck) -> None:
        """The level was reached but exchange data held the entry back for a while."""

        if self._on_event is not None:
            self._on_event(
                instruction_id,
                ArmResult(
                    state="note",
                    reason=check.reason,
                    message="Waiting: your level is reached but the exchange data does "
                    f"not allow the entry yet.\n{check.text()}",
                ),
                check.reason,
            )

    def on_condition_skipped(self, instruction_id: UUID, decision: Decision) -> None:
        with self._lock:
            self._pending.pop(instruction_id, None)
        if self._on_event is not None:
            self._on_event(
                instruction_id,
                ArmResult(state="skipped", reason=decision.reason),
                decision.reason,
            )

    # ------------------------------------------------------------ venue triggers

    def _rest_on_venue(
        self, plan: ArmedPlan, *, instruction_id: UUID, risk_usd: Decimal, stages: StageClock
    ) -> ArmResult:
        """Size, claim (reserve the risk now: BloFin fills it later with no check of
        ours) and place one trigger order. Nothing is watched for it."""

        try:
            return self._place_trigger(
                plan, instruction_id=instruction_id, risk_usd=risk_usd, stages=stages
            )
        except Exception as exc:
            logger.error(
                "telegram_instruction_trigger_failed",
                error_class=type(exc).__name__,
                exc_info=True,
            )
            return ArmResult(state="failed", reason="trigger_error", message="The arming failed.")

    def _place_trigger(
        self, plan: ArmedPlan, *, instruction_id: UUID, risk_usd: Decimal, stages: StageClock
    ) -> ArmResult:
        from app.db.models import BotRiskSettings
        from app.telegram_trade_instructions.owner_plan import OwnerPlanRequest, build_owner_plan

        settings = self._settings
        instruction = plan.instruction
        level, direction = instruction.level, plan.trigger_direction
        assert level is not None and direction is not None
        is_long = instruction.side is Side.LONG
        with self._factory() as session:
            config = session.get(BotRiskSettings, 1)
            if config is None:
                return _not_armed("demo_risk_settings_missing")
            leverage, margin_mode = Decimal(config.leverage), str(config.margin_mode)
        provider = self._get_provider()
        side = EntrySide.BUY if is_long else EntrySide.SELL
        got = self._full_snapshot(plan, side=side, leverage=leverage, margin_mode=margin_mode)
        if isinstance(got, ArmResult):
            return got
        snapshot = got
        stages.mark("snapshot")
        price = snapshot.price
        if (direction == "rises_to" and price >= level) or (
            direction == "falls_to" and price <= level
        ):
            return _not_armed("trigger_level_passed")
        final = self._final_targets(plan, entry=level)
        now = self._clock()
        request = OwnerPlanRequest(
            instruction_id=instruction_id,
            organization_id=UUID(settings.governed_blofin_demo_organization_id),
            user_id=UUID(settings.governed_blofin_demo_user_id),
            account_id=UUID(settings.governed_blofin_demo_account_id),
            side=side,
            stop=instruction.stop,
            targets=tuple((t.price, t.fraction) for t in final.targets),
            runner_fraction=final.runner_fraction,
            runner_lookback_bars=5,
            risk_usd=risk_usd,
            leverage=leverage,
            margin_mode=margin_mode,
            now=now,
            # The claim and the resting order live until the instruction expires.
            valid_for=plan.expires_at - now,
            trigger=(level, direction),
        )
        semantic = build_owner_plan(request, snapshot)
        stages.mark("planned")
        if isinstance(semantic, str):
            return _not_armed(semantic)
        command_id, blocked = self._claim(semantic, instruction_id, snapshot.venue_equity)
        stages.mark("claimed")
        if blocked is not None or command_id is None:
            return _not_armed(blocked or "execution_blocked")
        # Link the row before the POST: if this process dies before the reply, the
        # governed loop still finds the instruction (stuck ``received``) and cancels.
        self._link_command(instruction_id, command_id)
        self._dispatch(command_id, semantic.revision_id, provider, snapshot)
        stages.mark("order_acknowledged")
        client_order_id, outcome = self._effect_outcome(command_id)
        algo_id = provider.trigger_acks.pop(client_order_id, None)
        refusal = provider.trigger_refusals.pop(client_order_id, None)
        logger.info(
            "telegram_instruction_trigger_placed",
            outcome=outcome,
            refusal=refusal,
            **stages.stages,
        )
        if outcome == "acknowledged" and algo_id:
            return ArmResult(
                state="armed",
                venue_algo_id=algo_id,
                execution_command_id=command_id,
                plan=final,
                route="venue",
            )
        if outcome == "ambiguous":
            # The POST may have landed: the row rests on the venue route and the next
            # reconcile reads it back by client id (never a second POST).
            return ArmResult(
                state="armed",
                execution_command_id=command_id,
                plan=final,
                route="venue",
                message="BloFin has not confirmed it yet; the bot is checking.",
            )
        if refusal == "102071":
            return _not_armed("trigger_at_last_price")
        if outcome == "rejected":
            return _not_armed("trigger_refused")
        return _not_armed("trigger_not_sent" if outcome == "unsent" else "execution_blocked")

    def _link_command(self, instruction_id: UUID, command_id: UUID) -> None:
        from sqlalchemy import update

        from app.db.telegram_trade_instructions import TelegramTradeInstructionRow as Row

        with self._factory() as session:
            session.execute(
                update(Row).where(Row.id == instruction_id).values(execution_command_id=command_id)
            )
            session.commit()

    def _effect_outcome(self, command_id: UUID) -> tuple[str, str]:
        """(client order id, ``acknowledged`` | ``rejected`` | ``unsent`` | ``ambiguous``)."""

        from sqlalchemy import select

        from app.db.models import VenueSubmitEffect
        from app.schemas.execution_protocol import VenueSubmitEffectState

        with self._factory() as session:
            effect = session.scalar(
                select(VenueSubmitEffect).where(VenueSubmitEffect.command_id == command_id)
            )
            assert effect is not None
            state, disposition = effect.state, effect.reconciliation_disposition
            client_order_id = str(effect.client_order_id)
        if state is VenueSubmitEffectState.SEND_ATTEMPTED:
            return client_order_id, "rejected" if disposition == "REJECTED" else "acknowledged"
        if state in {
            VenueSubmitEffectState.PROVEN_UNSENT,
            VenueSubmitEffectState.CREATED,
            VenueSubmitEffectState.LEASED,
        }:
            return client_order_id, "unsent"
        return client_order_id, "ambiguous"

    def _trigger_plan(self, command_id: UUID) -> tuple[object, str] | None:
        """(plan, client order id) of a venue-trigger command, or None."""

        from sqlalchemy import select

        from app.db.models import ExecutionCommand, VenueSubmitEffect
        from app.db.models import TradePlanRevision as PlanRow
        from app.providers.exchange.governed_blofin_trigger import venue_trigger
        from app.services.mappers.trade_plan_mapper import trade_plan_revision_to_schema

        with self._factory() as session:
            command = session.get(ExecutionCommand, command_id)
            row = None if command is None else session.get(PlanRow, command.revision_id)
            effect = session.scalar(
                select(VenueSubmitEffect).where(VenueSubmitEffect.command_id == command_id)
            )
            if row is None or effect is None:
                return None
            plan = trade_plan_revision_to_schema(row)
            if venue_trigger(plan) is None:
                return None
            return plan, str(effect.client_order_id)

    def venue_state(self, command_id: UUID) -> VenueTriggerState:
        """Where an instruction's BloFin trigger is now (read only)."""

        found = self._trigger_plan(command_id)
        if found is None:
            return VenueTriggerState("unreadable")
        plan, _ = found
        try:
            status = self._get_provider().trigger_status(plan=plan)  # type: ignore[arg-type]
        except Exception:
            logger.info("telegram_instruction_trigger_unreadable", exc_info=True)
            return VenueTriggerState("unreadable")
        return self._with_settlement(command_id, VenueTriggerState.from_status(status, plan))

    def cancel_venue(self, command_id: UUID) -> VenueTriggerState:
        """Cancel the resting trigger and read it back. ``canceled``: nothing rests and
        the reservation is released; ``effective``: it fired first (adopt the fill);
        anything else: not proven yet (ask again)."""

        found = self._trigger_plan(command_id)
        if found is None:
            return VenueTriggerState("unreadable")
        plan, _ = found
        try:
            status = self._get_provider().cancel_trigger(plan=plan)  # type: ignore[arg-type]
        except Exception:
            logger.warning("telegram_instruction_trigger_cancel_failed", exc_info=True)
            return VenueTriggerState("unreadable")
        state = self._with_settlement(command_id, VenueTriggerState.from_status(status, plan))
        if state.state in {"canceled", "failed"}:
            self.release_venue(command_id)
        return state

    def _with_settlement(self, command_id: UUID, state: VenueTriggerState) -> VenueTriggerState:
        """``absent`` proves nothing by itself (a lost response may still be landing);
        it is final only once the send is proven unsent or rejected (the governed loop
        proves it after the send window)."""

        if state.state != "absent":
            return state
        from dataclasses import replace as replace_state

        from sqlalchemy import select

        from app.db.models import VenueSubmitEffect
        from app.schemas.execution_protocol import VenueSubmitEffectState

        with self._factory() as session:
            effect = session.scalar(
                select(VenueSubmitEffect).where(VenueSubmitEffect.command_id == command_id)
            )
            settled = effect is not None and (
                effect.state is VenueSubmitEffectState.PROVEN_UNSENT
                or effect.reconciliation_disposition == "REJECTED"
            )
        return replace_state(state, send_settled=settled)

    def release_venue(self, command_id: UUID) -> None:
        """Release the claim of a trigger BloFin shows cancelled with nothing filled
        (the same terminal step the governed reconcile takes; idempotent)."""

        with self._factory() as session:
            try:
                dispatcher = self._dispatcher(session)
                dispatcher.record_demo_order(command_id=command_id)  # type: ignore[attr-defined]
                dispatcher.record_demo_terminal(command_id=command_id)  # type: ignore[attr-defined]
                session.commit()
            except Exception:
                session.rollback()
                logger.warning("telegram_instruction_trigger_release_failed", exc_info=True)

    def venue_hold_reason(self) -> str | None:
        """Why no trigger may keep resting: kill switch, daily loss lock or the feature
        switched off. None while it may rest."""

        from app.services.demo_data_mode import demo_data_mode_enabled

        if (
            _execution_refusal(self._settings) is not None
            or not self._settings.telegram_trade_venue_triggers_enabled
            or not demo_data_mode_enabled(self._settings)
        ):
            return "venue_triggers_disabled"
        return self.trading_hold_reason()

    def trading_hold_reason(self) -> str | None:
        """``kill_switch`` or ``daily_loss_lock`` while new entries are blocked, else None
        (a read for the conversational snapshot and the venue hold above)."""

        from sqlalchemy import select

        from app.db.models import AccountRiskAccountingState
        from app.services.audit_service import AuditService
        from app.services.risk.kill_switch import KillSwitchService

        organization_id = UUID(self._settings.governed_blofin_demo_organization_id)
        with self._factory() as session:
            kill = KillSwitchService(session, AuditService(session), self._settings)
            if kill.is_execution_blocked(organization_id=organization_id):
                return "kill_switch"
            locked = session.scalar(
                select(AccountRiskAccountingState.daily_locked).where(
                    AccountRiskAccountingState.organization_id == organization_id,
                    AccountRiskAccountingState.account_id
                    == UUID(self._settings.governed_blofin_demo_account_id),
                )
            )
        return "daily_loss_lock" if locked else None

    # ------------------------------------------------------------ now

    def enter_now(
        self,
        plan: ArmedPlan,
        *,
        instruction_id: UUID,
        risk_usd: Decimal,
        stages: StageClock,
        deadline: datetime | None = None,
    ) -> ArmResult:
        """``deadline`` (triggered levels): no claim and no send after it."""

        refusal = _execution_refusal(self._settings)
        if refusal is not None:
            return ArmResult(state="refused", reason=refusal, message="Telegram trading is off.")
        try:
            return self._enter(
                plan,
                instruction_id=instruction_id,
                risk_usd=risk_usd,
                stages=stages,
                deadline=deadline,
            )
        except Exception as exc:
            logger.error(
                "telegram_instruction_entry_failed",
                error_class=type(exc).__name__,
                exc_info=True,
            )
            return ArmResult(state="failed", reason="entry_error", message="The entry failed.")

    def _enter(
        self,
        plan: ArmedPlan,
        *,
        instruction_id: UUID,
        risk_usd: Decimal,
        stages: StageClock,
        deadline: datetime | None = None,
    ) -> ArmResult:
        from app.db.models import BotRiskSettings
        from app.telegram_trade_instructions.owner_plan import OwnerPlanRequest, build_owner_plan

        settings = self._settings
        instruction = plan.instruction
        is_long = instruction.side is Side.LONG
        with self._factory() as session:
            config = session.get(BotRiskSettings, 1)
            if config is None:
                return _refused("demo_risk_settings_missing")
            leverage, margin_mode = Decimal(config.leverage), str(config.margin_mode)
        provider = self._get_provider()
        side = EntrySide.BUY if is_long else EntrySide.SELL
        fast = self._fast_snapshot(
            plan, side=side, leverage=leverage, margin_mode=margin_mode, risk_usd=risk_usd
        )
        while True:
            if fast is not None:
                snapshot = fast.snapshot
            else:
                got = self._full_snapshot(
                    plan,
                    side=side,
                    leverage=leverage,
                    margin_mode=margin_mode,
                    prefix="Not sent: ",
                )
                if isinstance(got, ArmResult):
                    return got
                snapshot = got
            stages.mark("snapshot")
            logger.info(
                "telegram_instruction_snapshot",
                source="full" if fast is None else f"warm_{fast.book_source}_book",
                ms=stages.stages["snapshot"],
                ages=None if self._warm is None else self._warm.ages(),
            )
            final = self._final_targets(plan, entry=snapshot.price)
            request = OwnerPlanRequest(
                instruction_id=instruction_id,
                organization_id=UUID(settings.governed_blofin_demo_organization_id),
                user_id=UUID(settings.governed_blofin_demo_user_id),
                account_id=UUID(settings.governed_blofin_demo_account_id),
                side=EntrySide.BUY if is_long else EntrySide.SELL,
                stop=instruction.stop,
                targets=tuple((t.price, t.fraction) for t in final.targets),
                runner_fraction=final.runner_fraction,
                runner_lookback_bars=5,
                risk_usd=risk_usd,
                leverage=leverage,
                margin_mode=margin_mode,
                now=self._clock(),
                valid_for=timedelta(seconds=30),
            )
            semantic = build_owner_plan(request, snapshot)
            stages.mark("planned")
            if isinstance(semantic, str) and fast is not None:
                # A refusal on warm reads is checked once more on a fresh full read
                # before the owner is told (the claim's BLOCK, later, stays final).
                logger.info("telegram_fast_plan_refused_rechecking", reason=semantic)
                fast = None
                continue
            break
        if isinstance(semantic, str):
            return _refused(semantic)
        if self._past(deadline):
            return _refused("entry_deadline")
        command_id, blocked = self._claim(semantic, instruction_id, snapshot.venue_equity)
        stages.mark("claimed")
        if blocked is not None or command_id is None:
            return _refused(blocked or "execution_blocked")
        if self._past(deadline):
            # The claim itself was slow: fence it (never dispatched) and stop here.
            self._fence_unsent(command_id)
            return _refused("entry_deadline")
        # The snapshot just read is reused by the send (under 3 s, same checks):
        # one POST instead of a second full set of reads (latency route R5).
        sent = self._dispatch(command_id, semantic.revision_id, provider, snapshot)
        stages.mark("order_acknowledged")
        logger.info(
            "telegram_instruction_entry_timing",
            snapshot_source="full" if fast is None else f"warm_{fast.book_source}_book",
            sent=sent,
            **stages.stages,
        )
        if not sent:
            return ArmResult(
                state="failed",
                reason="send_not_confirmed",
                message="BloFin did not confirm the order; the bot is checking it.",
                execution_command_id=command_id,
            )
        return ArmResult(state="entered", execution_command_id=command_id, plan=final)

    def _fast_snapshot(
        self,
        plan: ArmedPlan,
        *,
        side: object,
        leverage: Decimal,
        margin_mode: str,
        risk_usd: Decimal,
    ) -> WarmSnapshot | None:
        """Warm reads + WebSocket book, or ``None`` (stale, thin or refused: full path)."""

        warm = self._warm
        if warm is None or not self._active:
            return None

        assert isinstance(side, EntrySide)
        instrument = plan.instruction.instrument
        ws_book = None
        if self._books is not None:
            try:
                ws_book = self._books(instrument)
            except Exception:
                ws_book = None
        multiplier = warm.contract_multiplier(instrument)
        distance = abs(plan.entry_reference - plan.stop)
        needed = None if multiplier is None or distance <= 0 else risk_usd / (distance * multiplier)

        def rest_book() -> BookRows:
            rows = self._client().request(
                "GET", "/api/v1/market/books", params={"instId": instrument, "size": "100"}
            )
            return rows, self._clock()

        return warm.snapshot(
            instrument=instrument,
            side=side,
            required_leverage=leverage,
            margin_mode=margin_mode,
            ws_book=ws_book,
            rest_book=rest_book,
            needed_contracts=needed,
            now=self._clock(),
        )

    def _final_targets(self, plan: ArmedPlan, *, entry: Decimal) -> ArmedPlan:
        """The message's TPs, or the next chart levels (bot ladder); one target without
        stepped exits (the provider refuses a ladder when they are off)."""

        from app.services.partial_exits.flags import BLOFIN_DEMO_VENUE, partial_exits_enabled

        instruction = plan.instruction
        updated = replace(plan, entry_reference=entry)
        if plan.targets_source == "standard":
            ladder = self._levels.ladder(
                instrument=instruction.instrument,
                is_long=instruction.side is Side.LONG,
                entry=entry,
                stop=instruction.stop,
                tp1_r=self._settings.governed_demo_ladder_tp1_r,
            )
            if ladder is not None:
                risk = abs(entry - instruction.stop)
                updated = replace(
                    updated,
                    targets=tuple(
                        PlannedTarget(price=p, fraction=f, r_multiple=abs(p - entry) / risk)
                        for p, f in ladder.targets
                    ),
                    runner_fraction=ladder.runner_fraction,
                    targets_source=ladder.source,
                )
        if not partial_exits_enabled(self._settings, BLOFIN_DEMO_VENUE) and (
            len(updated.targets) > 1 or updated.runner_fraction > 0
        ):
            last = updated.targets[-1]
            updated = replace(
                updated,
                targets=(replace(last, fraction=Decimal("1")),),
                runner_fraction=Decimal("0"),
            )
        return updated

    def _claim(
        self, semantic: object, instruction_id: UUID, equity: Decimal | None
    ) -> tuple[UUID | None, str | None]:
        from app.schemas.execution_protocol import (
            ExecutePaperPlanRequest,
            ExecutionCommandOutcome,
        )
        from app.schemas.trade_plan import AuthorizationChannel, AuthorizationDecision
        from app.services.approval_service import ApprovalService, assert_human_may_execute
        from app.services.audit_service import AuditService
        from app.services.execution_claim import ExecutionClaimHooks, PaperPlanClaimService
        from app.services.risk.settings_service import RiskSettingsService
        from app.services.safety_epoch import SafetyEpochService
        from app.telegram_trade_instructions.owner_plan import insert_owner_plan

        plan = semantic
        with self._factory() as session:
            row = insert_owner_plan(session, plan)  # type: ignore[arg-type]
            audit = AuditService(session)
            approval = ApprovalService(session, audit, clock=self._clock)
            pending = approval.create_for_plan_revision(
                revision_id=row.id,
                organization_id=row.organization_id,
                user_id=row.user_id,
                approval_reason="Owner instruction from the bound Telegram chat",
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
            epochs = SafetyEpochService(
                session, self._settings, RiskSettingsService(session, audit)
            )
            result = PaperPlanClaimService(
                session,
                self._settings,
                epochs,
                clock=self._clock,
                hooks=ExecutionClaimHooks(demo_v2_equity=equity),
            ).claim(
                ExecutePaperPlanRequest(
                    organization_id=row.organization_id,
                    user_id=row.user_id,
                    account_id=row.account_id,
                    revision_id=row.id,
                    authorization_id=authorization.authorization_id,
                    idempotency_key=f"telegram-instruction:{instruction_id}",
                )
            )
            session.commit()
        if result.outcome is not ExecutionCommandOutcome.ALLOW:
            return None, result.blocked_reason_code or "execution_blocked"
        return result.command_id, None

    def _dispatch(
        self,
        command_id: UUID,
        revision_id: UUID,
        provider: GovernedBloFinDemoProvider,
        snapshot: DemoVenueSnapshot | None = None,
    ) -> bool:
        from app.db.models import TradePlanRevision as PlanRow
        from app.schemas.execution_protocol import VenueSubmitEffectState
        from app.services.audit_service import AuditService
        from app.services.mappers.trade_plan_mapper import trade_plan_revision_to_schema
        from app.services.risk.settings_service import RiskSettingsService
        from app.services.safety_epoch import SafetyEpochService
        from app.services.venue_submit_dispatcher import VenueSubmitDispatcher

        with self._factory() as session:
            row = session.get(PlanRow, revision_id)
            assert row is not None
            plan = trade_plan_revision_to_schema(row)
            audit = AuditService(session)
            epochs = SafetyEpochService(
                session, self._settings, RiskSettingsService(session, audit)
            )
            dispatcher = VenueSubmitDispatcher(session, epochs, clock=self._clock)
            owner = f"telegram:{command_id}"
            effect = dispatcher.lease_effect(command_id=command_id, owner=owner)
            fence = int(effect.fencing_token)
            effect = dispatcher.authorize_dispatch(
                command_id=command_id, owner=owner, fencing_token=fence
            )
            if effect.state is not VenueSubmitEffectState.DISPATCH_AUTHORIZED:
                session.commit()
                return False
            effect = dispatcher.attempt_governed_demo_send(
                command_id=command_id,
                owner=owner,
                fencing_token=fence,
                provider=provider,
                settings=self._settings,
                plan=plan,
                venue_snapshot=snapshot,
            )
            session.commit()
            return (
                effect.state is VenueSubmitEffectState.SEND_ATTEMPTED
                and effect.reconciliation_disposition != "REJECTED"
            )

    # ------------------------------------------------------------ leverage

    def _full_snapshot(
        self,
        plan: ArmedPlan,
        *,
        side: object,
        leverage: Decimal,
        margin_mode: str,
        prefix: str = "",
    ) -> DemoVenueSnapshot | ArmResult:
        """One full governed read set, or the owner-facing refusal.

        A coin never traded keeps BloFin's default leverage, which the governed read
        refuses (it requires the owner's configured leverage). On exactly that
        refusal the configured leverage is written through the approved demo-only
        path (``apply_configured_leverage``: flat instrument, exact read-back,
        kill-switch re-check, audit) and the reads run once more. Nothing else is
        ever written, and an open position is never touched.
        """

        from app.providers.exchange.demo_preflight import failure_diagnostics, preflight_message

        coin = plan.instruction.coin
        provider = self._get_provider()
        assert isinstance(side, EntrySide)

        def read() -> DemoVenueSnapshot:
            return provider.snapshot(
                symbol=f"{coin}USDT",
                now=self._clock(),
                side=side,
                required_leverage=leverage,
                margin_mode=margin_mode,
            )

        def refused(exc: Exception) -> ArmResult:
            diagnostics = failure_diagnostics(exc, stage="snapshot")
            return ArmResult(
                state="refused",
                reason="demo_preflight_refused",
                message=f"{prefix}{preflight_message(diagnostics)}",
            )

        try:
            return read()
        except Exception as exc:
            reason = failure_diagnostics(exc, stage="snapshot").get("reason_code")
            if reason not in _LEVERAGE_FIXABLE:
                return refused(exc)
            blocked = self._apply_leverage(coin, leverage, margin_mode)
            if blocked is not None:
                return ArmResult(
                    state="refused",
                    reason="leverage_not_set",
                    message=f"{prefix}{blocked}",
                )
        try:
            return read()
        except Exception as exc:
            return refused(exc)

    def _apply_leverage(self, coin: str, leverage: Decimal, margin_mode: str) -> str | None:
        """Set the configured leverage on a flat instrument. ``None`` once it is set and read
        back, else the owner message saying why it was not."""

        from app.providers.exchange.demo_preflight import failure_diagnostics
        from app.services.autonomous_trading import kill_switch_refusal
        from app.services.governed_blofin_demo import (
            _journal_leverage_write,
            demo_leverage_write_allowed,
        )

        setting = f"{leverage.to_integral_value()}x {margin_mode}"
        if not demo_leverage_write_allowed(self._settings):
            return (
                f"{coin} is on a different leverage on BloFin and the bot may not change it "
                f"here. Set {coin} to {setting} on BloFin demo, or match the bot's leverage "
                "setting, then send it again."
            )
        organization_id = UUID(self._settings.governed_blofin_demo_organization_id)
        user_id = UUID(self._settings.governed_blofin_demo_user_id)
        with self._factory() as session:
            try:
                killed = kill_switch_refusal(
                    self._settings, session, organization_id, observed=False
                )
            except Exception:
                killed = "kill_switch_unverified"
            if killed is not None:
                return f"{refusal_words('safety_epoch_blocking')}, so leverage was not changed."
        try:
            applied = self._get_provider().apply_configured_leverage(
                symbol=f"{coin}USDT", leverage=leverage, margin_mode=margin_mode
            )
        except Exception as exc:
            code = failure_diagnostics(exc, stage="leverage_write").get("reason_code")
            logger.warning("telegram_instruction_leverage_not_set", reason=code)
            if code in {"account_not_flat", "pending_orders_present"}:
                # The flat check is account-wide: the open trade may be on another coin, so
                # name the coin(s) that actually have one (never the coin being armed).
                if code == "account_not_flat":
                    held = self._open_trade_coins(organization_id)
                    open_words = (
                        f"an open {' and '.join(held)} position"
                        if held
                        else "an open position on another market"
                    )
                else:
                    open_words = "an order pending"
                return (
                    f"you have {open_words} on BloFin, and I never change leverage under an "
                    f"open trade. Close it first, or set {coin} to {setting} on BloFin "
                    "yourself, then send it again."
                )
            return (
                f"I could not set {coin} to {setting} on BloFin ({code or 'unknown'!s}). "
                "Nothing was sent."
            )
        with self._factory() as session:
            _journal_leverage_write(
                session, organization_id=organization_id, user_id=user_id, applied=applied
            )
        logger.info("telegram_instruction_leverage_set", coin=coin, setting=setting)
        return None

    def _open_trade_coins(self, organization_id: UUID) -> list[str]:
        """Coins with an open journal trade on the governed demo account (read-only; an
        unreadable book gives none, and the caller then words it without a coin)."""

        from sqlalchemy import select

        from app.db.models import ExecutionCommand, JournalTrade
        from app.schemas.common import JournalTradeStatus

        try:
            demo_account = UUID(self._settings.governed_blofin_demo_account_id)
            with self._factory() as session:
                symbols = session.scalars(
                    select(JournalTrade.symbol)
                    .join(
                        ExecutionCommand, ExecutionCommand.id == JournalTrade.execution_lifecycle_id
                    )
                    .where(
                        JournalTrade.organization_id == organization_id,
                        JournalTrade.status == JournalTradeStatus.OPEN,
                        ExecutionCommand.organization_id == organization_id,
                        ExecutionCommand.account_id == demo_account,
                    )
                    .limit(12)
                ).all()
        except Exception:
            return []
        coins = {s.split("-")[0].split("/")[0].removesuffix("USDT") for s in symbols}
        return sorted(coin for coin in coins if coin)

    # ------------------------------------------------------------ helpers

    def _past(self, deadline: datetime | None) -> bool:
        return deadline is not None and self._clock() > deadline

    def _get_provider(self) -> GovernedBloFinDemoProvider:
        if self._provider is None:
            self._provider = self._provider_factory()
        return self._provider

    def _client(self) -> BloFinClient:
        return self._get_provider()._client

    def _equity_value(self) -> Decimal | None:
        now = self._monotonic()
        cached = self._equity
        if cached is not None and now - cached[0] < _EQUITY_TTL_SECONDS:
            return cached[1]
        try:
            equity = self._get_provider().read_demo_equity()
        except Exception:
            return None
        if not isinstance(equity, Decimal):
            return None
        self._equity = (now, equity)
        return equity

    def _levels_prewarm(self, instrument: str) -> None:
        try:
            self._levels.prewarm(instrument)
        except Exception:
            logger.info("telegram_instruction_levels_unavailable", instrument=instrument)


def _execution_refusal(settings: Settings) -> str | None:
    from app.telegram_trade_instructions.composition import execution_refusal

    return execution_refusal(settings)


def _refused(code: str) -> ArmResult:
    return ArmResult(state="refused", reason=code, message=f"Not sent: {refusal_words(code)}.")


def _not_armed(code: str) -> ArmResult:
    """A venue trigger refused at arming: nothing rests on BloFin and nothing is claimed."""

    return ArmResult(state="refused", reason=code, message=f"{refusal_words(code)}.")


def governed_demo_provider_factory(
    settings: Settings,
) -> Callable[[], GovernedBloFinDemoProvider]:
    """The same provider the governed loop builds (demo host asserted by the client)."""

    def build() -> GovernedBloFinDemoProvider:
        from app.providers.exchange.factory import build_blofin_client
        from app.services.demo_data_mode import demo_data_mode_enabled
        from app.services.partial_exits.flags import BLOFIN_DEMO_VENUE, partial_exits_enabled

        provider = GovernedBloFinDemoProvider(
            build_blofin_client(settings, keep_alive=True),
            partial_exits=partial_exits_enabled(settings, BLOFIN_DEMO_VENUE),
        )
        provider.flat_per_instrument = demo_data_mode_enabled(settings)
        return provider

    return build

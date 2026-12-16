"""Handle trade instructions from the bound owner chat. No confirmation step.

``TelegramPaperActivation`` has already checked the update comes from the bound
recipient chat. Order of work for one message: parse just enough to know the
message is ours, claim the update in the replay ledger (a replay stops here, before
any model call or reply), insert the instruction row under the reserved id, validate,
size, arm through the executor, reply. Every stage is timed. Without an executor
nothing is armed and the reply says so.

The executor is the only path to the venue and runs the existing governed
BloFin DEMO claim (kill switch, epoch, risk caps, daily loss, one entry per
coin); this module never sends an order itself.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID

import httpx
import structlog

from app.core.config import Settings
from app.core.prompt_registry import PromptRecord
from app.db.telegram_trade_instructions import (
    OPEN_STATES,
    STATE_ANSWERED,
    STATE_ARMED,
    STATE_CANCELLED,
    STATE_ENTERED,
    STATE_EXPIRED,
    STATE_FAILED,
    STATE_REFUSED,
    STATE_TRIGGERED,
)
from app.telegram_trade_instructions import messages
from app.telegram_trade_instructions.contracts import (
    CancelCommand,
    ListCommand,
    NeedsInput,
    NotAnInstruction,
    ParseOutcome,
    RiskSpec,
    TradeInstruction,
)
from app.telegram_trade_instructions.llm_fallback import LlmInstructionReader, imperative
from app.telegram_trade_instructions.parser import claims, message_sides, parse
from app.telegram_trade_instructions.rehydrate import NotResumableError, armed_plan_from_row
from app.telegram_trade_instructions.replay import (
    InMemoryReplayLedger,
    ReplayClaim,
    ReplayLedger,
)
from app.telegram_trade_instructions.store import ArmedRow, InstructionStore
from app.telegram_trade_instructions.validation import (
    ArmedPlan,
    InstructionLimits,
    MarketReference,
    Refusal,
    validate,
)

if TYPE_CHECKING:
    from app.telegram_activation.order_gate import OrderCheck
    from app.telegram_conversation.trade_refs import TradeRef
    from app.telegram_trade_instructions.alert_hook import AlertHook

logger = structlog.get_logger(__name__)


class ConversationHandler(Protocol):
    """The conversational router (``app.telegram_conversation``); owns every owner message."""

    def handle_message(
        self,
        *,
        update_id: int,
        message_id: str | None,
        text: str,
        received_monotonic: float | None = None,
        sent_at_epoch: int | None = None,
        order_check: OrderCheck | None = None,
    ) -> bool: ...


class StageClock:
    """Milliseconds since the update was received, per stage."""

    def __init__(
        self, started: float | None = None, *, clock: Callable[[], float] = time.monotonic
    ):
        self._clock = clock
        self._start = clock() if started is None else started
        self.stages: dict[str, int] = {}

    def mark(self, stage: str) -> int:
        elapsed = round((self._clock() - self._start) * 1000)
        self.stages[stage] = elapsed
        return elapsed


@dataclass(frozen=True, slots=True)
class ArmResult:
    """What the executor did: ``armed``, ``entered``, ``refused``, ``failed``, or ``skipped``
    (a watched level whose conditions ended it before any trigger)."""

    state: str
    reason: str | None = None
    message: str | None = None
    venue_algo_id: str | None = None
    execution_command_id: UUID | None = None
    # ``venue`` (rests on BloFin as a trigger) or ``watch`` (the bot's feed); levels only.
    route: str | None = None
    # The plan as finally sent or watched (structure take-profits, guards), when it
    # differs from the validated one; the reply shows this one.
    plan: ArmedPlan | None = None
    # A "now" entry gated on exchange data: the values it was entered on.
    data_note: str | None = None


class InstructionExecutor(Protocol):
    """The governed BloFin DEMO path (phase 1b/1c). Refuses anything but the demo host."""

    def reference(self, instrument: str) -> MarketReference: ...

    def risk_budget(self, risk: RiskSpec) -> Decimal | Refusal: ...

    def arm(
        self, plan: ArmedPlan, *, instruction_id: UUID, risk_usd: Decimal, stages: StageClock
    ) -> ArmResult: ...

    def cancel(self, view: messages.InstructionView) -> bool:
        """True once nothing rests on the venue for this instruction (read back)."""
        ...


class CoinCatalog(Protocol):
    """BloFin's live USDT perpetuals (``coin_catalog.BloFinCoinCatalog``)."""

    def coins(self) -> frozenset[str]: ...

    def coins_for(
        self, text: str, configured: frozenset[str], lowercase_ok: frozenset[str] = ...
    ) -> frozenset[str]: ...


class Replier(Protocol):
    def send(self, *, text: str, keyboard: dict[str, object] | None = None) -> bool: ...

    def answer_callback(self, *, callback_query_id: str, text: str) -> None: ...

    def edit(self, *, message_id: str, text: str) -> None: ...


@dataclass(frozen=True, slots=True)
class InstructionRecipient:
    organization_id: UUID
    user_id: UUID
    bot_id: str
    chat_id: str


@dataclass(slots=True)
class _Reply:
    text: str
    keyboard: dict[str, object] | None = None
    fields: dict[str, object] = field(default_factory=dict)


# A row still ``triggered`` this long after its trigger had its entry interrupted.
TRIGGER_RECOVERY_SECONDS = 120
_RECOVERY_SCAN_LIMIT = 200

_CANCELLED = "cancelled"
_TOO_LATE = "too_late"
_VENUE_FAILED = "venue_failed"


class TradeInstructionInbound:
    def __init__(
        self,
        *,
        settings: Settings,
        store: InstructionStore,
        replier: Replier,
        recipient: InstructionRecipient,
        executor: InstructionExecutor | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        llm: LlmInstructionReader | None = None,
        alerts: AlertHook | None = None,
        catalog: CoinCatalog | None = None,
        ledger: ReplayLedger | None = None,
        released_at: Callable[[], datetime | None] | None = None,
    ) -> None:
        self._settings = settings
        # Latest kill switch release (audit TG4-01): a level order armed before it never
        # triggers and is cancelled. Raises when unreadable (nothing triggers then).
        self._released_at = released_at
        # One replay ledger for both message paths (composition passes the durable one).
        self._ledger: ReplayLedger = ledger if ledger is not None else InMemoryReplayLedger(clock)
        # Market alerts (notify only); their own module, rows of kind ``alert``.
        self._alerts = alerts
        self._store = store
        self._replier = replier
        self._recipient = recipient
        self._executor = executor
        self._clock = clock
        self._llm = llm
        self._catalog = catalog
        self._conversation: ConversationHandler | None = None
        # Owner control and strategy handlers the conversation's intents call (the
        # controller keeps its own exact-command routing to the same objects).
        self._control: Any = None
        self._strategy: Any = None
        self._trade_control: Any = None

    def attach_control(
        self, *, control: Any = None, strategy: Any = None, trade_control: Any = None
    ) -> None:
        """The watchlist/status handler and the strategy-control hook (for brain intents)."""

        self._control = control
        self._strategy = strategy
        self._trade_control = trade_control

    @property
    def control(self) -> Any:
        return self._control

    @property
    def trade_control(self) -> Any:
        return self._trade_control

    @property
    def strategy(self) -> Any:
        return self._strategy

    @property
    def alerts(self) -> AlertHook | None:
        return self._alerts

    @property
    def settings(self) -> Settings:
        return self._settings

    def attach_conversation(self, conversation: ConversationHandler | None) -> None:
        """Route every owner message through the conversational brain (flag on)."""

        self._conversation = conversation

    @property
    def conversation_enabled(self) -> bool:
        return self._conversation is not None

    @property
    def executor(self) -> InstructionExecutor | None:
        return self._executor

    @property
    def store(self) -> InstructionStore:
        return self._store

    @property
    def recipient(self) -> InstructionRecipient:
        return self._recipient

    @property
    def ledger(self) -> ReplayLedger:
        return self._ledger

    def claim_update(self, update_id: int) -> ReplayClaim | None:
        """Claim this owner update before any effect; None for a replay."""

        recipient = self._recipient
        return self._ledger.claim(
            bot_id=recipient.bot_id, chat_id=recipient.chat_id, update_id=update_id
        )

    def send_text(self, text: str, keyboard: dict[str, object] | None = None) -> None:
        """A reply in the owner chat (the conversational router's answers), with an
        optional inline keyboard (an Undo button)."""

        self._replier.send(text=text, keyboard=keyboard)

    def price_hint(self, coin: str) -> Decimal | None:
        return self._price_hint(coin)

    @property
    def limits(self) -> InstructionLimits:
        return InstructionLimits(
            max_distance_percent=self._settings.telegram_trade_max_distance_percent,
            max_stop_percent=self._settings.telegram_trade_max_stop_percent,
            max_expiry=timedelta(hours=self._settings.telegram_trade_max_expiry_hours),
        )

    @property
    def coins(self) -> frozenset[str]:
        """The bot's own list (``TELEGRAM_TRADE_COINS``)."""

        return frozenset(coin.upper() for coin in self._settings.telegram_trade_coins)

    def coins_for(self, text: str) -> frozenset[str]:
        """The coins this message may name: the bot's list, plus every live BloFin USDT
        perpetual when ``TELEGRAM_TRADE_ANY_COIN_ENABLED`` (A1). An unreadable catalog
        adds nothing."""

        if self._catalog is None or not self._settings.telegram_trade_any_coin_enabled:
            return self.coins
        try:
            lowercase = frozenset(self._settings.telegram_trade_lowercase_coins)
            return self._catalog.coins_for(text, self.coins, lowercase)
        except Exception:
            logger.warning("telegram_coin_catalog_failed", exc_info=True)
            return self.coins

    def _price_hint(self, coin: str) -> Decimal | None:
        """A cached price (no venue call) to read ``185,190`` vs ``98,500``."""

        cached = getattr(self._executor, "cached_price", None)
        if not callable(cached):
            return None
        try:
            value = cached(f"{coin}-USDT")
        except Exception:
            return None
        return value if isinstance(value, Decimal) else None

    def claims_message(self, text: str) -> bool:
        if self._conversation is not None:
            return bool(text.strip())  # the owner chat is a conversation, not a grammar
        if self._alerts is not None and self._alerts.claims(text):
            return True
        if not self._settings.telegram_trade_instructions_enabled:
            # Alerts only: of the trade grammar, just list / cancel.
            return (
                self._alerts is not None
                and claims(text, self.coins_for(text))
                and not message_sides(text)
            )
        return claims(text, self.coins_for(text))

    @staticmethod
    def is_instruction_callback(data: str | None) -> bool:
        from app.telegram_trade_instructions.alerts import CALLBACK_PREFIX as ALERT_PREFIX

        return bool(data) and str(data).startswith((messages.CALLBACK_PREFIX, ALERT_PREFIX))

    def handle_message(
        self,
        *,
        update_id: int,
        message_id: str | None,
        text: str,
        received_monotonic: float | None = None,
        sent_at_epoch: int | None = None,
        order_check: OrderCheck | None = None,
    ) -> bool:
        """True when this handler owns the message (including a replay).

        ``sent_at_epoch`` is Telegram's ``message.date`` (whole seconds): the
        send-to-receive lag is recorded with one-second resolution. ``order_check`` is
        the controller's freshness verdict (audit TG4-01/04) for the conversation; without
        it the controller has already refused a stale or forwarded order.
        """

        if self._conversation is not None:
            return self._conversation.handle_message(
                update_id=update_id,
                message_id=message_id,
                text=text,
                received_monotonic=received_monotonic,
                sent_at_epoch=sent_at_epoch,
                order_check=order_check,
            )
        stages = StageClock(received_monotonic)
        alert = None if self._alerts is None else self._alerts.read(text)
        coins = self.coins_for(text)
        outcome = alert if alert is not None else parse(text, coins, price_of=self._price_hint)
        stages.mark("parsed")
        if isinstance(outcome, NotAnInstruction):
            return False
        if sent_at_epoch is not None:
            lag = self._clock().timestamp() - sent_at_epoch
            stages.stages["telegram_to_received"] = max(0, round(lag * 1000))
        llm_read = None
        wants_llm = (
            isinstance(outcome, NeedsInput)
            and outcome.missing == "unreadable"
            and self._llm is not None
        )
        if wants_llm and not imperative(text, coins):
            # A question or a thought about a trade: the chat agent answers it.
            return False
        claim = self.claim_update(update_id)
        if claim is None:
            logger.info("telegram_instruction_replayed", update_id=update_id)
            return True  # ours, already handled: no model call, no reply
        if wants_llm:
            assert self._llm is not None
            llm_read = self._llm.read(text, coins=coins)
            outcome = llm_read.outcome
            stages.mark("llm")
        return self._execute(
            outcome,  # type: ignore[arg-type]  # alert outcomes are handled in _execute_reply
            claim=claim,
            update_id=update_id,
            message_id=message_id,
            text=text,
            stages=stages,
            llm_prompt=None if llm_read is None else llm_read.prompt,
        )

    def run_outcome(
        self,
        outcome: ParseOutcome,
        *,
        update_id: int,
        message_id: str | None,
        text: str,
        stages: StageClock,
        parser: str = "grammar",
        prompt: PromptRecord | None = None,
        note: str | None = None,
        claim: ReplayClaim,
        refs: list[TradeRef] | None = None,
    ) -> str | None:
        """Run an already-read outcome through the same validators and executor as a typed
        instruction (the conversational router calls this; it never builds a command from
        model text). ``claim`` is the router's replay-ledger claim for this update. Sends
        the reply and returns its text, or None if the instruction already exists.
        The trades the reply is about are appended to ``refs`` (server ids only)."""

        return self._execute_reply(
            outcome,
            claim=claim,
            refs=refs,
            update_id=update_id,
            message_id=message_id,
            text=text,
            stages=stages,
            llm_prompt=prompt,
            parser=parser,
            note=note,
        )

    def _execute(
        self,
        outcome: ParseOutcome,
        *,
        claim: ReplayClaim,
        update_id: int,
        message_id: str | None,
        text: str,
        stages: StageClock,
        llm_prompt: PromptRecord | None,
    ) -> bool:
        self._execute_reply(
            outcome,
            claim=claim,
            refs=None,
            update_id=update_id,
            message_id=message_id,
            text=text,
            stages=stages,
            llm_prompt=llm_prompt,
            parser="grammar" if llm_prompt is None else "llm",
            note=None,
        )
        return True

    def _execute_reply(
        self,
        outcome: ParseOutcome,
        *,
        claim: ReplayClaim,
        refs: list[TradeRef] | None,
        update_id: int,
        message_id: str | None,
        text: str,
        stages: StageClock,
        llm_prompt: PromptRecord | None,
        parser: str,
        note: str | None,
    ) -> str | None:
        from app.telegram_conversation.trade_refs import instruction

        recipient = self._recipient
        if (claim.bot_id, claim.chat_id, claim.update_id) != (
            recipient.bot_id,
            recipient.chat_id,
            update_id,
        ):
            raise ValueError("replay claim does not belong to this update")
        instruction_id = self._store.claim_update(
            instruction_id=claim.instruction_id,
            organization_id=recipient.organization_id,
            user_id=recipient.user_id,
            bot_id=recipient.bot_id,
            update_id=update_id,
            message_id=message_id,
            received_at=self._clock(),
            raw_text=text,
            parser=parser,
        )
        if instruction_id is None:
            logger.info("telegram_instruction_replayed", update_id=update_id)
            return None
        about: list[TradeRef] = []
        if llm_prompt is not None:
            # Prompt provenance: the exact system prompt the model was given.
            self._store.record(
                instruction_id,
                prompt_id=llm_prompt.id,
                prompt_version=str(llm_prompt.version),
                prompt_sha256=llm_prompt.sha256,
            )
        if self._alerts is not None and self._alerts.handles(outcome):
            reply = _Reply(*self._alerts.answer(instruction_id, outcome))  # type: ignore[arg-type]
        elif isinstance(outcome, ListCommand):
            reply = self._list(about)
            self._store.record(instruction_id, outcome="list", state=STATE_ANSWERED)
        elif isinstance(outcome, CancelCommand):
            reply = self._cancel_command(outcome, about)
            self._store.record(
                instruction_id, outcome="cancel", state=STATE_ANSWERED, coin=outcome.coin
            )
        elif isinstance(outcome, NeedsInput):
            reply = _Reply(messages.format_needs_input(outcome))
            self._store.record(
                instruction_id,
                outcome="needs_input",
                state=STATE_REFUSED,
                reason=f"needs_{outcome.missing}"[:80],
            )
        elif isinstance(outcome, TradeInstruction):
            reply = self._instruction(instruction_id, outcome, stages)
        else:  # the LLM fallback never turns a claimed message back into chat
            reply = _Reply(messages.format_needs_input(NeedsInput("unreadable")))
            self._store.record(
                instruction_id,
                outcome="needs_input",
                state=STATE_REFUSED,
                reason="needs_unreadable",
            )
        if not isinstance(outcome, ListCommand | CancelCommand):
            about.append(instruction(instruction_id))  # this update's own row
        if refs is not None:
            refs.extend(about)
        if note:
            reply.text = f"{note}\n{reply.text}"
        self._replier.send(text=reply.text, keyboard=reply.keyboard)
        stages.mark("replied")
        self._store.add_latency(instruction_id, stages.stages)
        logger.info("telegram_instruction_latency", **stages.stages)
        return reply.text

    def handle_callback(self, *, message_id: str | None, callback_query_id: str, data: str) -> None:
        if self._alerts is not None and self._alerts.is_callback(data):
            self._alerts.handle_callback(
                message_id=message_id, callback_query_id=callback_query_id, data=data
            )
            return
        instruction_id = messages.parse_cancel_callback(data)
        view = (
            None
            if instruction_id is None
            else self._store.view(instruction_id, organization_id=self._recipient.organization_id)
        )
        if view is None:
            self._replier.answer_callback(callback_query_id=callback_query_id, text="Not found.")
            return
        if view.state not in OPEN_STATES:
            self._replier.answer_callback(
                callback_query_id=callback_query_id, text=f"Already {view.state}."
            )
            return
        outcome = self._cancel_one(view)
        if outcome == _VENUE_FAILED:
            self._replier.answer_callback(
                callback_query_id=callback_query_id,
                text="Could not cancel on BloFin. Try again.",
            )
            return
        if outcome == _TOO_LATE:
            self._replier.answer_callback(
                callback_query_id=callback_query_id, text="Too late: it already triggered."
            )
            self._replier.send(text=messages.format_too_late([view]))
            return
        self._replier.answer_callback(callback_query_id=callback_query_id, text="Cancelled.")
        if message_id:
            self._replier.edit(message_id=message_id, text=messages.format_cancelled([view]))

    def try_trigger(self, instruction_id: UUID) -> bool:
        """Compare-and-set armed -> triggered before an entry; False when cancelled,
        expired or already triggered meanwhile (the entry must then not be sent)."""

        now = self._clock()
        guard: dict[str, datetime] = {}
        if self._released_at is not None:
            try:
                released = self._released_at()
            except Exception:
                logger.warning("telegram_instruction_release_unreadable")
                return False
            if released is not None:
                guard["received_after"] = released  # armed before the release: no entry
        return self._store.transition(
            instruction_id,
            organization_id=self._recipient.organization_id,
            from_states=(STATE_ARMED,),
            to_state=STATE_TRIGGERED,
            at=now,
            reason="triggered",
            unexpired_at=now,
            **guard,
        )

    def set_active(self, active: bool) -> None:
        """Start or stop the executor's feed and watches (Telegram runtime, lease)."""

        method = getattr(self._executor, "activate" if active else "deactivate", None)
        if callable(method):
            method()
        if self._alerts is not None:
            self._alerts.set_active(active)
        if active and self._catalog is not None and self._settings.telegram_trade_any_coin_enabled:
            # Warm the coin list before the first message (activation may wait; the update
            # loop never does).
            refresh = getattr(self._catalog, "refresh", None)
            if callable(refresh):
                refresh()
            else:
                self._catalog.coins()

    def recover_triggered(self) -> int:
        """Resolve rows left ``triggered`` for over ``TRIGGER_RECOVERY_SECONDS``: adopt an
        order that went out, or mark the row failed and say nothing was sent."""

        recover = getattr(self._executor, "recover_trigger", None)
        if not callable(recover):
            return 0
        now = self._clock()
        before = now - timedelta(seconds=TRIGGER_RECOVERY_SECONDS)
        organization_id = self._recipient.organization_id
        resolved = 0
        for instruction_id in self._stale_triggered(before):
            try:
                outcome, command_id = recover(instruction_id)
            except Exception:
                logger.warning("telegram_instruction_recover_failed", exc_info=True)
                continue
            if outcome == "pending":
                continue
            view = self._store.view(instruction_id, organization_id=organization_id)
            entered = outcome == "entered"
            moved = self._store.transition(
                instruction_id,
                organization_id=organization_id,
                from_states=(STATE_TRIGGERED,),
                to_state=STATE_ENTERED if entered else STATE_FAILED,
                at=now,
                reason="recovered_entered" if entered else "entry_interrupted",
                finished=not entered,
            )
            if not moved:
                continue
            resolved += 1
            if entered:
                self._store.record(instruction_id, execution_command_id=command_id)
            if view is not None:
                summary = messages.summary(view)
                self._replier.send(
                    text=(
                        f"✅ Entered: {summary}\nThe bot restarted during the entry; the "
                        "order had gone out and is managed like any bot trade."
                    )
                    if entered
                    else (
                        f"Not sent: {summary}\nThe bot restarted before the order went out. "
                        "Nothing was sent; send it again if you still want it."
                    )
                )
        return resolved

    def _stale_triggered(self, before: datetime) -> list[UUID]:
        """Every stale triggered row, oldest first, read page by page (bounded)."""

        found: list[UUID] = []
        after: tuple[datetime, UUID] | None = None
        while len(found) < _RECOVERY_SCAN_LIMIT:
            page = self._store.stale_triggered(
                self._recipient.organization_id, before=before, after=after, limit=20
            )
            found.extend(identity for identity, _ in page)
            if len(page) < 20:
                break
            after = (page[-1][1], page[-1][0])
        return found

    def ensure_watching(self) -> int:
        """Resume watching armed, unexpired level instructions this process is not watching
        (after a restart or when this replica takes the lease). One that cannot be watched
        is marked failed (``watch_lost``) and the owner is told. Returns how many resumed."""

        if not self._drop_armed_before_release():
            return 0  # the release could not be read: resume nothing this cycle
        executor = self._executor
        resume = getattr(executor, "resume", None)
        watching = getattr(executor, "watching", None)
        now = self._clock()
        resumed = 0 if self._alerts is None else self._alerts.ensure_watching()
        for row in self._store.armed_rows(self._recipient.organization_id, now=now):
            if row.on_venue:
                continue  # rests on BloFin (reconcile_venue_triggers); never watched
            if callable(watching) and watching(row.instruction_id):
                continue
            if self._resume(row, resume, now=now):
                resumed += 1
                continue
            view = self._store.view(
                row.instruction_id, organization_id=self._recipient.organization_id
            )
            if self._store.transition(
                row.instruction_id,
                organization_id=self._recipient.organization_id,
                from_states=(STATE_ARMED,),
                to_state=STATE_FAILED,
                at=now,
                reason="watch_lost",
                finished=True,
            ):
                logger.warning("telegram_instruction_watch_lost")
                if view is not None:
                    self._replier.send(text=messages.format_watch_lost(view))
        return resumed

    def _drop_armed_before_release(self) -> bool:
        """Cancel armed level orders received before the latest kill switch release (they
        are never resumed; the owner is told). False when the release is unreadable."""

        if self._released_at is None:
            return True
        try:
            released = self._released_at()
        except Exception:
            logger.warning("telegram_instruction_release_unreadable")
            return False
        if released is None:
            return True
        organization_id = self._recipient.organization_id
        for row in self._store.armed_rows(organization_id, now=self._clock()):
            stamp = row.received_at or row.armed_at
            if stamp is not None and stamp > released:
                continue
            view = self._store.view(row.instruction_id, organization_id=organization_id)
            if view is None:
                continue
            if row.on_venue:
                self._venue_cancel(view, reason="kill_switch_released")
            elif self._store.transition(
                row.instruction_id,
                organization_id=organization_id,
                from_states=(STATE_ARMED,),
                to_state=STATE_CANCELLED,
                at=self._clock(),
                reason="kill_switch_released",
                finished=True,
            ):
                logger.info("telegram_instruction_dropped_after_kill_switch")
                self._replier.send(text=messages.format_released_cancel(view))
        return True

    def _resume(self, row: ArmedRow, resume: object, *, now: datetime) -> bool:
        if not callable(resume) or not self._settings.telegram_trade_instructions_enabled:
            return False
        if row.risk_usd is None:
            return False
        try:
            plan = armed_plan_from_row(
                parsed=row.parsed,
                plan=row.plan,
                trigger_direction=row.trigger_direction,
                expires_at=row.expires_at,
            )
        except NotResumableError:
            return False
        try:
            return bool(
                resume(
                    plan,
                    instruction_id=row.instruction_id,
                    risk_usd=Decimal(row.risk_usd),
                    armed_at=row.armed_at or now,
                )
            )
        except Exception:
            logger.warning("telegram_instruction_resume_failed", exc_info=True)
            return False

    def sweep_expired(self) -> int:
        """Expire open instructions past their expiry. Returns how many expired."""

        now = self._clock()
        expired = 0 if self._alerts is None else self._alerts.sweep_expired()
        for instruction_id, organization_id in self._store.due_expired(now=now):
            if organization_id != self._recipient.organization_id:
                continue
            view = self._store.view(instruction_id, organization_id=organization_id)
            if view is None:
                continue
            if view.route == "venue":
                if self._venue_cancel(view, reason="expired") != _CANCELLED:
                    continue  # filled first (adopted) or not proven yet (next cycle)
                expired += 1
                continue
            data = self._data_note(instruction_id)  # read before the watch is dropped
            if not self._venue_clear(view):
                continue
            # Armed only: a trigger that won the race keeps its entry.
            if self._store.transition(
                instruction_id,
                organization_id=organization_id,
                from_states=(STATE_ARMED,),
                to_state=STATE_EXPIRED,
                at=now,
                reason="expired",
                finished=True,
            ):
                expired += 1
                last = f"\nLast exchange-data check:\n{data}" if data else ""
                self._replier.send(text=messages.format_expired(view) + last)
        return expired

    def _list(self, about: list[TradeRef]) -> _Reply:
        from app.telegram_conversation.trade_refs import instruction

        views = self._store.open_views(self._recipient.organization_id)
        about.extend(instruction(view.instruction_id) for view in views)
        alerts = [] if self._alerts is None else self._alerts.list_lines()
        if not alerts:
            return _Reply(messages.format_list(views))
        head = messages.format_list(views) + "\n" if views else ""
        return _Reply(head + "Alerts:\n" + "\n".join(alerts))

    def _cancel_command(self, command: CancelCommand, about: list[TradeRef]) -> _Reply:
        from app.telegram_conversation.trade_refs import instruction

        alerts_text = ""
        if self._alerts is not None and command.scope != "trades":
            alerts_text = self._alerts.cancel(command.coin)
        if command.scope == "alerts":
            return _Reply(alerts_text or "No open alerts to cancel.")
        views = self._store.open_views(self._recipient.organization_id, coin=command.coin)
        about.extend(instruction(view.instruction_id) for view in views)
        outcomes = [(view, self._cancel_one(view)) for view in views]
        cancelled = [view for view, outcome in outcomes if outcome == _CANCELLED]
        too_late = [view for view, outcome in outcomes if outcome == _TOO_LATE]
        text = messages.format_cancelled(cancelled) if cancelled or not too_late else ""
        if too_late:
            text = (text + "\n" if text else "") + messages.format_too_late(too_late)
        if any(outcome == _VENUE_FAILED for _, outcome in outcomes):
            text += "\nSome could not be cancelled on BloFin. Try again."
        if alerts_text:
            text = alerts_text if not outcomes else f"{text}\n{alerts_text}"
        return _Reply(text)

    def _cancel_one(self, view: messages.InstructionView) -> str:
        """Cancel from armed only. A trigger that won the race is reported, not undone."""

        if view.state != STATE_ARMED:
            return _TOO_LATE
        if view.route == "venue":
            return self._venue_cancel(view, reason="owner_cancelled", tell=False)
        if not self._venue_clear(view):
            return _VENUE_FAILED
        moved = self._store.transition(
            view.instruction_id,
            organization_id=self._recipient.organization_id,
            from_states=(STATE_ARMED,),
            to_state=STATE_CANCELLED,
            at=self._clock(),
            reason="owner_cancelled",
            finished=True,
        )
        return _CANCELLED if moved else _TOO_LATE

    def _venue_clear(self, view: messages.InstructionView) -> bool:
        if self._executor is None:
            return True
        try:
            return self._executor.cancel(view)
        except Exception:
            logger.warning("telegram_instruction_cancel_failed", exc_info=True)
            return False

    def _instruction(
        self, instruction_id: UUID, instruction: TradeInstruction, stages: StageClock
    ) -> _Reply:
        base: dict[str, object] = {
            "outcome": "instruction",
            "parsed": instruction.to_payload(),
            "coin": instruction.coin,
            "side": instruction.side.value,
            "kind": instruction.kind.value,
            "level": instruction.level,
            "stop": instruction.stop,
        }
        executor = self._executor
        if executor is None or not self._settings.telegram_trade_instructions_enabled:
            self._store.record(
                instruction_id, state=STATE_REFUSED, reason="execution_unavailable", **base
            )
            return _Reply(messages.format_unavailable())
        try:
            reference = executor.reference(instruction.instrument)
        except Exception:
            logger.warning("telegram_instruction_price_unavailable", coin=instruction.coin)
            return self._refuse(
                instruction_id,
                base,
                Refusal(
                    "price_unavailable", f"No current {instruction.coin} price on BloFin demo."
                ),
            )
        plan = validate(instruction, reference=reference, now=self._clock(), limits=self.limits)
        stages.mark("validated")
        if isinstance(plan, Refusal):
            return self._refuse(instruction_id, base, plan)
        risk_usd = executor.risk_budget(plan.risk)
        if isinstance(risk_usd, Refusal):
            return self._refuse(instruction_id, base, risk_usd)
        self._store.record(
            instruction_id,
            trigger_direction=plan.trigger_direction,
            plan=_plan_payload(plan),
            risk_usd=risk_usd,
            expires_at=plan.expires_at,
            **base,
        )
        try:
            result = executor.arm(
                plan, instruction_id=instruction_id, risk_usd=risk_usd, stages=stages
            )
        except Exception:
            logger.error("telegram_instruction_arm_failed", exc_info=True)
            result = ArmResult(state=STATE_FAILED, reason="executor_error")
        stages.mark("armed")
        return self._after_arm(instruction_id, plan, risk_usd, result)

    def _after_arm(
        self, instruction_id: UUID, plan: ArmedPlan, risk_usd: Decimal, result: ArmResult
    ) -> _Reply:
        now = self._clock()
        if result.plan is not None:
            plan = result.plan
        if result.state in {STATE_ARMED, STATE_ENTERED}:
            route = result.route
            if route is None and plan.instruction.level is not None:
                route = "watch"
            self._store.record(
                instruction_id,
                state=result.state,
                armed_at=now,
                plan=_plan_payload(plan, route=route),
                venue_algo_id=result.venue_algo_id,
                execution_command_id=result.execution_command_id,
            )
            entered = result.state == STATE_ENTERED
            return _Reply(
                messages.format_armed(
                    plan,
                    risk_usd=risk_usd,
                    entered=entered,
                    on_venue=route == "venue",
                    note=result.message if route == "venue" else None,
                    data_note=result.data_note,
                ),
                keyboard=None if entered else messages.cancel_keyboard(instruction_id),
            )
        state = STATE_FAILED if result.state == STATE_FAILED else STATE_REFUSED
        self._store.record(
            instruction_id, state=state, reason=(result.reason or state)[:80], finished_at=now
        )
        text = result.message or "Nothing was sent."
        if text.startswith("Not sent: "):  # one prefix, not "Not armed: Not sent: ..."
            return _Reply(f"Not placed: {text.removeprefix('Not sent: ')}")
        return _Reply(f"Not armed: {text}")

    def executor_event(self, instruction_id: UUID, result: ArmResult, reason: str) -> None:
        """A watched instruction's condition was met (entered or refused) or it was skipped."""

        view = self._store.view(instruction_id, organization_id=self._recipient.organization_id)
        if view is None:
            return
        now = self._clock()
        summary = messages.summary(view)
        if result.state == "note":  # exchange data holds a reached level back
            if view.state == STATE_ARMED and result.message:
                self._replier.send(text=f"{result.message}\n{summary}")
            return
        data = self._data_note(instruction_id)
        data_text = f"\n{data}" if data else ""
        if result.state == STATE_ENTERED:
            moved = self._store.transition(
                instruction_id,
                organization_id=self._recipient.organization_id,
                from_states=OPEN_STATES,
                to_state=STATE_ENTERED,
                at=now,
                reason=reason,
            )
            if moved:
                self._store.record(instruction_id, execution_command_id=result.execution_command_id)
                self._replier.send(
                    text=f"✅ Entered: {summary}\nCondition met: {_words(reason)}.{data_text}"
                )
            return
        terminal = STATE_FAILED if result.state == STATE_FAILED else STATE_CANCELLED
        moved = self._store.transition(
            instruction_id,
            organization_id=self._recipient.organization_id,
            from_states=(STATE_ARMED,) if result.state == "skipped" else OPEN_STATES,
            to_state=terminal,
            at=now,
            reason=result.reason or reason,
            finished=True,
        )
        if moved:
            why = result.message or f"Skipped: {_words(result.reason or reason)}."
            last = f"\nLast exchange-data check:\n{data}" if data and not result.message else ""
            self._replier.send(text=f"{why}\n{summary}{last}")

    def _data_note(self, instruction_id: UUID) -> str | None:
        note = getattr(self._executor, "data_note", None)
        if not callable(note):
            return None
        try:
            text = note(instruction_id)
        except Exception:
            logger.warning("telegram_instruction_data_note_failed", exc_info=True)
            return None
        return text if isinstance(text, str) and text else None

    # ------------------------------------------------------------ BloFin triggers

    def reconcile_venue_triggers(self) -> int:
        """Each cycle (and at startup): read every armed instruction that rests on
        BloFin. Fired -> adopted (``entered``, one Telegram message); cancelled or
        failed on BloFin -> closed with the reason; still resting -> cancelled when the
        kill switch, the daily loss lock or the flag says it may no longer rest.
        Unreadable reads change nothing. Returns how many rows changed."""

        executor = self._executor
        state_of = getattr(executor, "venue_state", None)
        if not callable(state_of):
            return 0
        hold = self._venue_hold()
        changed = 0
        organization_id = self._recipient.organization_id
        for row in self._store.armed_rows(organization_id, now=self._clock()):
            if not row.on_venue or row.execution_command_id is None:
                continue
            view = self._store.view(row.instruction_id, organization_id=organization_id)
            if view is None:
                continue
            if hold is not None:
                changed += self._venue_cancel(view, reason=hold) == _CANCELLED
                continue
            state = state_of(row.execution_command_id)
            if state.state == "live":
                if state.algo_id and row.venue_algo_id != state.algo_id:
                    self._store.record(row.instruction_id, venue_algo_id=state.algo_id)
            elif state.state == "effective":
                changed += self._adopt(view, state)
            elif state.state in {"canceled", "failed"}:
                # Not by us (ours move the row first): BloFin ended it.
                release = getattr(executor, "release_venue", None)
                if callable(release):
                    release(row.execution_command_id)
                reason = "venue_cancelled" if state.state == "canceled" else "venue_failed"
                changed += self._venue_closed(view, reason=reason)
            elif state.state == "absent" and state.send_settled:
                # The governed loop proved the order never reached BloFin (lost
                # response past its send window): nothing rests, the claim is released.
                changed += self._venue_closed(view, reason="venue_absent")
        return changed

    def cancel_venue_triggers(self, reason: str) -> int:
        """Kill switch (Telegram runtime, lease held): cancel everything resting on
        BloFin now, whatever else is paused. Returns how many were cancelled."""

        if not callable(getattr(self._executor, "cancel_venue", None)):
            return 0
        cancelled = 0
        for view in self._store.open_views(self._recipient.organization_id):
            if view.route == "venue" and view.state == STATE_ARMED:
                cancelled += self._venue_cancel(view, reason=reason) == _CANCELLED
        return cancelled

    def _venue_hold(self) -> str | None:
        hold = getattr(self._executor, "venue_hold_reason", None)
        if not callable(hold):
            return None
        try:
            reason = hold()
        except Exception:
            logger.warning("telegram_instruction_venue_hold_unreadable", exc_info=True)
            return None
        return reason if isinstance(reason, str) else None

    def _venue_cancel(
        self, view: messages.InstructionView, *, reason: str, tell: bool = True
    ) -> str:
        """Cancel on BloFin, read back, then move the row. A trigger that fired first is
        adopted (``_TOO_LATE``); an unproven cancel changes nothing (``_VENUE_FAILED``)."""

        cancel = getattr(self._executor, "cancel_venue", None)
        if view.execution_command_id is None or not callable(cancel):
            return _VENUE_FAILED
        try:
            state = cancel(view.execution_command_id)
        except Exception:
            logger.warning("telegram_instruction_venue_cancel_failed", exc_info=True)
            return _VENUE_FAILED
        if state.state == "effective":
            self._adopt(view, state)
            return _TOO_LATE
        # ``absent`` is final only once the send is proven unsent or rejected: a lost
        # response may still be landing, so until then the row is kept and retried.
        settled = state.state == "absent" and state.send_settled
        if state.state not in {"canceled", "failed"} and not settled:
            return _VENUE_FAILED
        to_state = STATE_EXPIRED if reason == "expired" else STATE_CANCELLED
        moved = self._store.transition(
            view.instruction_id,
            organization_id=self._recipient.organization_id,
            from_states=(STATE_ARMED,),
            to_state=to_state,
            at=self._clock(),
            reason=reason,
            finished=True,
        )
        if not moved:
            return _TOO_LATE
        if tell:
            text = (
                messages.format_expired(view)
                if reason == "expired"
                else messages.format_venue_cancelled(view, reason)
            )
            self._replier.send(text=text)
        return _CANCELLED

    def _adopt(self, view: messages.InstructionView, state: object) -> int:
        """The trigger fired on BloFin: the row becomes ``entered`` once (CAS from
        armed) and the owner is told. The governed loop already owns the trade (the
        claim made at arming), reconciling the market order by its algo link."""

        fill = getattr(state, "fill", None)
        moved = self._store.transition(
            view.instruction_id,
            organization_id=self._recipient.organization_id,
            from_states=(STATE_ARMED,),
            to_state=STATE_ENTERED,
            at=self._clock(),
            reason="venue_trigger_filled",
        )
        if not moved:
            return 0
        if fill is not None and fill.fill_ms is not None:
            self._store.add_latency(view.instruction_id, {"venue_fill_ms": fill.fill_ms})
        self._replier.send(
            text=messages.format_venue_entered(
                view,
                price=None if fill is None else fill.price,
                fill_ms=None if fill is None else fill.fill_ms,
                check=None if fill is None else fill.check,
            )
        )
        logger.info(
            "telegram_instruction_venue_filled",
            fill_ms=None if fill is None else fill.fill_ms,
        )
        return 1

    def _venue_closed(self, view: messages.InstructionView, *, reason: str) -> int:
        moved = self._store.transition(
            view.instruction_id,
            organization_id=self._recipient.organization_id,
            from_states=(STATE_ARMED,),
            to_state=STATE_FAILED if reason == "venue_failed" else STATE_CANCELLED,
            at=self._clock(),
            reason=reason,
            finished=True,
        )
        if moved:
            self._replier.send(text=messages.format_venue_cancelled(view, reason))
        return int(moved)

    def _refuse(self, instruction_id: UUID, base: dict[str, object], refusal: Refusal) -> _Reply:
        self._store.record(
            instruction_id,
            state=STATE_REFUSED,
            reason=refusal.reason[:80],
            finished_at=self._clock(),
            **base,
        )
        return _Reply(messages.format_refusal(refusal))


_REASON_WORDS = {
    "conditions_met": "price reached your level and the conditions held",
    "sliced_through": "price cut straight through the level (no exhaustion), so no trade",
    "stop_traded": "price traded through your stop before an entry, so no trade",
}


def _words(reason: str) -> str:
    return _REASON_WORDS.get(reason, reason.replace("_", " "))


def _plan_payload(plan: ArmedPlan, *, route: str | None = None) -> dict[str, object]:
    return {
        "route": route,
        "entry_reference": str(plan.entry_reference),
        "reference_price": str(plan.reference.price),
        "reference_source": plan.reference.source,
        "reference_observed_at": plan.reference.observed_at.isoformat(),
        "targets": [
            {"price": str(t.price), "fraction": str(t.fraction), "r": str(t.r_multiple)}
            for t in plan.targets
        ],
        "runner_fraction": str(plan.runner_fraction),
        "targets_source": plan.targets_source,
        "conditions": plan.instruction.to_payload()["conditions"],
    }


class BotApiReplier:
    """Bot API calls for the bound chat over one keep-alive HTTP client.

    Failures are logged without the token or chat id. Text is sent verbatim.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        chat_id: str,
        client: httpx.Client | None = None,
    ) -> None:
        from app.providers.alert_delivery.telegram import telegram_http_send_timeout_seconds

        self._token = settings.telegram_bot_token.strip()
        self._chat_id = chat_id
        self._client = client or httpx.Client(
            timeout=telegram_http_send_timeout_seconds(settings.telegram_timeout_seconds)
        )

    def send(self, *, text: str, keyboard: dict[str, object] | None = None) -> bool:
        body: dict[str, object] = {"chat_id": self._chat_id, "text": text}
        if keyboard is not None:
            body["reply_markup"] = keyboard
        return self._call("sendMessage", body)

    def answer_callback(self, *, callback_query_id: str, text: str) -> None:
        self._call("answerCallbackQuery", {"callback_query_id": callback_query_id, "text": text})

    def edit(self, *, message_id: str, text: str) -> None:
        self._call(
            "editMessageText", {"chat_id": self._chat_id, "message_id": message_id, "text": text}
        )

    def _call(self, method: str, body: dict[str, object]) -> bool:
        if not self._token:
            return False
        try:
            response = self._client.post(
                f"https://api.telegram.org/bot{self._token}/{method}", json=body
            )
        except Exception as exc:
            logger.warning(
                "telegram_instruction_reply_failed", method=method, error_class=type(exc).__name__
            )
            return False
        if response.status_code >= 400:
            logger.info(
                "telegram_instruction_reply_refused", method=method, status=response.status_code
            )
            return False
        return True

"""Paper Telegram activation controller. Default state is disarmed."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import structlog

from app.core.config import Settings, TelegramInboundMode
from app.signal_fusion.candidate import Candidate
from app.telegram_activation.contracts import (
    InboundSourceKind,
    OutboxCounts,
    PollResult,
    PreflightReport,
    WebhookAccept,
)
from app.telegram_activation.cursor import (
    ActivationCursorStore,
    InboundCursor,
    InMemoryActivationCursorStore,
)
from app.telegram_activation.delivery import deliver_due
from app.telegram_activation.errors import TelegramActivationError
from app.telegram_activation.intake import (
    ParsedTelegramUpdate,
    TelegramUpdateSource,
    parse_webhook_body,
    secret_matches,
)
from app.telegram_activation.order_gate import (
    KillSwitchReleases,
    OrderCheck,
    OrderRefusal,
    check_order_message,
)
from app.telegram_activation.preflight import run_preflight
from app.telegram_paper_agent.contracts import PaperAlertRecipient
from app.telegram_paper_agent.errors import PaperTelegramDisabledError, PaperTelegramError
from app.telegram_paper_agent.gateway import TelegramPaperAgent
from app.telegram_security.actions import MAX_INBOUND_UPDATE_BYTES, TelegramRemoteAction
from app.telegram_security.clock import Clock
from app.telegram_security.contracts import (
    ActionNonce,
    ActionPayload,
    ActionReceiptState,
    CallbackIdentity,
    DeliveryAttempt,
    MessageIdentity,
    OutboxState,
    ProtocolAuditEvent,
    TelegramInboundUpdate,
)
from app.telegram_security.errors import (
    TelegramRateLimitedError,
    TelegramSecurityError,
    TelegramSecurityReason,
)
from app.telegram_security.hashing import hash_secret, payload_binding_hash

if TYPE_CHECKING:
    from app.services.sfp_spotter import SfpSpotterInbound
    from app.telegram_control_registry import TelegramCommandHandler
    from app.telegram_trade_instructions.control import TelegramControlCommands
    from app.telegram_trade_instructions.inbound import TradeInstructionInbound
    from app.telegram_trade_instructions.strategy_control import StrategyControlInbound
    from app.workers.watcher_paper import WatcherPaperScanReport

logger = structlog.get_logger("telegram_activation.controller")


class TelegramPaperActivation:
    """Controlled paper path from a bound recipient to discussion.

    ``arm`` does not flip settings, enable Watcher, or open a network client.
    """

    def __init__(
        self,
        *,
        settings: Settings,
        agent: TelegramPaperAgent,
        recipient: PaperAlertRecipient,
        clock: Clock,
        outbound_ready: bool,
        update_source: TelegramUpdateSource | None = None,
        cursor_store: ActivationCursorStore | None = None,
        candidate_loader: Callable[[UUID], Candidate | None] | None = None,
        sfp_spotter: SfpSpotterInbound | None = None,
        trade_instructions: TradeInstructionInbound | None = None,
        command_handlers: Sequence[TelegramCommandHandler] = (),
        control_commands: TelegramControlCommands | None = None,
        strategy_control: StrategyControlInbound | None = None,
        order_releases: KillSwitchReleases | None = None,
        order_reply: Callable[[str], object] | None = None,
    ) -> None:
        self._settings = settings
        self._agent = agent
        self._recipient = recipient
        self._clock = clock
        self._outbound_ready = outbound_ready
        self._source = update_source
        self._cursors = cursor_store or InMemoryActivationCursorStore()
        self._candidate_loader = candidate_loader
        self._sfp_spotter = sfp_spotter
        self._trade_instructions = trade_instructions
        self._command_handlers = tuple(command_handlers)
        # Owner watchlist and status commands; checked before trade instructions.
        self._control_commands = control_commands
        self._strategy_control = strategy_control
        # Audit TG4-01/04: kill switch releases and the bound chat reply for refused orders.
        self._order_releases = order_releases or KillSwitchReleases()
        self._order_reply = order_reply
        self._armed = False
        self._webhook_mounted = False

    @property
    def armed(self) -> bool:
        return self._armed

    @property
    def settings(self) -> Settings:
        return self._settings

    @property
    def webhook_mounted(self) -> bool:
        return self._webhook_mounted

    @property
    def cursor_store(self) -> ActivationCursorStore:
        return self._cursors

    @property
    def recipient_organization_id(self) -> UUID:
        return self._recipient.organization_id

    @property
    def trade_instructions_enabled(self) -> bool:
        return self._trade_instructions is not None

    def sweep_trade_instructions(self) -> int:
        """Expire open trade instructions past their expiry, then resume watching armed
        ones this process is not watching (startup, lease taken over). Runs only while
        this replica holds the Telegram lease. 0 when the feature is off."""
        if self._trade_instructions is None or not self._armed:
            return 0
        expired = self._trade_instructions.sweep_expired()
        self._trade_instructions.recover_triggered()
        self._trade_instructions.ensure_watching()
        self._trade_instructions.reconcile_venue_triggers()
        return expired

    def cancel_trade_instruction_triggers(self, reason: str) -> int:
        """Kill switch on (lease held): cancel the level orders resting on BloFin now.
        Cancelling only reduces exposure, so it runs while everything else is paused."""
        if self._trade_instructions is None or not self._armed:
            return 0
        return self._trade_instructions.cancel_venue_triggers(reason)

    def set_trade_instructions_active(self, active: bool) -> None:
        """Telegram runtime only: feed and watches run while it holds the lease with the
        kill switch off; stopped otherwise (and on shutdown)."""
        if self._trade_instructions is None:
            return
        self._trade_instructions.set_active(active and self._armed)

    def note_kill_switch_released(self, at: datetime) -> None:
        """The runtime saw the kill switch go off: orders sent before ``at`` never run."""
        self._order_releases.note_release(at)

    def mark_webhook_mounted(self) -> None:
        self._webhook_mounted = True

    def preflight(self) -> PreflightReport:
        source_kind = InboundSourceKind.REFUSING if self._source is None else self._source.kind
        cursor = self._cursors.get_cursor(bot_id=self._recipient.bot_id)
        report = run_preflight(
            settings=self._settings,
            store=self._agent.protocol.store,
            recipient=self._recipient,
            protocol_enabled=self._agent.protocol.enabled,
            outbound_ready=self._outbound_ready,
            source_kind=source_kind,
            webhook_mounted=self._webhook_mounted,
            inbound_cursor_present=cursor is not None,
        )
        return report.model_copy(update={"outbox": self._outbox_counts()})

    def arm(self) -> PreflightReport:
        """Require a passing preflight. Does not change environment variables."""
        report = self.preflight()
        if not report.runtime_armable:
            self._audit("activation_arm_refused", reason="preflight_blocked")
            raise TelegramActivationError(
                "Paper Telegram activation preflight failed.",
                reason="preflight_blocked",
            )
        self._armed = True
        self._audit("activation_armed")
        return self.preflight()

    def disarm(self) -> PreflightReport:
        """In-process rollback. Does not edit env, revoke bindings, or delete audits."""
        self._armed = False
        self._webhook_mounted = False
        self._audit("activation_disarmed")
        return self.preflight()

    def deliver(self, *, limit: int = 10) -> list[DeliveryAttempt]:
        self._require_armed()
        return deliver_due(
            self._agent.protocol,
            organization_id=self._recipient.organization_id,
            limit=limit,
        )

    def poll_once(self, *, limit: int = 20, gate: Callable[[], bool] | None = None) -> PollResult:
        self._require_armed()
        if self._settings.telegram_inbound_mode is not TelegramInboundMode.POLLING:
            raise TelegramActivationError(
                "Polling is not the configured inbound mode.",
                reason="inbound_mode",
            )
        if self._source is None:
            raise TelegramActivationError(
                "No polling source is configured.",
                reason="polling_source_disabled",
            )
        cursor = self._cursors.get_cursor(bot_id=self._recipient.bot_id)
        offset = None if cursor is None else cursor.last_update_id + 1
        batch = self._source.fetch(offset=offset, limit=limit)
        if batch and gate is not None and not gate():
            # Lease or kill switch changed while the long poll was held: apply
            # nothing and keep the cursor, so the batch is fetched again later.
            return PollResult(fetched=len(batch), deferred=len(batch))
        result = PollResult(fetched=len(batch))
        for update in batch:
            disposition = self._consume(update)
            result = _count(result, disposition)
            if disposition == "deferred":
                break
        return result

    def accept_webhook(self, *, raw_body: bytes, secret_header: str | None) -> WebhookAccept:
        if len(raw_body) > MAX_INBOUND_UPDATE_BYTES:
            return WebhookAccept(
                status_code=413,
                disposition="rejected",
                reason="update_too_large",
            )
        if not self._armed:
            return WebhookAccept(status_code=503, disposition="deferred", reason="not_armed")
        if self._settings.telegram_inbound_mode is not TelegramInboundMode.WEBHOOK:
            return WebhookAccept(status_code=503, disposition="deferred", reason="inbound_mode")
        if not secret_matches(
            configured=self._settings.telegram_webhook_secret,
            presented=secret_header,
        ):
            self._audit("webhook_rejected", reason="secret_mismatch")
            return WebhookAccept(status_code=401, disposition="rejected", reason="secret_mismatch")
        parsed = parse_webhook_body(raw_body)
        if parsed.rejection == "update_too_large":
            return WebhookAccept(
                status_code=413,
                disposition="rejected",
                reason="update_too_large",
            )
        disposition = self._consume(parsed)
        if disposition == "deferred":
            return WebhookAccept(status_code=503, disposition="deferred", reason="rate_limited")
        if parsed.kind == "rejected":
            return WebhookAccept(
                status_code=200,
                disposition="rejected",
                reason=parsed.rejection,
            )
        return WebhookAccept(status_code=200, disposition=disposition)

    def paper_scan_hook(self) -> Callable[[WatcherPaperScanReport], None]:
        """Return a worker hook. This does not install it on the Watcher runtime."""
        from app.paper_interaction.bridge import telegram_scan_hook

        if not self._armed:
            raise TelegramActivationError(
                "The scan hook is available only while activation is armed.",
                reason="not_armed",
            )
        return telegram_scan_hook(self._agent, self._recipient)

    def _consume(self, update: ParsedTelegramUpdate) -> str:
        try:
            return self._apply_update(update)
        except TelegramRateLimitedError:
            self._audit("inbound_deferred", reason="rate_limited")
            return "deferred"

    def _apply_update(self, update: ParsedTelegramUpdate) -> str:
        if update.kind == "rejected" or update.rejection is not None:
            if update.rejection == "edited_message":
                logger.warning(
                    "telegram_order_refused", reason="order_edited", update_id=update.update_id
                )
            if update.update_id > 0:
                self._advance(update.update_id)
            self._audit("inbound_rejected", reason=update.rejection or "rejected")
            return "rejected"
        if update.chat_id != self._recipient.chat_id:
            self._advance(update.update_id)
            self._audit("inbound_rejected", reason="recipient_mismatch")
            return "rejected"
        spotter = self._apply_sfp_spotter(update)
        if spotter is not None:
            return spotter
        command = self._apply_command_handlers(update)
        if command is not None:
            return command
        if self._conversation_owns_chat():
            # The conversation takes every message the trade-instruction handler is
            # offered, so the exact strategy commands (and their Undo) go first; the
            # watchlist/status commands already do (``_owning_handler``) and the alert
            # commands are read by the conversation's own fast path.
            control = self._apply_strategy_control(update)
            if control is not None:
                return control
            instruction = self._apply_trade_instruction(update)
            if instruction is not None:
                return instruction
        else:
            instruction = self._apply_trade_instruction(update)
            if instruction is not None:
                return instruction
            control = self._apply_strategy_control(update)
            if control is not None:
                return control
        try:
            if update.kind == "message":
                outcome = self._agent.handle_inbound_message(
                    identity=_message_identity(self._recipient.bot_id, update),
                    inbound=TelegramInboundUpdate(
                        update_type="message", body_size=update.body_size
                    ),
                    text=update.text,
                    candidate=self._load_candidate(),
                )
                replayed = outcome.telegram_outcome.replayed
            else:
                outcome = self._agent.handle_callback(
                    identity=_callback_identity(self._recipient.bot_id, update),
                    nonce_token=update.callback_data or "",
                    presented_payload=self._payload_for_callback(update),
                    inbound=TelegramInboundUpdate(
                        update_type="callback_query",
                        body_size=update.body_size,
                    ),
                )
                replayed = outcome.telegram_outcome.replayed
        except TelegramRateLimitedError:
            raise
        except TelegramSecurityError as exc:
            self._reject_update(update, reason=exc.reason.value)
            return "rejected"
        except TelegramActivationError as exc:
            self._reject_update(update, reason=exc.reason)
            return "rejected"
        except PaperTelegramDisabledError:
            # Agent-wide state, not a bad update: keep the cursor so it is retried.
            raise
        except PaperTelegramError as exc:
            self._reject_update(update, reason=type(exc).__name__)
            return "rejected"
        self._advance(update.update_id)
        disposition = "replayed" if replayed else "applied"
        self._audit("inbound_applied" if disposition == "applied" else "inbound_replayed")
        return disposition

    def _conversation_owns_chat(self) -> bool:
        handler = self._trade_instructions
        return handler is not None and bool(getattr(handler, "conversation_enabled", False))

    def _apply_sfp_spotter(self, update: ParsedTelegramUpdate) -> str | None:
        """SFP spotter Take/Skip presses from the bound chat; None for other updates.

        The spotter only records the owner's Take/Skip rating. It never places,
        changes or cancels an order. Replies are no longer read as notes; they go
        to the agent like any other message.
        """

        spotter = self._sfp_spotter
        if spotter is None:
            return None
        organization_id = self._recipient.organization_id
        if update.kind != "callback_query" or not spotter.is_spotter_callback(update.callback_data):
            return None
        try:
            spotter.handle_callback(
                organization_id=organization_id,
                chat_id=update.chat_id,
                message_id=update.reply_to_message_id,
                callback_query_id=update.callback_query_id or "",
                data=update.callback_data or "",
            )
        except Exception:
            self._reject_update(update, reason="sfp_spotter_failed")
            return "rejected"
        self._advance(update.update_id)
        self._audit("inbound_applied", reason="sfp_spotter")
        return "applied"

    def _apply_command_handlers(self, update: ParsedTelegramUpdate) -> str | None:
        """Registered command handlers (``app.telegram_control_registry``), in order;
        None when none claims the update. Same sender checks as trade instructions."""

        for handler in self._command_handlers:
            if update.kind == "callback_query":
                if not handler.is_callback(update.callback_data):
                    continue
            elif update.kind != "message" or not handler.claims_message(update.text):
                continue
            return self._run_handler(update, handler, reason="telegram_command")
        return None

    def _run_handler(
        self, update: ParsedTelegramUpdate, handler: TelegramCommandHandler, *, reason: str
    ) -> str:
        if not self._agent.enabled:
            # Agent-wide state, not a bad update: keep the cursor so it is retried.
            raise PaperTelegramDisabledError()
        refused = self._instruction_sender_refusal(update)
        if refused == "replayed":
            self._advance(update.update_id)
            self._audit("inbound_replayed", reason=reason)
            return "replayed"
        if refused is not None:
            self._reject_update(update, reason=refused)
            return "rejected"
        if update.kind == "message":
            # Trade control commands (close, partial close, move stop) are all orders.
            order = self._order_check(update).refusal
            if order is not None:
                return self._refuse_order(update, order)
        try:
            if update.kind == "callback_query":
                handler.handle_callback(
                    message_id=update.reply_to_message_id,
                    callback_query_id=update.callback_query_id or "",
                    data=update.callback_data or "",
                )
            else:
                handler.handle_message(
                    update_id=update.update_id,
                    message_id=update.message_id,
                    text=update.text,
                    sent_at_epoch=update.sent_at_epoch,
                )
        except Exception:
            self._reject_update(update, reason=f"{reason}_failed")
            return "rejected"
        self._advance(update.update_id)
        self._audit("inbound_applied", reason=reason)
        return "applied"

    def _apply_trade_instruction(self, update: ParsedTelegramUpdate) -> str | None:
        """Trade instructions and their Cancel button; None for other updates.

        Only messages whose first word is a command or side word are claimed;
        everything else still reaches the agent. The handler owns idempotency
        (one row per update id), so a replay neither arms nor replies twice.
        """

        handler = self._owning_handler(update)
        if handler is None:
            return None
        if not self._agent.enabled:
            # Agent-wide state, not a bad update: keep the cursor so it is retried.
            raise PaperTelegramDisabledError()
        refused = self._instruction_sender_refusal(update)
        if refused == "replayed":
            self._advance(update.update_id)
            self._audit("inbound_replayed", reason="trade_instruction")
            return "replayed"
        if refused is not None:
            self._reject_update(update, reason=refused)
            return "rejected"
        extra: dict[str, OrderCheck] = {}
        if update.kind == "message" and handler is self._trade_instructions:
            check = self._order_check(update)
            if self._conversation_owns_chat():
                # Every message goes there: it refuses only what would act on a trade.
                extra["order_check"] = check
            elif check.refusal is not None:
                # Without the conversation only the order grammar is claimed here.
                return self._refuse_order(update, check.refusal)
        try:
            if update.kind == "callback_query":
                handler.handle_callback(
                    message_id=update.reply_to_message_id,
                    callback_query_id=update.callback_query_id or "",
                    data=update.callback_data or "",
                )
            else:
                handler.handle_message(
                    update_id=update.update_id,
                    message_id=update.message_id,
                    text=update.text,
                    sent_at_epoch=update.sent_at_epoch,
                    **extra,
                )
        except Exception:
            self._reject_update(update, reason="trade_instruction_failed")
            return "rejected"
        self._advance(update.update_id)
        self._audit("inbound_applied", reason="trade_instruction")
        return "applied"

    def _owning_handler(
        self, update: ParsedTelegramUpdate
    ) -> TelegramControlCommands | TradeInstructionInbound | None:
        """Owner control commands first, then trade instructions; None for the agent."""

        for handler in (self._control_commands, self._trade_instructions):
            if handler is None:
                continue
            if update.kind == "callback_query":
                if handler.is_instruction_callback(update.callback_data):
                    return handler
            elif update.kind == "message" and handler.claims_message(update.text):
                return handler
        return None

    def _apply_strategy_control(self, update: ParsedTelegramUpdate) -> str | None:
        """Per-coin strategy commands and their Undo button; None for other updates.

        Same sender checks as trade instructions; questions still reach the agent.
        """

        handler = self._strategy_control
        if handler is None:
            return None
        if update.kind == "callback_query":
            if not handler.is_callback(update.callback_data):
                return None
        elif update.kind != "message" or not handler.claims_message(
            update.text, chat_id=update.chat_id, sender_id=update.telegram_user_id
        ):
            return None
        if not self._agent.enabled:
            raise PaperTelegramDisabledError()
        refused = self._instruction_sender_refusal(update)
        if refused == "replayed":
            self._advance(update.update_id)
            self._audit("inbound_replayed", reason="strategy_control")
            return "replayed"
        if refused is not None:
            self._reject_update(update, reason=refused)
            return "rejected"
        try:
            if update.kind == "callback_query":
                handler.handle_callback(
                    message_id=update.reply_to_message_id,
                    callback_query_id=update.callback_query_id or "",
                    data=update.callback_data or "",
                )
            else:
                handler.handle_message(update_id=update.update_id, text=update.text)
        except Exception:
            self._reject_update(update, reason="strategy_control_failed")
            return "rejected"
        self._advance(update.update_id)
        self._audit("inbound_applied", reason="strategy_control")
        return "applied"

    def _instruction_sender_refusal(self, update: ParsedTelegramUpdate) -> str | None:
        """The agent path's checks, fresh per update: active binding, rate, size.

        A message goes through ``receive_private_message`` (binding lookup, rate
        limit, replay receipt); a Cancel press through ``verify_bound_sender``.
        Either way the binding must belong to the bound recipient's organization.
        Rate limiting raises ``TelegramRateLimitedError`` so the update is deferred.
        """

        protocol = self._agent.protocol
        try:
            if update.kind == "message":
                outcome = protocol.receive_private_message(
                    identity=_message_identity(self._recipient.bot_id, update),
                    inbound=TelegramInboundUpdate(
                        update_type="message", body_size=update.body_size
                    ),
                    text=update.text,
                )
                if outcome.replayed:
                    return "replayed"
                receipt = outcome.receipt
                if receipt.state is not ActionReceiptState.APPLIED:
                    return receipt.reason_code or "sender_refused"
                organization_id = receipt.organization_id
            else:
                binding = protocol.verify_bound_sender(
                    bot_id=self._recipient.bot_id,
                    telegram_user_id=update.telegram_user_id,
                    chat_id=update.chat_id,
                    inbound=TelegramInboundUpdate(
                        update_type="callback_query", body_size=update.body_size
                    ),
                )
                organization_id = binding.organization_id
        except TelegramRateLimitedError:
            raise
        except TelegramSecurityError as exc:
            return exc.reason.value
        if organization_id != self._recipient.organization_id:
            return "cross_organization"
        return None

    def _order_check(self, update: ParsedTelegramUpdate) -> OrderCheck:
        """Audit TG4-01/04: may an order in this (sender-checked) message run?"""

        try:
            released, unverified = self._order_releases.latest(), False
        except Exception:
            logger.warning("telegram_kill_switch_release_unreadable")
            released, unverified = None, True
        refusal = check_order_message(
            sent_at_epoch=update.sent_at_epoch,
            forwarded=update.forwarded,
            edited=update.edited,
            now=self._clock.now(),
            max_age_seconds=self._settings.telegram_order_max_age_seconds,
            released_at=released,
            release_unverified=unverified,
        )
        return OrderCheck(refusal=refusal, released_at=released)

    def _refuse_order(self, update: ParsedTelegramUpdate, refusal: OrderRefusal) -> str:
        """Nothing runs: log, tell the owner why, and move the cursor on (never retried)."""

        logger.warning(
            "telegram_order_refused",
            reason=refusal.reason,
            update_id=update.update_id,
            age_seconds=refusal.age_seconds,
            max_age_seconds=self._settings.telegram_order_max_age_seconds,
        )
        reply = self._order_reply or getattr(self._trade_instructions, "send_text", None)
        if callable(reply):
            try:
                reply(refusal.text)
            except Exception:
                logger.warning("telegram_order_refusal_reply_failed", reason=refusal.reason)
        self._reject_update(update, reason=refusal.reason)
        return "rejected"

    def _payload_for_callback(self, update: ParsedTelegramUpdate) -> ActionPayload:
        token = update.callback_data or ""
        nonce = self._agent.protocol.store.get_nonce_by_hash(hash_secret(token))
        if nonce is None:
            raise TelegramSecurityError(
                "Callback nonce was not found.",
                reason=TelegramSecurityReason.NONCE_NOT_FOUND,
            )
        if (
            nonce.organization_id != self._recipient.organization_id
            or nonce.bot_id != self._recipient.bot_id
            or nonce.chat_id != update.chat_id
        ):
            raise TelegramSecurityError(
                "Callback nonce does not match the bound recipient.",
                reason=TelegramSecurityReason.CROSS_ORGANIZATION,
            )
        return _payload_from_nonce(nonce)

    def _reject_update(self, update: ParsedTelegramUpdate, *, reason: str) -> None:
        if update.update_id > 0:
            self._advance(update.update_id)
        self._audit("inbound_rejected", reason=reason)

    def _advance(self, update_id: int) -> None:
        self._cursors.save_cursor(
            InboundCursor(
                bot_id=self._recipient.bot_id,
                organization_id=self._recipient.organization_id,
                last_update_id=update_id,
                updated_at=self._clock.now(),
            )
        )

    def _load_candidate(self) -> Candidate | None:
        if self._candidate_loader is None:
            return None
        return self._candidate_loader(self._recipient.organization_id)

    def _require_armed(self) -> None:
        if not self._armed:
            raise TelegramActivationError(
                "Paper Telegram activation is not armed.",
                reason="not_armed",
            )

    def _audit(self, event_type: str, *, reason: str | None = None) -> None:
        self._agent.protocol.store.append_audit(
            ProtocolAuditEvent(
                event_id=uuid4(),
                at=self._clock.now(),
                event_type=event_type,
                organization_id=self._recipient.organization_id,
                user_id=self._recipient.user_id,
                reason_code=reason,
            )
        )

    def _outbox_counts(self) -> OutboxCounts:
        rows = self._agent.protocol.store.list_outbox(
            organization_id=self._recipient.organization_id,
            limit=1000,
        )
        counts = dict.fromkeys(OutboxState, 0)
        for row in rows:
            counts[row.state] = counts.get(row.state, 0) + 1
        return OutboxCounts(
            pending=counts[OutboxState.PENDING],
            claimed=counts[OutboxState.CLAIMED],
            sent=counts[OutboxState.SENT],
            acknowledged=counts[OutboxState.ACKNOWLEDGED],
            retryable=counts[OutboxState.RETRYABLE],
            dead_letter=counts[OutboxState.DEAD_LETTER],
        )


def _count(result: PollResult, disposition: str) -> PollResult:
    if disposition == "applied":
        return result.model_copy(update={"applied": result.applied + 1})
    if disposition == "replayed":
        return result.model_copy(update={"replayed": result.replayed + 1})
    if disposition == "deferred":
        return result.model_copy(update={"deferred": result.deferred + 1})
    return result.model_copy(update={"rejected": result.rejected + 1})


def _message_identity(bot_id: str, update: ParsedTelegramUpdate) -> MessageIdentity:
    return MessageIdentity(
        bot_id=bot_id,
        telegram_user_id=update.telegram_user_id,
        chat_id=update.chat_id,
        chat_type=update.chat_type,
        update_id=update.update_id,
        message_id=update.message_id or "missing",
    )


def _callback_identity(bot_id: str, update: ParsedTelegramUpdate) -> CallbackIdentity:
    return CallbackIdentity(
        bot_id=bot_id,
        telegram_user_id=update.telegram_user_id,
        chat_id=update.chat_id,
        chat_type=update.chat_type,
        update_id=update.update_id,
        callback_query_id=update.callback_query_id or "missing",
    )


def _payload_from_nonce(nonce: ActionNonce) -> ActionPayload:
    payload = ActionPayload(
        action=nonce.action,
        organization_id=nonce.organization_id,
        user_id=nonce.user_id,
        account_id=nonce.account_id,
        resource_type=nonce.resource_type,
        resource_id=nonce.resource_id,
        revision_id=nonce.revision_id,
        content_hash=nonce.content_hash,
    )
    if payload_binding_hash(payload) != nonce.payload_hash:
        raise TelegramActivationError(
            "Stored nonce payload hash does not match.",
            reason="payload_mismatch",
        )
    if payload.action is TelegramRemoteAction.CLOSE:
        raise TelegramActivationError(
            "Telegram CLOSE is unavailable.",
            reason="close_unavailable",
        )
    return payload

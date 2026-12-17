"""Paper Telegram process. Drains the outbox and polls. It does not mint Candidates.

The Watcher only enqueues. This process is the delivery and inbound authority.
Staging inbound is polling. Two replicas share one Postgres lease so they do
not double-send. A lost process resumes from the durable cursor and outbox.
"""

from __future__ import annotations

import signal
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import FrameType
from uuid import UUID, uuid4

import structlog
from sqlalchemy.orm import Session, sessionmaker

from app.controlled_activation.profile import (
    controlled_telegram_projection,
    telegram_enrollment_runtime,
)
from app.core.config import Settings
from app.core.guest_sandbox import organization_is_guest
from app.observability.process_memory import memory_status_fields
from app.persistence.runtime_status import (
    TELEGRAM_COMPONENT,
    RuntimeStatusWrite,
    publish_runtime_status,
    try_acquire_runtime_lease,
)
from app.runtime_safety.paper_actions import (
    automated_paper_actions_blocked,
    read_enrollment_runtime_kill_switch,
    read_kill_switch_active,
    read_process_kill_switch,
)
from app.telegram_activation.controller import TelegramPaperActivation
from app.telegram_activation.cursor import ActivationCursorStore, enrollment_cursor_owner
from app.telegram_activation.errors import TelegramActivationError
from app.telegram_activation.intake import (
    ParsedTelegramUpdate,
    TelegramUpdateMetadata,
    TelegramUpdateSource,
)
from app.telegram_security.clock import Clock, SystemClock
from app.telegram_security.contracts import (
    ChatType,
    DeliveryAttempt,
    MessageIdentity,
    TelegramInboundUpdate,
)
from app.telegram_security.errors import TelegramSecurityError
from app.telegram_security.protocol import TelegramSecurityProtocol
from app.telegram_security.transport import TransportSendResult

logger = structlog.get_logger("telegram_activation.runtime")

_LEASE_TTL_SECONDS = 30
# Replay-ledger age pruning runs at most this often (lease holder only).
_PRUNE_EVERY = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class TelegramRuntimeCycle:
    """One drain/poll pass. Counts are zero when the kill switch pauses actions."""

    posture: str
    delivered: int
    poll_applied: int
    poll_rejected: int
    kill_switch_active: bool
    lease_held: bool
    last_error_code: str


class _NoSend:
    """Transport placeholder. Enrollment does not send from this object."""

    def send_private_message(
        self,
        *,
        bot_id: str,
        chat_id: str,
        text: str,
        idempotency_key: str,
    ) -> TransportSendResult:
        del bot_id, chat_id, text, idempotency_key
        return TransportSendResult(ok=False, retryable=False, error_code="NETWORK_DISABLED")


def resolve_telegram_posture(settings: Settings) -> str:
    """``projection``, ``enrollment``, or ``disarmed``. Webhook is never selected."""

    if controlled_telegram_projection(settings):
        return "projection"
    if telegram_enrollment_runtime(settings):
        return "enrollment"
    return "disarmed"


class TelegramPaperRuntime:
    """Durable paper Telegram loop. Advisory only."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        clock: Clock,
        worker_id: str,
        posture: str,
        controller: TelegramPaperActivation | None = None,
        protocol: TelegramSecurityProtocol | None = None,
        update_source: TelegramUpdateSource | None = None,
        cursor_store: ActivationCursorStore | None = None,
        bot_id: str = "",
        startup_error: str = "",
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._clock = clock
        self._worker_id = worker_id
        self._posture = posture
        self._controller = controller
        self._protocol = protocol
        self._source = update_source
        self._cursors = cursor_store
        self._bot_id = bot_id.strip() or settings.telegram_bot_id.strip()
        self._startup_error = startup_error
        self._stop = threading.Event()
        self._replay_pruned_at: datetime | None = None
        self._poll_seconds = float(settings.watcher_paper_poll_interval_seconds)
        # Long-poll inbound lane (docs/plans/2026-12-06-telegram-trade-instructions.md,
        # route R1). It polls only while the last cycle held the lease and saw no
        # kill switch; the cycle then delivers and no longer polls itself.
        self._lane: threading.Thread | None = None
        self._lane_ok = threading.Event()
        self._deliver_lock = threading.Lock()
        self._lane_counts_lock = threading.Lock()
        self._lane_applied = 0
        self._lane_rejected = 0
        # Audit TG4-01: the last switch read was on (or unreadable, which fails closed).
        self._kill_switch_seen = False
        # Clock time of the last getUpdates call that answered (outside monitoring).
        self.last_poll_ok_at: datetime | None = None
        # Called with that time right at the poll, on whichever thread polled, so a
        # later step of the cycle failing cannot drop it. Must not raise (it is logged).
        self.on_poll_ok: Callable[[datetime], object] | None = None

    @property
    def posture(self) -> str:
        return self._posture

    @property
    def worker_id(self) -> str:
        return self._worker_id

    def stop(self) -> None:
        """Signal-safe: only sets the event. ``run_forever`` stops the instruction feed
        and watches when its loop ends (no lock is taken in a signal handler)."""
        self._stop.set()

    def _set_trade_instructions_active(self, active: bool) -> None:
        """Instruction feed and watches only on the lease holder (kill switch off)."""

        method = getattr(self._controller, "set_trade_instructions_active", None)
        if not callable(method) or self._posture != "projection":
            return
        try:
            method(active)
        except Exception:
            logger.warning("telegram_instruction_lifecycle_failed", worker_id=self._worker_id)

    def _cancel_instruction_triggers(self) -> None:
        """Kill switch: level orders resting on BloFin are cancelled (lease holder only)."""

        method = getattr(self._controller, "cancel_trade_instruction_triggers", None)
        if not callable(method) or self._posture != "projection":
            return
        try:
            method("kill_switch")
        except Exception:
            logger.warning("telegram_instruction_trigger_cancel_failed", worker_id=self._worker_id)

    @property
    def inbound_lane_enabled(self) -> bool:
        return (
            self._posture == "projection"
            and self._controller is not None
            and self._settings.telegram_trade_instructions_enabled
            and self._settings.telegram_long_poll_seconds > 0
        )

    def _start_lane(self) -> None:
        if self._lane is not None and self._lane.is_alive():
            return
        self._lane = threading.Thread(
            target=self._inbound_lane, name="telegram-inbound-lane", daemon=True
        )
        self._lane.start()

    def _inbound_lane(self) -> None:
        """Hold getUpdates open and apply each update as it arrives."""

        while not self._stop.is_set():
            if not self._lane_ok.is_set() or self._controller is None:
                self._stop.wait(1.0)
                continue
            try:
                poll = self._controller.poll_once(limit=20, gate=self._lane_gate)
                self._poll_answered()
            except Exception as exc:
                logger.warning(
                    "telegram_inbound_lane_error",
                    worker_id=self._worker_id,
                    error_class=type(exc).__name__,
                )
                self._stop.wait(2.0)
                continue
            with self._lane_counts_lock:
                self._lane_applied += poll.applied
                self._lane_rejected += poll.rejected
            if poll.applied or poll.rejected:
                self._deliver()

    def _lane_gate(self) -> bool:
        """Re-check the lease and kill switch for each fetched batch before applying it."""

        try:
            held = try_acquire_runtime_lease(
                self._session_factory,
                component=TELEGRAM_COMPONENT,
                owner=self._worker_id,
                now=self._clock.now(),
                ttl_seconds=_LEASE_TTL_SECONDS,
            )
        except Exception:
            held = False
        killed = self._kill_switch_active()
        self._observe_kill_switch(killed)
        if not held or killed:
            self._lane_ok.clear()
            self._set_trade_instructions_active(False)
            return False
        return True

    def _take_lane_counts(self) -> tuple[int, int]:
        with self._lane_counts_lock:
            counts = (self._lane_applied, self._lane_rejected)
            self._lane_applied = 0
            self._lane_rejected = 0
        return counts

    def _deliver(self) -> list[DeliveryAttempt]:
        assert self._controller is not None
        with self._deliver_lock:
            return self._controller.deliver(limit=10)

    def run_forever(self) -> int:
        def _handle(_signum: int, _frame: FrameType | None) -> None:
            self.stop()

        signal.signal(signal.SIGINT, _handle)
        signal.signal(signal.SIGTERM, _handle)
        cycles = 0
        self._stop.clear()
        while not self._stop.is_set():
            try:
                self.run_cycle()
            except Exception:
                logger.error("telegram_paper_cycle_error", worker_id=self._worker_id)
            cycles += 1
            self._stop.wait(self._poll_seconds)
        self._set_trade_instructions_active(False)
        return cycles

    def run_cycle(self) -> TelegramRuntimeCycle:
        """Deliver due outbox rows, then poll. Kill switch pauses both."""

        now = self._clock.now()
        try:
            held = try_acquire_runtime_lease(
                self._session_factory,
                component=TELEGRAM_COMPONENT,
                owner=self._worker_id,
                now=now,
                ttl_seconds=_LEASE_TTL_SECONDS,
            )
        except Exception:
            held = False
        killed = self._kill_switch_active()
        self._observe_kill_switch(killed)
        self._set_trade_instructions_active(held and not killed and not self._stop.is_set())
        delivered = 0
        applied = 0
        rejected = 0
        last_error = self._startup_error
        if self.inbound_lane_enabled:
            if held and not killed:
                self._lane_ok.set()
                self._start_lane()
            else:
                self._lane_ok.clear()
        if not held:
            last_error = last_error or "lease_held_elsewhere"
        elif killed:
            last_error = "kill_switch_active"
            self._cancel_instruction_triggers()
        elif self._posture == "projection" and self._controller is not None:
            delivered, applied, rejected, last_error = self._projection_pass()
        elif self._posture == "enrollment":
            applied, rejected, last_error = self._enrollment_pass()
        if held:
            self._prune_replay_ledger(now)
        cycle = TelegramRuntimeCycle(
            posture=self._posture,
            delivered=delivered,
            poll_applied=applied,
            poll_rejected=rejected,
            kill_switch_active=killed,
            lease_held=held,
            last_error_code=last_error,
        )
        self._publish(cycle)
        return cycle

    def _prune_replay_ledger(self, now: datetime) -> None:
        """Lease-holder housekeeping, whatever the conversation flag says: drop replay
        claims older than ``REPLAY_RETENTION`` (age only, bounded batch, at most hourly)."""

        if self._replay_pruned_at is not None and now - self._replay_pruned_at < _PRUNE_EVERY:
            return
        self._replay_pruned_at = now
        from app.telegram_trade_instructions.replay import DbReplayLedger, prune_replay_ledger

        try:
            removed = prune_replay_ledger(DbReplayLedger(self._session_factory), now=now)
        except Exception:
            logger.warning("telegram_replay_ledger_prune_failed", worker_id=self._worker_id)
            return
        if removed:
            logger.info("telegram_replay_ledger_pruned", removed=removed)

    def _projection_pass(self) -> tuple[int, int, int, str]:
        assert self._controller is not None
        attempts = self._deliver()
        delivered = sum(1 for item in attempts if item.accepted)
        last_error = ""
        for item in attempts:
            if not item.accepted and item.error_code:
                last_error = item.error_code
        try:
            self._controller.sweep_trade_instructions()
        except Exception:
            logger.warning("telegram_instruction_sweep_failed", worker_id=self._worker_id)
        if self.inbound_lane_enabled:
            applied, rejected = self._take_lane_counts()
            return delivered, applied, rejected, last_error
        poll = self._controller.poll_once(limit=20)
        self._poll_answered()
        return delivered, poll.applied, poll.rejected, last_error

    def _poll_answered(self) -> None:
        self.last_poll_ok_at = self._clock.now()
        hook = self.on_poll_ok
        if hook is None:
            return
        try:
            hook(self.last_poll_ok_at)
        except Exception as exc:
            logger.warning(
                "telegram_poll_ok_hook_failed",
                worker_id=self._worker_id,
                error_class=type(exc).__name__,
            )

    def _enrollment_pass(self) -> tuple[int, int, str]:
        if self._protocol is None or self._source is None or self._cursors is None:
            return 0, 0, "polling_source_disabled"
        if not self._bot_id:
            return 0, 0, "bot_unconfigured"
        cursor = self._cursors.get_cursor(bot_id=self._bot_id)
        offset = None if cursor is None else cursor.last_update_id + 1
        try:
            batch = self._source.fetch(offset=offset, limit=20)
        except TelegramActivationError as exc:
            return 0, 0, exc.reason
        self._poll_answered()
        applied = 0
        rejected = 0
        last_error = ""
        for update in batch:
            organization_id, reason = self._complete_enrollment(update)
            if organization_id is None:
                rejected += 1
                last_error = last_error or reason
                self._log_enrollment_rejection(update, reason=reason)
            else:
                applied += 1
            if update.update_id <= 0:
                continue
            self._advance(
                update,
                organization_id=organization_id,
                cursor_owner=_cursor_owner(cursor),
            )
        return applied, rejected, last_error

    def _complete_enrollment(self, update: ParsedTelegramUpdate) -> tuple[UUID | None, str]:
        if update.update_id <= 0:
            return None, update.rejection or "invalid_update_id"
        if self._protocol is None:
            return None, "protocol_disabled"
        if update.kind == "rejected":
            return None, update.rejection or "parser_rejected"
        if update.kind != "message":
            return None, "update_type_rejected"
        if update.chat_type is not ChatType.PRIVATE:
            return None, "chat_not_private"
        if not update.text.strip():
            return None, "text_missing"
        if not update.telegram_user_id:
            return None, "telegram_user_id_missing"
        if not update.message_id:
            return None, "message_id_missing"
        if not update.chat_id:
            return None, "chat_id_missing"
        try:
            result = self._protocol.complete_enrollment(
                token=update.text.strip(),
                identity=MessageIdentity(
                    bot_id=self._bot_id,
                    telegram_user_id=update.telegram_user_id,
                    chat_id=update.chat_id,
                    chat_type=update.chat_type,
                    update_id=update.update_id,
                    message_id=update.message_id,
                ),
                inbound=TelegramInboundUpdate(update_type="message", body_size=update.body_size),
            )
        except TelegramSecurityError as exc:
            return None, exc.reason.value
        with self._session_factory() as guest_session:
            if organization_is_guest(guest_session, result.binding.organization_id):
                # Defense in depth: no enrollment token exists for a guest sandbox, and a
                # binding that somehow names one must never be advanced or delivered to.
                return None, "guest_sandbox_refused"
        return result.binding.organization_id, ""

    def _log_enrollment_rejection(self, update: ParsedTelegramUpdate, *, reason: str) -> None:
        metadata = update.metadata or TelegramUpdateMetadata(
            kind=update.kind if update.kind != "rejected" else "unknown",
            chat_type=update.chat_type if update.kind != "rejected" else None,
            has_text=bool(update.text),
            has_telegram_user_id=bool(update.telegram_user_id),
            has_message_id=bool(update.message_id),
        )
        logger.warning(
            "telegram_enrollment_rejected",
            update_id=update.update_id,
            kind=metadata.kind,
            chat_type=metadata.chat_type.value if metadata.chat_type is not None else "unknown",
            reason=reason,
            parser_rejection_reason=update.rejection,
            has_text=metadata.has_text,
            has_telegram_user_id=metadata.has_telegram_user_id,
            has_message_id=metadata.has_message_id,
        )

    def _advance(
        self,
        update: ParsedTelegramUpdate,
        *,
        organization_id: UUID | None,
        cursor_owner: UUID | None,
    ) -> None:
        from app.persistence.telegram_activation import advance_bot_cursor

        owner = organization_id or cursor_owner or enrollment_cursor_owner(self._bot_id)
        advance_bot_cursor(
            self._session_factory,
            bot_id=self._bot_id,
            organization_id=owner,
            update_id=update.update_id,
            now=self._clock.now(),
        )

    def _observe_kill_switch(self, killed: bool) -> None:
        """On -> off: orders Telegram kept while the switch was on never run (TG4-01)."""

        if killed:
            self._kill_switch_seen = True
            return
        if not self._kill_switch_seen:
            return
        self._kill_switch_seen = False
        note = getattr(self._controller, "note_kill_switch_released", None)
        if callable(note):
            note(self._clock.now())
            logger.info("telegram_kill_switch_release_observed", worker_id=self._worker_id)

    def _kill_switch_active(self) -> bool:
        """Pause delivery for the bound tenant. Enrollment is not process-wide.

        Projection and any runtime that already has a recipient use that
        organization's switch. Enrollment does not: an unrelated tenant must
        not block another tenant's binding. The ops global switch still pauses
        enrollment. A read error fails closed.
        """

        try:
            if self._posture == "enrollment" and self._controller is None:
                active = read_enrollment_runtime_kill_switch(self._settings)
            else:
                with self._session_factory() as session:
                    if self._controller is not None:
                        active = read_kill_switch_active(
                            session,
                            self._settings,
                            self._controller.recipient_organization_id,
                        )
                    else:
                        active = read_process_kill_switch(session, self._settings)
        except Exception:
            return True
        return automated_paper_actions_blocked(active)

    def _publish(self, cycle: TelegramRuntimeCycle) -> None:
        pending, retryable, dead = self._outbox_counts()
        state = "paused" if cycle.kill_switch_active else self._posture
        try:
            publish_runtime_status(
                self._session_factory,
                RuntimeStatusWrite(
                    component=TELEGRAM_COMPONENT,
                    worker_id=self._worker_id,
                    heartbeat_at=self._clock.now(),
                    activation_state=_activation_state(cycle),
                    lease_owner=self._worker_id if cycle.lease_held else "",
                    fence_held=cycle.lease_held,
                    telegram_runtime_state=state,
                    inbound_mode=self._settings.telegram_inbound_mode.value,
                    outbox_pending=pending,
                    outbox_retryable=retryable,
                    outbox_dead_letter=dead,
                    last_delivery_at=self._clock.now() if cycle.delivered else None,
                    last_error_code=cycle.last_error_code,
                    kill_switch_active=cycle.kill_switch_active,
                    # try_acquire_runtime_lease already committed the fence.
                    # Publishing must not zero the epoch or steal another owner.
                    preserve_lease=True,
                    **memory_status_fields(),
                ),
            )
        except Exception:
            logger.warning("telegram_runtime_status_unpublished", worker_id=self._worker_id)

    def _outbox_counts(self) -> tuple[int, int, int]:
        if self._controller is None:
            return 0, 0, 0
        counts = self._controller.preflight().outbox
        if counts is None:
            return 0, 0, 0
        return counts.pending, counts.retryable, counts.dead_letter


def _cursor_owner(cursor: object | None) -> UUID | None:
    organization_id = getattr(cursor, "organization_id", None)
    if isinstance(organization_id, UUID):
        return organization_id
    return None


def _activation_state(cycle: TelegramRuntimeCycle) -> str:
    if not cycle.lease_held:
        return "lease_held_elsewhere"
    if cycle.kill_switch_active:
        return "monitoring"
    if cycle.posture == "disarmed":
        return "disarmed"
    if cycle.last_error_code in {"recipient_binding_missing", "polling_source_disabled"}:
        return "refused"
    return "running"


def build_telegram_runtime(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    transport: object | None = None,
    update_source: TelegramUpdateSource | None = None,
    clock: Clock | None = None,
    worker_id: str | None = None,
) -> TelegramPaperRuntime:
    """Compose the paper Telegram process. Does not place orders."""

    from app.telegram_security.transport import TelegramTransport

    resolved_clock = clock if clock is not None else SystemClock()
    resolved_worker = worker_id or f"telegram-paper:{uuid4().hex[:16]}"
    resolved_transport = transport if isinstance(transport, TelegramTransport) else None
    posture = resolve_telegram_posture(settings)
    from app.telegram_activation.identity import bot_identity_mismatch

    if bot_identity_mismatch(bot_id=settings.telegram_bot_id, token=settings.telegram_bot_token):
        return TelegramPaperRuntime(
            settings=settings,
            session_factory=session_factory,
            clock=resolved_clock,
            worker_id=resolved_worker,
            posture=posture,
            startup_error="bot_identity_mismatch",
        )
    if posture == "projection":
        from app.controlled_activation.projection import build_controlled_scan_hook

        try:
            projection = build_controlled_scan_hook(
                settings,
                session_factory,
                transport=resolved_transport,
                update_source=update_source,
                clock=resolved_clock,
            )
        except TelegramActivationError as exc:
            return TelegramPaperRuntime(
                settings=settings,
                session_factory=session_factory,
                clock=resolved_clock,
                worker_id=resolved_worker,
                posture="projection",
                startup_error=exc.reason,
            )
        if projection is None:
            posture = "disarmed"
        else:
            return TelegramPaperRuntime(
                settings=settings,
                session_factory=session_factory,
                clock=resolved_clock,
                worker_id=resolved_worker,
                posture="projection",
                controller=projection.controller,
            )
    if posture == "enrollment":
        protocol, source, cursors = _enrollment_parts(
            settings,
            session_factory,
            clock=resolved_clock,
            transport=resolved_transport,
            update_source=update_source,
        )
        return TelegramPaperRuntime(
            settings=settings,
            session_factory=session_factory,
            clock=resolved_clock,
            worker_id=resolved_worker,
            posture="enrollment",
            protocol=protocol,
            update_source=source,
            cursor_store=cursors,
        )
    return TelegramPaperRuntime(
        settings=settings,
        session_factory=session_factory,
        clock=resolved_clock,
        worker_id=resolved_worker,
        posture="disarmed",
    )


def _enrollment_parts(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    clock: Clock,
    transport: object | None,
    update_source: TelegramUpdateSource | None,
) -> tuple[TelegramSecurityProtocol, TelegramUpdateSource | None, ActivationCursorStore]:
    from app.controlled_activation.projection import _update_source
    from app.persistence.composition import build_postgres_telegram_security_store
    from app.persistence.telegram_activation import PostgresActivationCursorStore
    from app.telegram_activation.policy import PAPER_ACTIVATION_BACKOFF
    from app.telegram_security.transport import TelegramTransport

    store = build_postgres_telegram_security_store(session_factory)
    resolved_transport: TelegramTransport = (
        transport if isinstance(transport, TelegramTransport) else _NoSend()
    )
    protocol = TelegramSecurityProtocol(
        store=store,
        transport=resolved_transport,
        clock=clock,
        enabled=True,
        retry_backoff=PAPER_ACTIVATION_BACKOFF,
    )
    source = update_source if update_source is not None else _update_source(settings)
    return protocol, source, PostgresActivationCursorStore(session_factory)

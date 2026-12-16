"""Owner "Close now" requests for the bot's open BloFin demo ladder trades.

The request is durable intent, recorded as an audit event on the trade's execution
command (resource ``governed_demo_close``), like the manual demo cancel request. No
venue call is made here: the worker's ladder step (``partial_exits/demo.py``) closes
the position with the bot's own reduce-only orders, so the close reconciles like any
other ladder exit. Events, each carrying the request's ``sequence``:

- ``demo_close_requested``: the owner asked (API). A second request while one is
  open is a no-op; a new one after a refusal opens the next sequence.
- ``demo_close_sent``: BloFin accepted the bot's closing order (once per client id).
- ``demo_close_send_failed``: a send raised (BloFin refused it, or the outcome was
  unknown). Accepted and raised sends count toward this request's attempt cap.
- ``demo_close_targets_cancelled``: resting targets the owner close cancelled; they never
  count as failed resting attempts afterwards.
- ``demo_close_stuck``: the close could not be sent this step because the position
  differed from the record or a target would not cancel (``state: started``, once per
  spell), and later that a close was sent again (``state: cleared``; a step that sends
  nothing does not end the spell). "Stuck since" is the time of the open ``started`` event,
  so the 5-minute limit survives a worker restart. A request may start 3 spells; the next
  one refuses it, so a position that keeps flapping cannot leave it open for ever.
- ``demo_close_refused``: the bot did not close it: it could not explain the position
  (an operator hold, position lineage, an unreadable entry), the attempts ran out, or
  the position differed from the record (or a target would not cancel) for too long.
  The normal stop and target management continues either way.

Only the configured governed demo account (organization, user, account) is in scope,
and only while demo partial exits are on (which require the demo exchange mode and
real trading off). Nothing here can reach a live account.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError
from app.db.models import AuditLog, ExecutionCommand, JournalTrade, TradePlanRevision
from app.schemas.audit import AuditRecordCreate
from app.schemas.common import ActorType, AuditEventType, JournalTradeStatus
from app.schemas.demo_close import DemoCloseStatus, DemoCloseTrade, DemoCloseTradesView
from app.security.tenant import TenantContext
from app.services.audit_service import AuditService
from app.services.partial_exits.flags import BLOFIN_DEMO_VENUE, partial_exits_enabled
from app.services.partial_exits.paper_terms import is_ladder_payload

RESOURCE_TYPE = "governed_demo_close"
# Journal exit reason of a trade the owner's close finished (demo_trade_telegram words it).
OWNER_CLOSE_EXIT_REASON = "verified_blofin_demo_owner_close"
_EVENTS = (
    AuditEventType.DEMO_CLOSE_REQUESTED,
    AuditEventType.DEMO_CLOSE_SENT,
    AuditEventType.DEMO_CLOSE_SEND_FAILED,
    AuditEventType.DEMO_CLOSE_TARGETS_CANCELLED,
    AuditEventType.DEMO_CLOSE_REFUSED,
    AuditEventType.DEMO_CLOSE_STUCK,
)
_EVENT_OF = {
    "sent": AuditEventType.DEMO_CLOSE_SENT,
    "failed": AuditEventType.DEMO_CLOSE_SEND_FAILED,
    "cancelled": AuditEventType.DEMO_CLOSE_TARGETS_CANCELLED,
    "refused": AuditEventType.DEMO_CLOSE_REFUSED,
    "stuck": AuditEventType.DEMO_CLOSE_STUCK,
    "unstuck": AuditEventType.DEMO_CLOSE_STUCK,
}
CloseEvent = Literal["sent", "failed", "cancelled", "refused", "stuck", "unstuck"]
_STUCK_STATE = {"stuck": "started", "unstuck": "cleared"}
_GOVERNED_DEMO_POLICY = "governed-blofin-demo/v1"
_LIST_LIMIT = 50


@dataclass(frozen=True, slots=True)
class DemoCloseState:
    status: DemoCloseStatus = "none"
    reason: str | None = None
    sequence: int = 0
    # Sends of THIS request: accepted by BloFin, or raised (refused or unknown outcome).
    # A new request starts at zero, whatever earlier requests sent.
    attempts: int = 0
    sent_ids: frozenset[str] = frozenset()
    # Resting target orders any owner close of this trade cancelled (all requests).
    cancelled_resting: frozenset[str] = frozenset()
    # When the open request last became unable to send (position mismatch, or a target
    # that would not cancel) and has stayed so since; None while it can send. Read from
    # the stored ``demo_close_stuck`` events, so a worker restart does not reset it.
    stuck_since: datetime | None = None
    # Stuck spells this request has started (open one included); capped by the worker.
    stuck_spells: int = 0

    @property
    def open(self) -> bool:
        """The bot should close this trade (requested, or sent and not yet closed)."""

        return self.status in ("requested", "sent")


def _sequence(metadata: object) -> int:
    try:
        return int(str(metadata.get("sequence")))  # type: ignore[attr-defined]
    except (AttributeError, TypeError, ValueError):
        return 0


def demo_close_state(
    session: Session, *, organization_id: UUID, command_id: UUID
) -> DemoCloseState:
    """The latest request for this command and what became of it."""

    stored = session.execute(
        select(AuditLog.action, AuditLog.redacted_metadata, AuditLog.event_at).where(
            AuditLog.organization_id == organization_id,
            AuditLog.resource_type == RESOURCE_TYPE,
            AuditLog.resource_id == str(command_id),
            AuditLog.action.in_(_EVENTS),
        )
    ).all()
    rows = [(action, meta) for action, meta, _ in stored]
    cancelled = frozenset(
        str(order_id)
        for action, meta in rows
        if action == AuditEventType.DEMO_CLOSE_TARGETS_CANCELLED
        for order_id in _strings(meta, "order_ids")
    )
    sequence = max(
        (_sequence(meta) for action, meta in rows if action == AuditEventType.DEMO_CLOSE_REQUESTED),
        default=0,
    )
    if sequence == 0:
        return DemoCloseState(cancelled_resting=cancelled)
    current = [(action, meta) for action, meta in rows if _sequence(meta) == sequence]
    for action, meta in current:
        if action == AuditEventType.DEMO_CLOSE_REFUSED:
            reason = meta.get("reason") if isinstance(meta, dict) else None
            return DemoCloseState(
                "refused", str(reason or "refused")[:80], sequence, cancelled_resting=cancelled
            )
    sent = [meta for action, meta in current if action == AuditEventType.DEMO_CLOSE_SENT]
    failed = sum(1 for action, _ in current if action == AuditEventType.DEMO_CLOSE_SEND_FAILED)
    stuck = [
        (meta, at)
        for action, meta, at in stored
        if action == AuditEventType.DEMO_CLOSE_STUCK and _sequence(meta) == sequence
    ]
    return DemoCloseState(
        "sent" if sent else "requested",
        None,
        sequence,
        attempts=len(sent) + failed,
        sent_ids=frozenset(i for meta in sent for i in _strings(meta, "client_order_ids")),
        cancelled_resting=cancelled,
        stuck_since=_stuck_since(stuck),
        stuck_spells=sum(1 for meta, _ in stuck if _stuck_state(meta) == "started"),
    )


def _stuck_since(events: list[tuple[object, datetime | None]]) -> datetime | None:
    """Start of the open stuck spell of one request, from its ``demo_close_stuck`` events.

    ``started`` and ``cleared`` alternate (each is recorded only in the other state), so a
    spell is open while there is one more ``started`` than ``cleared``; it began at the
    latest ``started``. An event without a readable time counts as no open spell.
    """

    started = [at for meta, at in events if _stuck_state(meta) == "started"]
    cleared = sum(1 for meta, _ in events if _stuck_state(meta) == "cleared")
    if len(started) <= cleared or any(at is None for at in started):
        return None
    latest = max(at for at in started if at is not None)
    return latest if latest.tzinfo is not None else latest.replace(tzinfo=UTC)


def _stuck_state(metadata: object) -> str | None:
    value = metadata.get("state") if isinstance(metadata, dict) else None
    return str(value) if value is not None else None


def _strings(metadata: object, key: str) -> tuple[str, ...]:
    values = metadata.get(key) if isinstance(metadata, dict) else None
    return tuple(str(v) for v in values) if isinstance(values, list) else ()


def record_demo_close_event(
    session: Session,
    *,
    command: ExecutionCommand,
    event: CloseEvent,
    at: datetime,
    reason: str | None = None,
    client_order_ids: tuple[str, ...] = (),
    order_ids: tuple[str, ...] = (),
) -> bool:
    """Worker side, for the open request: a close BloFin accepted (once per client id),
    a send that raised (each time), resting targets cancelled for it, the refusal (once),
    or the start (``stuck``) and end (``unstuck``) of a spell in which it could not be
    sent, each once per spell. Sends of both kinds count toward this request's attempt cap.
    """

    state = demo_close_state(
        session, organization_id=command.organization_id, command_id=command.id
    )
    if not state.open:
        return False
    if event == "sent" and set(client_order_ids) <= state.sent_ids:
        return False
    if event == "cancelled" and not order_ids:
        return False
    if event in _STUCK_STATE and (event == "stuck") == (state.stuck_since is not None):
        return False  # already stuck, or nothing to clear
    _audit(
        session,
        event=_EVENT_OF[event],
        command_id=command.id,
        organization_id=command.organization_id,
        user_id=command.user_id,
        actor=ActorType.SYSTEM,
        at=at,
        metadata={
            "operation": f"governed_demo_close_{event}",
            "sequence": state.sequence,
            **({"attempt": state.attempts + 1} if event in ("sent", "failed") else {}),
            **({"reason": reason} if reason else {}),
            **({"state": _STUCK_STATE[event]} if event in _STUCK_STATE else {}),
            **({"client_order_ids": list(client_order_ids)} if client_order_ids else {}),
            **({"order_ids": list(order_ids)} if order_ids else {}),
        },
    )
    return True


def _audit(
    session: Session,
    *,
    event: AuditEventType,
    command_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    actor: ActorType,
    at: datetime | None,
    metadata: dict[str, object],
) -> None:
    sequence = metadata.get("sequence")
    AuditService(session, strict_mode=True).record(
        AuditRecordCreate(
            request_id=f"{command_id}:{event.value}:{sequence}:{metadata.get('attempt', 0)}"[:64],
            trace_id=str(command_id),
            event_type=event,
            resource_type=RESOURCE_TYPE,
            resource_id=str(command_id),
            actor_type=actor,
            organization_id=organization_id,
            user_id=user_id,
            timestamp=at,
            metadata=metadata,
        )
    )


def _governed_scope(settings: Settings, organization_id: UUID) -> tuple[UUID, UUID, UUID] | None:
    try:
        scope = (
            UUID(settings.governed_blofin_demo_organization_id),
            UUID(settings.governed_blofin_demo_user_id),
            UUID(settings.governed_blofin_demo_account_id),
        )
    except (TypeError, ValueError):
        return None
    return scope if scope[0] == organization_id else None


def _open_ladder_trades(
    session: Session, settings: Settings, organization_id: UUID, command_id: UUID | None = None
) -> list[tuple[JournalTrade, ExecutionCommand]]:
    scope = _governed_scope(settings, organization_id)
    if scope is None:
        return []
    query = (
        select(JournalTrade, ExecutionCommand, TradePlanRevision.semantic_payload)
        .join(ExecutionCommand, ExecutionCommand.id == JournalTrade.execution_lifecycle_id)
        .join(TradePlanRevision, TradePlanRevision.id == ExecutionCommand.revision_id)
        .where(
            JournalTrade.organization_id == scope[0],
            JournalTrade.status == JournalTradeStatus.OPEN,
            ExecutionCommand.organization_id == scope[0],
            ExecutionCommand.user_id == scope[1],
            ExecutionCommand.account_id == scope[2],
            TradePlanRevision.execution_venue == BLOFIN_DEMO_VENUE,
            TradePlanRevision.execution_policy_version == _GOVERNED_DEMO_POLICY,
        )
        .order_by(JournalTrade.entry_time, JournalTrade.id)
        .limit(_LIST_LIMIT)
    )
    if command_id is not None:
        query = query.where(ExecutionCommand.id == command_id)
    trades: list[tuple[JournalTrade, ExecutionCommand]] = []
    for trade, command, payload in session.execute(query).all():
        risk = payload.get("risk_and_exits") if isinstance(payload, dict) else None
        if isinstance(risk, dict) and is_ladder_payload(risk):
            trades.append((trade, command))
    return trades


def _item(trade: JournalTrade, command: ExecutionCommand, state: DemoCloseState) -> DemoCloseTrade:
    return DemoCloseTrade(
        command_id=command.id,
        journal_trade_id=trade.id,
        symbol=trade.symbol,
        direction=trade.direction.value,
        entry_price=trade.entry_price,
        entry_time=trade.entry_time,
        close_status=state.status,
        close_reason=state.reason,
    )


def list_demo_close_trades(
    session: Session, settings: Settings, *, organization_id: UUID
) -> DemoCloseTradesView:
    enabled = partial_exits_enabled(settings, BLOFIN_DEMO_VENUE)
    items = [
        _item(
            trade,
            command,
            demo_close_state(session, organization_id=organization_id, command_id=command.id),
        )
        for trade, command in _open_ladder_trades(session, settings, organization_id)
    ]
    return DemoCloseTradesView(enabled=enabled, items=items)


def request_demo_close(
    session: Session,
    settings: Settings,
    tenant: TenantContext,
    *,
    command_id: UUID | None = None,
) -> list[DemoCloseTrade]:
    """Record the owner's close request for one open trade (or every one). Idempotent.

    The caller has checked the owner role and refused guests; the caller commits.
    """

    if not partial_exits_enabled(settings, BLOFIN_DEMO_VENUE):
        raise ConflictError(
            "The bot cannot close demo trades while demo partial exits are off.",
            details={"reason": "demo_partial_exits_disabled"},
        )
    trades = _open_ladder_trades(session, settings, tenant.organization_id, command_id)
    if command_id is not None and not trades:
        raise NotFoundError("No open bot demo trade with that id.")
    items: list[DemoCloseTrade] = []
    for trade, command in trades:
        state = open_demo_close_request(
            session, command=command, symbol=trade.symbol, user_id=tenant.user_id
        )
        items.append(_item(trade, command, state))
    return items


def open_demo_close_request(
    session: Session,
    *,
    command: ExecutionCommand,
    symbol: str,
    user_id: UUID,
    actor: ActorType = ActorType.USER,
    at: datetime | None = None,
    extra: dict[str, object] | None = None,
) -> DemoCloseState:
    """Record a close request for this trade unless one is already open (no-op then).

    The caller has checked the owner, the governed demo scope and that the trade is an
    open ladder trade; the caller commits. ``extra`` lands in the event metadata (the
    Telegram update id, or the close-at-level request that triggered it)."""

    state = demo_close_state(
        session, organization_id=command.organization_id, command_id=command.id
    )
    if state.open:
        return state
    state = DemoCloseState("requested", None, state.sequence + 1)
    _audit(
        session,
        event=AuditEventType.DEMO_CLOSE_REQUESTED,
        command_id=command.id,
        organization_id=command.organization_id,
        user_id=user_id,
        actor=actor,
        at=at,
        metadata={
            "operation": "governed_demo_close_requested",
            "sequence": state.sequence,
            "symbol": symbol,
            **(extra or {}),
        },
    )
    return state

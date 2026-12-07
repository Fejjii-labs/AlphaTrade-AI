"""Owner stop moves and close-at-level requests for open governed demo ladder trades.

Plan: docs/plans/2026-12-07-telegram-control-gate.md, A3. Like the owner "Close now"
(``demo_close_requests``) these are durable intent, recorded as audit events on the
trade's execution command (resource ``governed_demo_close``); no venue call is made
here. The worker's ladder step applies them:

- ``demo_stop_move_requested`` (``stop`` price, or ``breakeven``): the step records an
  owner stop move (key ``owner:<sequence>``) when it **tightens** the current stop; a
  looser or equal level is never applied (the ladder refuses widening by design). The
  BloFin backup stop then follows, only tightening.
- ``demo_close_at_requested`` (``level`` + ``direction``; ``level`` null cancels): each
  step compares the mark with the latest request; once the mark reaches it, the step
  opens an owner close request (``demo_close_requested`` with ``close_at_sequence``) and
  closes in the same step. One close request per close-at request, so a refused close
  is never re-requested every cycle.

Each event carries an optional ``source_key`` (the Telegram update), so a replayed
message records nothing twice. Only the caller checks the owner and the governed scope.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AuditLog, ExecutionCommand
from app.schemas.audit import AuditRecordCreate
from app.schemas.common import ActorType, AuditEventType
from app.services.audit_service import AuditService
from app.services.demo_close_requests import RESOURCE_TYPE, open_demo_close_request
from app.services.partial_exits.demo import OWNER_MOVE_PREFIX

CloseAtDirection = Literal["above", "below"]
# The ladder's answer to a stop move it did not apply is stored as one more event of the
# request's own type (no new audit event type, so no schema or API contract change).
SKIPPED_OPERATION = "governed_demo_stop_move_skipped"
_SCAN_LIMIT = 200


@dataclass(frozen=True, slots=True)
class OwnerStopRequest:
    sequence: int
    stop: Decimal | None  # None with ``breakeven``
    breakeven: bool
    requested_at: datetime


@dataclass(frozen=True, slots=True)
class CloseAtRequest:
    sequence: int
    level: Decimal
    direction: CloseAtDirection
    requested_at: datetime

    def reached(self, mark: Decimal) -> bool:
        return mark >= self.level if self.direction == "above" else mark <= self.level


def _events(
    session: Session, *, organization_id: UUID, command_id: UUID, action: AuditEventType
) -> list[tuple[dict[str, object], datetime]]:
    rows = session.execute(
        select(AuditLog.redacted_metadata, AuditLog.event_at)
        .where(
            AuditLog.organization_id == organization_id,
            AuditLog.resource_type == RESOURCE_TYPE,
            AuditLog.resource_id == str(command_id),
            AuditLog.action == action,
        )
        .order_by(AuditLog.event_at)
        .limit(_SCAN_LIMIT)
    ).all()
    return [(meta if isinstance(meta, dict) else {}, _aware(at)) for meta, at in rows]


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)


def _int(value: object) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return 0


def _decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() and parsed > 0 else None


def owner_stop_requests(
    session: Session, *, organization_id: UUID, command_id: UUID
) -> tuple[OwnerStopRequest, ...]:
    """Every readable stop move request of this trade, oldest first."""

    found: list[OwnerStopRequest] = []
    for meta, at in _events(
        session,
        organization_id=organization_id,
        command_id=command_id,
        action=AuditEventType.DEMO_STOP_MOVE_REQUESTED,
    ):
        if meta.get("operation") == SKIPPED_OPERATION:
            continue  # the ladder's answer to a request, not a request
        sequence = _int(meta.get("sequence"))
        breakeven = meta.get("breakeven") is True
        stop = None if breakeven else _decimal(meta.get("stop"))
        if sequence <= 0 or (not breakeven and stop is None):
            continue
        found.append(OwnerStopRequest(sequence, stop, breakeven, at))
    return tuple(sorted(found, key=lambda item: item.sequence))


def close_at_request(
    session: Session, *, organization_id: UUID, command_id: UUID
) -> CloseAtRequest | None:
    """The latest close-at-level request, or None (none, cancelled, or already used)."""

    events = _events(
        session,
        organization_id=organization_id,
        command_id=command_id,
        action=AuditEventType.DEMO_CLOSE_AT_REQUESTED,
    )
    if not events:
        return None
    meta, at = max(events, key=lambda item: _int(item[0].get("sequence")))
    level = _decimal(meta.get("level"))
    direction = meta.get("direction")
    sequence = _int(meta.get("sequence"))
    if level is None or direction not in ("above", "below") or sequence <= 0:
        return None
    if _close_at_used(session, organization_id, command_id, sequence):
        return None
    return CloseAtRequest(sequence, level, direction, at)


def _close_at_used(session: Session, organization_id: UUID, command_id: UUID, seq: int) -> bool:
    return any(
        _int(meta.get("close_at_sequence")) == seq
        for meta, _ in _events(
            session,
            organization_id=organization_id,
            command_id=command_id,
            action=AuditEventType.DEMO_CLOSE_REQUESTED,
        )
    )


def _replayed(
    session: Session, command: ExecutionCommand, action: AuditEventType, source_key: str | None
) -> dict[str, object] | None:
    if not source_key:
        return None
    for meta, _ in _events(
        session,
        organization_id=command.organization_id,
        command_id=command.id,
        action=action,
    ):
        if meta.get("source_key") == source_key:
            return meta
    return None


def _record(
    session: Session,
    *,
    command: ExecutionCommand,
    action: AuditEventType,
    user_id: UUID,
    metadata: dict[str, object],
) -> None:
    AuditService(session, strict_mode=True).record(
        AuditRecordCreate(
            request_id=f"{command.id}:{action.value}:{metadata['sequence']}"[:64],
            trace_id=str(command.id),
            event_type=action,
            resource_type=RESOURCE_TYPE,
            resource_id=str(command.id),
            actor_type=ActorType.USER,
            organization_id=command.organization_id,
            user_id=user_id,
            metadata=metadata,
        )
    )


def _next_sequence(session: Session, command: ExecutionCommand, action: AuditEventType) -> int:
    events = _events(
        session, organization_id=command.organization_id, command_id=command.id, action=action
    )
    return max((_int(meta.get("sequence")) for meta, _ in events), default=0) + 1


def request_owner_stop_move(
    session: Session,
    *,
    command: ExecutionCommand,
    user_id: UUID,
    stop: Decimal | None = None,
    breakeven: bool = False,
    source_key: str | None = None,
) -> int:
    """Record a stop move request (a price, or break-even). Returns its sequence; a
    replay of the same ``source_key`` returns the earlier one. The caller commits."""

    if breakeven == (stop is not None):
        raise ValueError("Give either a stop price or break-even.")
    if stop is not None and (not stop.is_finite() or stop <= 0):
        raise ValueError("The stop must be a positive price.")
    action = AuditEventType.DEMO_STOP_MOVE_REQUESTED
    earlier = _replayed(session, command, action, source_key)
    if earlier is not None:
        return _int(earlier.get("sequence"))
    sequence = _next_sequence(session, command, action)
    _record(
        session,
        command=command,
        action=action,
        user_id=user_id,
        metadata={
            "operation": "governed_demo_stop_move_requested",
            "sequence": sequence,
            "breakeven": breakeven,
            "stop": None if stop is None else str(stop),
            **({"source_key": source_key} if source_key else {}),
        },
    )
    return sequence


def request_close_at(
    session: Session,
    *,
    command: ExecutionCommand,
    user_id: UUID,
    level: Decimal | None,
    direction: CloseAtDirection | None = None,
    source_key: str | None = None,
) -> int:
    """Record a close-at-level request (``level`` None cancels the open one). Returns its
    sequence; a replayed ``source_key`` returns the earlier one. The caller commits."""

    if level is not None and (direction not in ("above", "below") or level <= 0):
        raise ValueError("A close level needs a positive price and a direction.")
    action = AuditEventType.DEMO_CLOSE_AT_REQUESTED
    earlier = _replayed(session, command, action, source_key)
    if earlier is not None:
        return _int(earlier.get("sequence"))
    sequence = _next_sequence(session, command, action)
    _record(
        session,
        command=command,
        action=action,
        user_id=user_id,
        metadata={
            "operation": "governed_demo_close_at_requested",
            "sequence": sequence,
            "level": None if level is None else str(level),
            "direction": None if level is None else direction,
            **({"source_key": source_key} if source_key else {}),
        },
    )
    return sequence


def trigger_close_at(
    session: Session,
    *,
    command: ExecutionCommand,
    request: CloseAtRequest,
    mark: Decimal,
    at: datetime,
    symbol: str = "",
) -> bool:
    """Worker side: the mark reached the level. Opens the owner close request once for
    this close-at request (no-op when a close is already open). The caller commits."""

    if not request.reached(mark):
        return False
    if _close_at_used(session, command.organization_id, command.id, request.sequence):
        return False
    state = open_demo_close_request(
        session,
        command=command,
        symbol=symbol,
        user_id=command.user_id,
        actor=ActorType.SYSTEM,
        at=at,
        extra={
            "close_at_sequence": request.sequence,
            "close_at_level": str(request.level),
            "mark": str(mark),
        },
    )
    return state.open


def owner_stop_skips(
    session: Session, *, organization_id: UUID, command_id: UUID
) -> dict[int, str]:
    """Request sequence -> reason the ladder did not apply it (already told to the owner)."""

    skips: dict[int, str] = {}
    for meta, _ in _events(
        session,
        organization_id=organization_id,
        command_id=command_id,
        action=AuditEventType.DEMO_STOP_MOVE_REQUESTED,
    ):
        if meta.get("operation") == SKIPPED_OPERATION and _int(meta.get("sequence")) > 0:
            skips[_int(meta.get("sequence"))] = str(meta.get("reason") or "not_applied")
    return skips


def record_owner_stop_skip(
    session: Session,
    *,
    command: ExecutionCommand,
    request: OwnerStopRequest,
    reason: str,
    detail: str,
    at: datetime | None = None,
) -> bool:
    """Worker side: the ladder will not apply this request. Recorded once per request;
    False when it already was. The caller commits and sends the follow-up."""

    if request.sequence in owner_stop_skips(
        session, organization_id=command.organization_id, command_id=command.id
    ):
        return False
    AuditService(session, strict_mode=True).record(
        AuditRecordCreate(
            request_id=f"{command.id}:{AuditEventType.DEMO_STOP_MOVE_REQUESTED.value}:"
            f"{request.sequence}:skipped"[:64],
            trace_id=str(command.id),
            event_type=AuditEventType.DEMO_STOP_MOVE_REQUESTED,
            resource_type=RESOURCE_TYPE,
            resource_id=str(command.id),
            actor_type=ActorType.SYSTEM,
            organization_id=command.organization_id,
            user_id=command.user_id,
            timestamp=at,
            metadata={
                "operation": SKIPPED_OPERATION,
                "sequence": request.sequence,
                "reason": reason,
                "detail": detail[:200],
            },
        )
    )
    return True


def pending_owner_stop_request(
    session: Session, *, command: ExecutionCommand, applied_keys: frozenset[str]
) -> OwnerStopRequest | None:
    """The latest owner stop request the ladder has neither applied nor skipped yet."""

    skipped = owner_stop_skips(
        session, organization_id=command.organization_id, command_id=command.id
    )
    waiting = [
        request
        for request in owner_stop_requests(
            session, organization_id=command.organization_id, command_id=command.id
        )
        if f"{OWNER_MOVE_PREFIX}{request.sequence}" not in applied_keys
        and request.sequence not in skipped
    ]
    return waiting[-1] if waiting else None


@dataclass(frozen=True, slots=True)
class LadderStopTerms:
    """What the ladder itself uses for this trade's stop: the tick and break-even level."""

    tick_size: Decimal
    breakeven: Decimal


def ladder_stop_terms(session: Session, *, command: ExecutionCommand) -> LadderStopTerms | None:
    """The ladder's tick size and break-even price (``breakeven_stop``: entry plus costs,
    the function the ladder's own break-even move uses), from the trade's stored plan and
    Journal row. None when the plan is not a readable ladder."""

    from app.db.models import JournalTrade, TradePlanRevision
    from app.services.journal_trade_service import coins_per_contract
    from app.services.partial_exits.paper_terms import (
        PartialExitTerms,
        parse_partial_exit_terms,
    )
    from app.services.partial_exits.position import breakeven_stop

    plan = session.get(TradePlanRevision, command.revision_id)
    trade = session.scalar(
        select(JournalTrade).where(JournalTrade.execution_lifecycle_id == command.id)
    )
    if plan is None or trade is None or trade.entry_price is None:
        return None
    payload = plan.semantic_payload
    size = _decimal(trade.size)
    if not isinstance(payload, dict) or size is None:
        return None
    terms = parse_partial_exit_terms(
        payload,
        direction=trade.direction,
        entry_price=trade.entry_price,
        position_size=size / coins_per_contract(plan),
    )
    if not isinstance(terms, PartialExitTerms):
        return None
    level = breakeven_stop(
        direction=terms.direction,
        entry_price=terms.entry_price,
        cost_per_unit=terms.cost_per_unit,
        tick_size=terms.tick_size,
    )
    return LadderStopTerms(tick_size=terms.tick_size, breakeven=level)

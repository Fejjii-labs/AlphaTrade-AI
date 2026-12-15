"""The record and the Telegram pages of a Nested limit entry on the governed BloFin demo.

Each limit entry writes at most one audit event per step (``resource_type``
``demo_limit_entry``, the command id as ``resource_id``), so the fill rate and fees can be
compared with the lab later (``docs/blofin_limit_entries.md``):

- ``limit_entry_placed``: BloFin shows the order resting (price, rest end);
- ``limit_entry_cancel_requested``: the bot asked BloFin to cancel it, and why (stored
  before the cancel goes out, so a restart keeps the reason);
- ``limit_entry_filled``: the first fill seen (price, size, fee, partial, after expiry);
- ``limit_entry_unfilled``: BloFin shows it cancelled with nothing filled (no trade).

A page goes out only with the event that is new in this transaction (sent after commit), so
a restart or a second reconcile never sends it twice. Plain text, no ids.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import AuditLog, ExecutionCommand
from app.providers.exchange.governed_blofin_limit import VenueLimit
from app.schemas.trade_plan import EntrySide, TradePlanRevision

logger = logging.getLogger(__name__)

RESOURCE = "demo_limit_entry"
PLACED = "limit_entry_placed"
CANCEL_REQUESTED = "limit_entry_cancel_requested"
FILLED = "limit_entry_filled"
UNFILLED = "limit_entry_unfilled"

# Why the bot cancelled a resting limit entry (owner-facing words).
CANCEL_WORDS = {
    "expired": "the signal expired",
    "kill_switch_active": "the kill switch is on",
    "daily_loss_lock": "the daily loss limit was reached",
    "worker_paused": "the bot is paused",
    "hold_state_unavailable": "the bot could not read its safety state",
    "limit_entry_disabled": "limit entries were switched off",
    "partial_fill": "part of it filled; the rest is cancelled",
}


def recorded(session: Session, command: ExecutionCommand, operation: str) -> dict[str, Any] | None:
    """The stored metadata of this step for this command, or None."""

    row = session.scalar(
        select(AuditLog.redacted_metadata)
        .where(
            AuditLog.organization_id == command.organization_id,
            AuditLog.resource_type == RESOURCE,
            AuditLog.resource_id == str(command.id),
            AuditLog.redacted_metadata["operation"].as_string() == operation,
        )
        .limit(1)
    )
    return None if row is None else dict(row)


def record_once(
    session: Session,
    settings: Settings,
    command: ExecutionCommand,
    plan: TradePlanRevision,
    limit: VenueLimit,
    operation: str,
    **metadata: str,
) -> bool:
    """Store one step (once per command) and queue its page. True when newly stored."""

    from app.schemas.audit import AuditRecordCreate
    from app.schemas.common import AuditEventType
    from app.services.audit_service import AuditService

    if recorded(session, command, operation) is not None:
        return False
    AuditService(session).record(
        AuditRecordCreate(
            request_id=f"le:{operation[:24]}:{command.id}",
            trace_id=f"le:{operation[:24]}:{command.id}",
            event_type=AuditEventType.DEMO_LIFECYCLE_RECONCILED,
            resource_type=RESOURCE,
            action=operation,
            user_id=command.user_id,
            organization_id=command.organization_id,
            resource_id=str(command.id),
            metadata={
                "operator_job": "governed_demo_reconcile_pending",
                "operation": operation,
                "instrument": plan.execution_instrument,
                "limit_price": str(limit.price),
                "rest_until": limit.rest_until.isoformat(),
                **metadata,
            },
        )
    )
    text = page_text(operation, plan, limit, metadata)
    if text is not None:
        _queue_page(session, settings, command, operation, text)
    return True


def page_text(
    operation: str, plan: TradePlanRevision, limit: VenueLimit, metadata: dict[str, str]
) -> str | None:
    """The owner's short message for a step, or None (a cancel request has none)."""

    from app.services.demo_trade_telegram import _coin, _price

    what = (
        f"{_coin(plan.execution_instrument)} "
        f"{'long' if plan.side is EntrySide.BUY else 'short'} at {_price(limit.price)}"
    )
    if operation == PLACED:
        until = limit.rest_until.strftime("%d %b %H:%M UTC")
        return f"Limit entry placed: {what}. It rests on BloFin until {until}."
    if operation == FILLED:
        average = metadata.get("average_price")
        at = "" if not average else f", filled at {_price(Decimal(average))}"
        part = " (part of it; the rest is cancelled)" if metadata.get("partial") == "true" else ""
        return f"Limit entry filled: {what}{at}{part}."
    if operation == UNFILLED:
        reason = metadata.get("reason", "")
        if reason == "expired":
            return f"Limit entry expired unfilled: {what}. No trade."
        words = CANCEL_WORDS.get(reason, "it was cancelled on BloFin")
        return f"Limit entry cancelled unfilled: {what} ({words}). No trade."
    return None


def _queue_page(
    session: Session, settings: Settings, command: ExecutionCommand, operation: str, text: str
) -> None:
    """Sent after commit on the trade-update switch (Settings -> Alerts). Fail-soft, except a
    database error: it aborted the trading transaction, so it must not be swallowed."""

    try:
        from app.core.guest_sandbox import organization_is_guest
        from app.services.demo_ladder_telegram import DEMO_TRADE_UPDATE, demo_ladder_pages_enabled
        from app.services.notifications.message_switches import telegram_message_switched_on
        from app.services.paper_exit_monitor import ExitMonitorAlert
        from app.services.safety_alerts import queue_safety_alert

        if (
            not demo_ladder_pages_enabled(settings)
            or organization_is_guest(session, command.organization_id)
            or not telegram_message_switched_on(session, command.organization_id, DEMO_TRADE_UPDATE)
        ):
            return
        queue_safety_alert(
            session,
            settings,
            ExitMonitorAlert(
                code=DEMO_TRADE_UPDATE,
                severity="info",
                message=text,
                fields={"dedup_key": f"{DEMO_TRADE_UPDATE}:{command.id}:{operation}"},
                telegram_verbatim=True,
                background=True,
            ),
        )
    except SQLAlchemyError:
        raise
    except Exception:
        logger.warning("demo_limit_entry_page_failed command_id=%s", command.id, exc_info=True)

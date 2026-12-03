"""On/off switches for the Telegram messages sent on the safety-alert path.

Trade opened, trade closed, take-profit and stop updates, daily summary, SFP setup and
loss review messages go to the server-configured Telegram chat. Each can be switched
off in Settings -> Alerts.
Every switch defaults to ON, so nothing changes until someone turns one off.
Safety alerts have no switch.

Storage: the switches live in the existing ``user_notification_preferences.
telegram_policy`` JSON column under the reserved key ``message_switches``, next to
(not inside) the set-up alert policy. Only ``NotificationPreferencesService`` reads
or writes that column; it splits the key off before validating the policy, so the
user's set-up alert policy is stored and evaluated exactly as before.

The messages go to one shared chat per server, so the check is per organization:
a message is suppressed when any preference row of the organization switched it off.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import UserNotificationPreferences
from app.schemas.notifications import TelegramMessageSwitches

STORAGE_KEY = "message_switches"

# safety-alert code -> switch field
SWITCH_FOR_CODE: dict[str, str] = {
    "demo_trade_opened": "trade_opened",
    "demo_trade_closed": "trade_closed",
    "demo_trade_update": "trade_updates",
    "demo_daily_summary": "daily_summary",
    "sfp_spotter_setup": "sfp_setup",
    "loss_review_weekly": "weekly_loss_review",
    "loss_review_daily": "daily_loss_review",
}
# Switches that default OFF: sent only when a preference row of the organization turned it on.
DEFAULT_OFF = frozenset({"daily_loss_review"})


def split_stored_policy(
    raw: Mapping[str, Any] | None,
) -> tuple[dict[str, Any] | None, TelegramMessageSwitches]:
    """Split the stored column into (policy dict or None, switches)."""

    if not raw:
        return None, TelegramMessageSwitches()
    data = dict(raw)
    stored = data.pop(STORAGE_KEY, None)
    switches = (
        TelegramMessageSwitches.model_validate(stored)
        if isinstance(stored, Mapping)
        else TelegramMessageSwitches()
    )
    return (data or None), switches


def join_stored_policy(
    policy: Mapping[str, Any] | None, switches: TelegramMessageSwitches
) -> dict[str, Any] | None:
    """Build the column value; all-default switches are not stored."""

    data = dict(policy) if policy else {}
    if switches != TelegramMessageSwitches():
        data[STORAGE_KEY] = switches.model_dump(mode="json")
    return data or None


def telegram_message_switched_on(session: Session, organization_id: UUID, code: str) -> bool:
    """False when a preference row of this organization switched ``code`` off. A switch
    that defaults off (``DEFAULT_OFF``) is the other way round: true only when a row
    turned it on."""

    field = SWITCH_FOR_CODE.get(code)
    if field is None:
        return True  # safety alerts and other codes have no switch
    rows = session.scalars(
        select(UserNotificationPreferences.telegram_policy).where(
            UserNotificationPreferences.organization_id == organization_id
        )
    ).all()
    if field in DEFAULT_OFF:
        return any(
            getattr(split_stored_policy(raw if isinstance(raw, Mapping) else None)[1], field)
            for raw in rows
        )
    for raw in rows:
        _, switches = split_stored_policy(raw if isinstance(raw, Mapping) else None)
        if not getattr(switches, field):
            return False
    return True

"""Latest balance of the owner's LIVE BloFin account (read-only, real money).

``GET /api/v1/account/balance`` returns ``totalEquity`` (USD) and ``details``, one row
per currency. Only BloFin's own figures are kept, as exact decimal strings. A missing
or malformed figure is stored as None, never as zero.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import BloFinLiveAccountSnapshot

# BloFin field names per currency row, and the name each is stored under.
_ROW_FIELDS = {
    "balance": ("balance",),
    "available": ("available", "availBal"),
    "equity": ("equity", "eq"),
    "frozen": ("frozen",),
    "unrealized_pnl": ("isolatedUnrealizedPnl", "unrealizedPnl", "upl"),
}
_MAX_ROWS = 50


class LiveBalanceError(ValueError):
    """The balance response does not have the documented shape."""


def _number(value: Any) -> str | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    return format(number, "f") if number.is_finite() else None


def parse_live_balance(data: Any) -> tuple[str | None, list[dict[str, str | None]]]:
    """(total equity in USD, per-currency rows). Raises on an undocumented shape."""
    wrapper = data[0] if isinstance(data, list) and len(data) == 1 else data
    if not isinstance(wrapper, dict) or not isinstance(wrapper.get("details"), list):
        raise LiveBalanceError("BloFin balance response has no details list.")
    rows: list[dict[str, str | None]] = []
    for row in wrapper["details"][:_MAX_ROWS]:
        if not isinstance(row, dict):
            raise LiveBalanceError("BloFin balance row is not an object.")
        asset = row.get("currency", row.get("ccy"))
        if not isinstance(asset, str) or not asset.strip() or len(asset) > 20:
            raise LiveBalanceError("BloFin balance row has no currency.")
        parsed: dict[str, str | None] = {"asset": asset.strip().upper()}
        for name, keys in _ROW_FIELDS.items():
            parsed[name] = next((_number(row[k]) for k in keys if k in row), None)
        rows.append(parsed)
    return _number(wrapper.get("totalEquity")), rows


def store_live_balance(
    session: Session,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    captured_at: datetime,
    total_equity_usd: str | None,
    balances: list[dict[str, str | None]],
) -> BloFinLiveAccountSnapshot:
    row = latest_live_balance(session, organization_id=organization_id, user_id=user_id)
    if row is None:
        row = BloFinLiveAccountSnapshot(organization_id=organization_id, user_id=user_id)
        session.add(row)
    row.captured_at = captured_at
    row.total_equity_usd = total_equity_usd
    row.balances = balances
    session.flush()
    return row


def latest_live_balance(
    session: Session, *, organization_id: uuid.UUID, user_id: uuid.UUID
) -> BloFinLiveAccountSnapshot | None:
    return session.scalar(
        select(BloFinLiveAccountSnapshot).where(
            BloFinLiveAccountSnapshot.organization_id == organization_id,
            BloFinLiveAccountSnapshot.user_id == user_id,
        )
    )

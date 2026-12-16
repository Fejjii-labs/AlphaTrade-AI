"""Latest balance of the owner's LIVE BloFin account (read-only, real money).

``GET /api/v1/account/balance`` returns ``totalEquity`` (USD) and ``details``, one row
per currency. Only BloFin's own figures are kept, as exact decimal strings. A missing
or malformed figure is stored as None, never as zero.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, get_args

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import BloFinLiveAccountSnapshot
from app.providers.exchange.errors import (
    ExchangeAuthError,
    ExchangeRateLimitError,
    ExchangeUnavailableError,
)
from app.schemas.live_mirror import LiveAccountBalance, LiveBalanceErrorToken, LiveBalanceRow

# Fixed error tokens stored on the snapshot row. Exception text is never stored.
BALANCE_ERRORS: tuple[str, ...] = get_args(LiveBalanceErrorToken)
# Figures older than this many journal intervals are reported stale.
STALE_AFTER_INTERVALS = 2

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


def balance_error_token(exc: BaseException) -> LiveBalanceErrorToken:
    """A fixed token for a failed balance read. The exception's text is never kept."""
    if isinstance(exc, ExchangeAuthError):
        return "auth_rejected"
    if isinstance(exc, ExchangeRateLimitError | ExchangeUnavailableError):
        return "venue_unavailable"
    if isinstance(exc, LiveBalanceError):
        return "unexpected_response"
    return "read_error"


def _owner_row(
    session: Session, organization_id: uuid.UUID, user_id: uuid.UUID
) -> BloFinLiveAccountSnapshot:
    row = latest_live_balance(session, organization_id=organization_id, user_id=user_id)
    if row is None:
        row = BloFinLiveAccountSnapshot(
            organization_id=organization_id, user_id=user_id, balances=[]
        )
        session.add(row)
    return row


def store_live_balance(
    session: Session,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    captured_at: datetime,
    total_equity_usd: str | None,
    balances: list[dict[str, str | None]],
) -> BloFinLiveAccountSnapshot:
    """A good read: new figures, and the latest attempt is 'ok'."""
    row = _owner_row(session, organization_id, user_id)
    row.captured_at = captured_at
    row.total_equity_usd = total_equity_usd
    row.balances = balances
    row.last_attempt_at = captured_at
    row.last_read_status = "ok"
    row.last_error = None
    session.flush()
    return row


def record_live_balance_failure(
    session: Session,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    attempted_at: datetime,
    error: LiveBalanceErrorToken,
) -> BloFinLiveAccountSnapshot:
    """A failed read (or no read, the key was refused): figures and captured_at stay."""
    if error not in BALANCE_ERRORS:
        error = "read_error"
    row = _owner_row(session, organization_id, user_id)
    row.last_attempt_at = attempted_at
    row.last_read_status = "failed"
    row.last_failure_at = attempted_at
    row.last_error = error
    session.flush()
    return row


def _aware(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)


def live_balance_view(
    row: BloFinLiveAccountSnapshot | None, *, now: datetime, interval_seconds: int
) -> LiveAccountBalance:
    """API view. ``stale`` once the figures are older than two journal intervals."""
    stale_after = STALE_AFTER_INTERVALS * interval_seconds
    if row is None:
        return LiveAccountBalance(
            available=False, read_status="never", stale=False, stale_after_seconds=stale_after
        )
    captured_at = _aware(row.captured_at)
    stale = captured_at is not None and now - captured_at > timedelta(seconds=stale_after)
    failed = row.last_read_status == "failed"
    error = row.last_error if failed and row.last_error in BALANCE_ERRORS else None
    return LiveAccountBalance(
        available=captured_at is not None,
        captured_at=captured_at,
        total_equity_usd=row.total_equity_usd if captured_at is not None else None,
        balances=(
            [LiveBalanceRow.model_validate(item) for item in row.balances or []]
            if captured_at is not None
            else []
        ),
        read_status="failed" if failed else "ok",
        stale=stale,
        stale_after_seconds=stale_after,
        last_attempt_at=_aware(row.last_attempt_at),
        last_failure_at=_aware(row.last_failure_at),
        last_error="read_error" if failed and error is None else error,
    )


def latest_live_balance(
    session: Session, *, organization_id: uuid.UUID, user_id: uuid.UUID
) -> BloFinLiveAccountSnapshot | None:
    return session.scalar(
        select(BloFinLiveAccountSnapshot).where(
            BloFinLiveAccountSnapshot.organization_id == organization_id,
            BloFinLiveAccountSnapshot.user_id == user_id,
        )
    )

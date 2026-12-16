"""Status of the live (real-money, read-only) journal mirror, for the Real money views."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from app.schemas.common import StrictModel


class LiveMirrorStatus(StrictModel):
    """Outcome of the latest current-window read by the live mirror.

    ``ok``: the last read finished and every closed row it saw is verified or withheld
    by rule. ``incomplete``: some rows were withheld. ``failed``: the last read or the
    key check failed, so figures may be stale. ``page_cap``: the read hit its page cap.
    ``never``: no read has been recorded.
    """

    state: Literal["ok", "incomplete", "failed", "page_cap", "never"]
    updated_at: datetime | None = None


class LiveBalanceRow(StrictModel):
    """One currency on the live BloFin account. Decimal strings; None means not reported."""

    asset: str
    balance: str | None = None
    available: str | None = None
    equity: str | None = None
    frozen: str | None = None
    unrealized_pnl: str | None = None


LiveBalanceErrorToken = Literal[
    "key_refused", "auth_rejected", "venue_unavailable", "unexpected_response", "read_error"
]


class LiveAccountBalance(StrictModel):
    """Latest balance of the live BloFin account, as BloFin reported it (read-only).

    ``captured_at`` is the last good read. ``read_status`` is the outcome of the latest
    attempt (``never`` before any). ``stale`` is true once ``captured_at`` is older than
    ``stale_after_seconds`` (two live-journal intervals); the figures are then old.
    """

    available: bool
    captured_at: datetime | None = None
    total_equity_usd: str | None = None
    balances: list[LiveBalanceRow] = Field(default_factory=list)
    read_status: Literal["ok", "failed", "never"] = "never"
    stale: bool = False
    stale_after_seconds: int
    last_attempt_at: datetime | None = None
    last_failure_at: datetime | None = None
    last_error: LiveBalanceErrorToken | None = None

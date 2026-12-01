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


class LiveAccountBalance(StrictModel):
    """Latest balance of the live BloFin account, as BloFin reported it (read-only)."""

    available: bool
    captured_at: datetime | None = None
    total_equity_usd: str | None = None
    balances: list[LiveBalanceRow] = Field(default_factory=list)

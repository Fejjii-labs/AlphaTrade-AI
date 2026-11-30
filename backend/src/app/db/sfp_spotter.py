"""SFP spotter: the owner's Take/Skip call on each SFP setup the Watcher confirms.

Since the SFP forward test (28 Nov 2026) the bot trades SFP on the BloFin DEMO
account at a reduced risk, and the owner rates each setup. Each confirmed SFP
setup gets one row and one Telegram message; what the bot did, the owner's
rating and a simulated outcome of the planned trade (from public BloFin candles)
are stored here so the setups he would take can later be compared with the rest.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

_PRICE = Numeric(38, 18)
_R = Numeric(12, 4)


class SfpSpotterDecisionRow(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One confirmed SFP setup, the owner's decision and its simulated outcome.

    ``setup_id`` is the Strategy Brain setup (one per confirmed SFP candidate) and
    ``candidate_id`` the canonical candidate when the Watcher minted one.
    ``decision`` is ``take``, ``skip`` or ``none`` (not answered yet).
    """

    __tablename__ = "sfp_spotter_decisions"
    __table_args__ = (
        UniqueConstraint("organization_id", "setup_id", name="uq_sfp_spotter_decisions_setup"),
        Index("ix_sfp_spotter_decisions_org_alerted", "organization_id", "alerted_at"),
        Index("ix_sfp_spotter_decisions_due", "reviewed_at", "alerted_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    strategy_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    setup_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    candidate_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    direction: Mapped[str] = mapped_column(String(8), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    # Level: kind, price, touches, established_at, higher_timeframe (only what the detector has).
    level: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    entry_price: Mapped[Decimal] = mapped_column(_PRICE, nullable=False)
    stop_price: Mapped[Decimal] = mapped_column(_PRICE, nullable=False)
    target_price: Mapped[Decimal] = mapped_column(_PRICE, nullable=False)
    planned_r: Mapped[Decimal | None] = mapped_column(_R, nullable=True)
    # Close of the confirmation candle; the outcome simulation starts there.
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    alerted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    telegram_queued: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    telegram_chat_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    telegram_message_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decision: Mapped[str] = mapped_column(
        String(8), nullable=False, default="none", server_default="none"
    )
    # Skip reasons and a note: no longer collected (SFP forward test); older rows keep them.
    reasons: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # What the bot did (SFP forward test, demo): ``taking`` or ``not_taking`` with the
    # refusal code, and the risk percent shown. NULL on rows from before the test.
    bot_action: Mapped[str | None] = mapped_column(String(16), nullable=True)
    bot_reason: Mapped[str | None] = mapped_column(String(80), nullable=True)
    bot_risk_percent: Mapped[Decimal | None] = mapped_column(Numeric(6, 4), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Outcome of the planned trade, simulated from public candles (never a venue order).
    filled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    fill_bars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mfe_r: Mapped[Decimal | None] = mapped_column(_R, nullable=True)
    mae_r: Mapped[Decimal | None] = mapped_column(_R, nullable=True)
    result_r: Mapped[Decimal | None] = mapped_column(_R, nullable=True)
    outcome_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

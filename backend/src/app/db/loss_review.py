"""Loss review storage: one review per losing or break-even bot trade per week, and the
compact weekly or daily summary the Telegram message and the in-app agent read.

Rows are written by ``services/loss_review.py`` from the Journal and public candles.
Nothing here changes a trade, a plan or a setting.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

_R = Numeric(12, 4)


class LossReviewRow(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """The review of one trade. ``week_start`` (the Monday, UTC) is the period it belongs to,
    so a trade is reviewed once per period. ``details`` holds the swing levels and what-ifs."""

    __tablename__ = "loss_reviews"
    __table_args__ = (
        UniqueConstraint("journal_trade_id", "week_start", name="uq_loss_reviews_trade_week"),
        Index("ix_loss_reviews_org_week", "organization_id", "week_start"),
        Index("ix_loss_reviews_org_exit", "organization_id", "exit_time"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    journal_trade_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("journal_trades.id", ondelete="CASCADE"), nullable=False
    )
    week_start: Mapped[date] = mapped_column(Date, nullable=False)
    exit_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    strategy_family: Mapped[str] = mapped_column(String(60), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    coin: Mapped[str] = mapped_column(String(20), nullable=False)
    direction: Mapped[str] = mapped_column(String(8), nullable=False)
    outcome: Mapped[str] = mapped_column(String(12), nullable=False)  # loss | breakeven
    net_r: Mapped[Decimal] = mapped_column(_R, nullable=False)
    best_r: Mapped[Decimal | None] = mapped_column(_R, nullable=True)
    reached_half_r: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    trend: Mapped[str] = mapped_column(String(8), nullable=False, default="unknown")
    vol_percentile: Mapped[int | None] = mapped_column(nullable=True)
    swing_what_if_positive: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    half_r_what_if_positive: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    original_stop_what_if_positive: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    sentence: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class LossReviewSummaryRow(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """The totals of one period (``week`` or ``day``) for an organization, written once.

    Inserting the row is the claim that stops a second worker composing or sending the
    same period again; ``sent_at`` is set when the Telegram message was queued.
    ``agent_text`` is the compact text the in-app agent reads.
    """

    __tablename__ = "loss_review_summaries"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "period_kind", "period_start", name="uq_loss_review_summaries_period"
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    period_kind: Mapped[str] = mapped_column(String(8), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    reviewed: Mapped[int] = mapped_column(nullable=False, default=0)
    totals: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    agent_text: Mapped[str] = mapped_column(Text, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

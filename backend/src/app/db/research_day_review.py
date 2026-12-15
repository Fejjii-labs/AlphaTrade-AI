"""Research "Day review" storage: one computed review per organization and UTC day, and the
owner's verdict per setup.

Reviews are written only by the worker (``services/day_review.py``) from the bot's own setup
records and public candles; the API reads them. Nothing here changes a trade, an order, a
plan or a setting.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class ResearchDayReviewRow(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """The review of one UTC day. ``final`` is set once no simulated trade is left open
    (or the horizon has passed); until then the worker refreshes it hourly."""

    __tablename__ = "research_day_reviews"
    __table_args__ = (
        UniqueConstraint("organization_id", "day", name="uq_research_day_reviews_org_day"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    day: Mapped[date] = mapped_column(Date, nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    final: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sim_version: Mapped[str] = mapped_column(String(40), nullable=False)
    candle_source: Mapped[str] = mapped_column(String(60), nullable=False)
    setup_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ladder: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    setups: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    what_if: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)


class ResearchSetupFeedbackRow(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """The owner's "Good call" / "Bot was wrong" on one deduped setup, with an optional note."""

    __tablename__ = "research_setup_feedback"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "setup_key", name="uq_research_setup_feedback_org_setup"
        ),
        Index("ix_research_setup_feedback_org_day", "organization_id", "day"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    day: Mapped[date] = mapped_column(Date, nullable=False)
    setup_key: Mapped[str] = mapped_column(String(64), nullable=False)
    verdict: Mapped[str] = mapped_column(String(16), nullable=False)  # good_call | bot_wrong
    note: Mapped[str | None] = mapped_column(String(280), nullable=True)

"""Research "Ideas": the owner's rule-change ideas for the nightly lab.

One row per idea: the owner's own words, the scope (family, coins, timeframe, example setups),
the precise rule (drafted by a model or written by hand) and its status. Only ``draft``,
``confirmed`` and ``withdrawn`` are stored; tested results live in the repo's lab export and the
web page derives them (``services/research_ideas.idea_status``). Nothing here changes a trade,
an order, a plan or a setting.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class ResearchIdeaRow(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One idea. ``rule`` is None while the draft still needs writing."""

    __tablename__ = "research_ideas"
    __table_args__ = (
        Index(
            "ix_research_ideas_org_status_confirmed", "organization_id", "status", "confirmed_at"
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    text: Mapped[str] = mapped_column(String(1000), nullable=False)
    family: Mapped[str] = mapped_column(String(10), nullable=False)  # nested|dline|sfp|all
    coins: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    timeframe: Mapped[str | None] = mapped_column(String(4), nullable=True)
    examples: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(12), nullable=False)  # draft|confirmed|withdrawn
    rule: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    rule_source: Mapped[str | None] = mapped_column(String(8), nullable=True)  # model|owner
    draft_prompt_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    draft_prompt_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    draft_model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    drafted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    comments: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)

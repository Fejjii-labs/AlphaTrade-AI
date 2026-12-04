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

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, Uuid, text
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
    # Bumped by every change to the words, scope, rule or status; a model draft is applied only
    # when the revision is still the one it started from (services/research_ideas).
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    draft_state: Mapped[str] = mapped_column(String(10), nullable=False, default="idle")
    draft_token: Mapped[str | None] = mapped_column(String(32), nullable=True)
    draft_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    draft_error: Mapped[str | None] = mapped_column(String(24), nullable=True)
    # First time the nightly export handed the idea to the lab loop. Once set, the idea can no
    # longer be withdrawn (it may already have a result, merged or not).
    exported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ResearchIdeaDraftRequestRow(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One model draft requested for an idea (create or "try drafting again"), for the daily cap."""

    __tablename__ = "research_idea_draft_requests"
    __table_args__ = (
        Index("ix_research_idea_draft_requests_org_requested", "organization_id", "requested_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    idea_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("research_ideas.id", ondelete="CASCADE"), nullable=False
    )
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ResearchIdeaApplyRequestRow(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """The owner asked for a passed idea to be prepared as a change to the bot.

    Only a record: nothing reads it to change a setting, an env value, a strategy or an order.
    Claude prepares the change in a separate pull request that the owner confirms. At most one
    open request per idea (partial unique index).
    """

    __tablename__ = "research_idea_apply_requests"
    __table_args__ = (
        Index(
            "uq_research_idea_apply_requests_open_idea",
            "idea_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
            sqlite_where=text("status = 'open'"),
        ),
        Index(
            "ix_research_idea_apply_requests_org_status",
            "organization_id",
            "status",
            "created_at",
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    idea_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("research_ideas.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    confirmed_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    result_run_key: Mapped[str] = mapped_column(String(120), nullable=False)
    result_status: Mapped[str] = mapped_column(String(16), nullable=False)  # passed_dev|_holdout
    result: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(10), nullable=False)  # open|done|declined
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

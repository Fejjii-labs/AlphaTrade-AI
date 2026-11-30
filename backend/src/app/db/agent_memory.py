"""Agent memory notes: short, user-reviewed facts about how the user trades.

Only ``confirmed`` notes reach the agent's context. ``pending`` notes are agent
proposals awaiting review; ``rejected`` rows are kept so the same note is not
proposed again. Text is redacted before it is stored.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class AgentMemoryNoteRow(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One memory note, scoped to an organization and a user."""

    __tablename__ = "agent_memory_notes"
    __table_args__ = (
        Index("ix_agent_memory_notes_org_user_status", "organization_id", "user_id", "status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    text: Mapped[str] = mapped_column(String(280), nullable=False)
    category: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    source_conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

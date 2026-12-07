"""Short per-chat memory for the conversational Telegram interface.

One row per bound owner chat: the last few turns, the pending clarification (a
partly built intent) and the last update id handled (a re-delivered update is a
no-op). Nothing here places or changes an order. docs/telegram_conversation.md.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class TelegramConversationStateRow(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "telegram_conversation_state"
    __table_args__ = (
        UniqueConstraint("bot_id", "chat_id", name="uq_telegram_conversation_state_chat"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    bot_id: Mapped[str] = mapped_column(String(64), nullable=False)
    chat_id: Mapped[str] = mapped_column(String(64), nullable=False)
    last_update_id: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    recent_update_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    turns: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    pending: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    pending_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

"""Short per-chat memory for the conversational Telegram interface.

One row per bound owner chat: the last few turns (each with the typed trade ids it is
about), the pending clarification (a partly built intent), the owner it belongs to
and a revision that orders concurrent saves. Replays are refused by the durable
``telegram_update_replay_ledger`` before this row is read; ``last_update_id`` and
``recent_update_ids`` are legacy and no longer read or written. Nothing here places or
changes an order. docs/telegram_conversation.md.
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
    # Bumped by every save and pending consumption (row-locked).
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    # The app user whose chat this is. NULL: not yet bound, never shown to the model
    # (legacy rows were deleted by c10tgmemory001).
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )

"""Durable replay ledger for owner Telegram updates (both message paths).

One insert-only row per ``(bot_id, chat_id, update_id)`` the conversational or
legacy instruction handler has claimed, before any effect (reply, model call,
instruction row, order). ``instruction_id`` is reserved at claim time: an instruction
row created for the update uses exactly this id, so a reservation cannot be used
twice. No foreign key to purgeable tables: the ledger survives the fresh-start purge
(KEEP) and is pruned by age only (``claimed_at`` older than 7 days). No message body,
token or model data is stored.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, String, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class TelegramUpdateReplayRow(Base):
    __tablename__ = "telegram_update_replay_ledger"
    __table_args__ = (
        UniqueConstraint("instruction_id", name="uq_telegram_update_replay_instruction"),
        Index("ix_telegram_update_replay_claimed_at", "claimed_at"),
    )

    bot_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    chat_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    update_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    instruction_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    claimed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

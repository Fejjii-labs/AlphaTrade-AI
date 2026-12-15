"""Telegram trade instructions from the bound owner chat (BloFin DEMO only).

One row per Telegram update the instruction handler claims: the raw text, the
parsed instruction, the armed plan and its lifecycle. Replay protection lives in
``telegram_update_replay_ledger`` (claimed before any effect, kept through the
fresh-start purge); the row's id is the instruction id reserved by that claim, so a
reservation cannot create two rows. The bot/update unique constraint also prevents
duplicate rows while the original instruction remains after ledger pruning.
Plan: docs/plans/2026-12-06-telegram-trade-instructions.md.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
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

_PRICE = Numeric(38, 18)

# Lifecycle. ``answered`` is a list/cancel/help reply; the rest follow the plan.
STATE_RECEIVED = "received"
STATE_ARMED = "armed"
STATE_TRIGGERED = "triggered"
STATE_ENTERED = "entered"
STATE_CLOSED = "closed"
STATE_CANCELLED = "cancelled"
STATE_EXPIRED = "expired"
STATE_REFUSED = "refused"
STATE_FAILED = "failed"
STATE_ANSWERED = "answered"
OPEN_STATES = (STATE_ARMED, STATE_TRIGGERED)
TERMINAL_STATES = (
    STATE_CLOSED,
    STATE_CANCELLED,
    STATE_EXPIRED,
    STATE_REFUSED,
    STATE_FAILED,
    STATE_ANSWERED,
)
STATES = (
    STATE_RECEIVED,
    STATE_ARMED,
    STATE_TRIGGERED,
    STATE_ENTERED,
    *TERMINAL_STATES,
)
OUTCOMES = ("pending", "instruction", "list", "cancel", "needs_input")
UPDATE_UNIQUE_CONSTRAINT = "uq_telegram_trade_instructions_update"
STATE_CHECK = "state IN (" + ", ".join(f"'{s}'" for s in STATES) + ")"
OUTCOME_CHECK = "outcome IN (" + ", ".join(f"'{o}'" for o in OUTCOMES) + ")"


class TelegramTradeInstructionRow(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "telegram_trade_instructions"
    __table_args__ = (
        CheckConstraint(STATE_CHECK, name="ck_telegram_trade_instructions_state"),
        CheckConstraint(OUTCOME_CHECK, name="ck_telegram_trade_instructions_outcome"),
        CheckConstraint(
            "side IS NULL OR side IN ('long', 'short')", name="ck_telegram_trade_instructions_side"
        ),
        CheckConstraint(
            "kind IS NULL OR kind IN ('now', 'level', 'alert')",
            name="ck_telegram_trade_instructions_kind",
        ),
        CheckConstraint(
            "parser IN ('grammar', 'llm')", name="ck_telegram_trade_instructions_parser"
        ),
        UniqueConstraint("bot_id", "telegram_update_id", name=UPDATE_UNIQUE_CONSTRAINT),
        Index("ix_telegram_trade_instructions_org_state", "organization_id", "state"),
        Index("ix_telegram_trade_instructions_state_expiry", "state", "expires_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    bot_id: Mapped[str] = mapped_column(String(64), nullable=False)
    telegram_update_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    telegram_message_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    # ``grammar`` or ``llm``. The prompt fields are set only for ``llm``.
    parser: Mapped[str] = mapped_column(String(16), nullable=False)
    prompt_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    prompt_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # ``instruction`` | ``list`` | ``cancel`` | ``needs_input``.
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    parsed: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(80), nullable=True)
    coin: Mapped[str | None] = mapped_column(String(20), nullable=True)
    side: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # ``now`` | ``level`` | ``alert`` (a market alert: notify only, never trades).
    kind: Mapped[str | None] = mapped_column(String(8), nullable=True)
    level: Mapped[Decimal | None] = mapped_column(_PRICE, nullable=True)
    stop: Mapped[Decimal | None] = mapped_column(_PRICE, nullable=True)
    trigger_direction: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Targets (price, fraction, R), runner fraction and the reference price it was armed on.
    plan: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    risk_usd: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    armed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Venue links, set by the executor (phase 1b/1c): resting trigger order and command.
    venue_algo_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    execution_command_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    # Stage -> milliseconds since ``received`` (parsed, validated, armed, order_sent, ...).
    latency_ms: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

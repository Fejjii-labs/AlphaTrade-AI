"""telegram trade instructions: owner instructions from the bound Telegram chat

One new table, ``telegram_trade_instructions``; no existing table changes. One
row per Telegram update the instruction handler claims (raw text, parsed
instruction, armed plan, lifecycle, latency stages). The unique
``(bot_id, telegram_update_id)`` keeps a re-delivered update from arming twice.
Nothing here places, changes or cancels an order.

Revision ID: c4telegraminstr001
Revises: c3equitystoplast001
Create Date: 2026-12-06 12:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c4telegraminstr001"
down_revision: str | None = "c3equitystoplast001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "telegram_trade_instructions"
_PRICE = sa.Numeric(38, 18)
# Literal copies (a migration must not import the model): states and outcomes.
_STATES = (
    "received",
    "armed",
    "triggered",
    "entered",
    "closed",
    "cancelled",
    "expired",
    "refused",
    "failed",
    "answered",
)
_OUTCOMES = ("pending", "instruction", "list", "cancel", "needs_input")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("bot_id", sa.String(length=64), nullable=False),
        sa.Column("telegram_update_id", sa.BigInteger(), nullable=False),
        sa.Column("telegram_message_id", sa.String(length=64), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("parser", sa.String(length=16), nullable=False),
        sa.Column("prompt_id", sa.String(length=120), nullable=True),
        sa.Column("prompt_version", sa.String(length=64), nullable=True),
        sa.Column("prompt_sha256", sa.String(length=64), nullable=True),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("parsed", sa.JSON(), nullable=True),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=80), nullable=True),
        sa.Column("coin", sa.String(length=20), nullable=True),
        sa.Column("side", sa.String(length=8), nullable=True),
        sa.Column("kind", sa.String(length=8), nullable=True),
        sa.Column("level", _PRICE, nullable=True),
        sa.Column("stop", _PRICE, nullable=True),
        sa.Column("trigger_direction", sa.String(length=16), nullable=True),
        sa.Column("plan", sa.JSON(), nullable=True),
        sa.Column("risk_usd", sa.Numeric(20, 8), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("armed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("venue_algo_id", sa.String(length=64), nullable=True),
        sa.Column("execution_command_id", sa.Uuid(), nullable=True),
        sa.Column("latency_ms", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_telegram_trade_instructions_organization_id_organizations",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_telegram_trade_instructions_user_id_users",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(_in("state", _STATES), name="ck_telegram_trade_instructions_state"),
        sa.CheckConstraint(
            _in("outcome", _OUTCOMES), name="ck_telegram_trade_instructions_outcome"
        ),
        sa.CheckConstraint(
            "side IS NULL OR side IN ('long', 'short')", name="ck_telegram_trade_instructions_side"
        ),
        sa.CheckConstraint(
            "kind IS NULL OR kind IN ('now', 'level')", name="ck_telegram_trade_instructions_kind"
        ),
        sa.CheckConstraint(
            "parser IN ('grammar', 'llm')", name="ck_telegram_trade_instructions_parser"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_telegram_trade_instructions"),
        sa.UniqueConstraint(
            "bot_id", "telegram_update_id", name="uq_telegram_trade_instructions_update"
        ),
    )
    op.create_index(
        "ix_telegram_trade_instructions_org_state", _TABLE, ["organization_id", "state"]
    )
    op.create_index("ix_telegram_trade_instructions_state_expiry", _TABLE, ["state", "expires_at"])


def downgrade() -> None:
    op.drop_index("ix_telegram_trade_instructions_state_expiry", table_name=_TABLE)
    op.drop_index("ix_telegram_trade_instructions_org_state", table_name=_TABLE)
    op.drop_table(_TABLE)

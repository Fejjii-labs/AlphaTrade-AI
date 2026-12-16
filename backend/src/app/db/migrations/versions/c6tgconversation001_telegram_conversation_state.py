"""telegram conversation state: short per-chat memory for the conversational interface

One new table, ``telegram_conversation_state`` (one row per bot and chat); no
existing table changes. It holds the last few turns, the pending clarification
and a window of the update ids handled (a re-delivered update is a no-op). Nothing here places, changes or cancels an order.

Revision ID: c6tgconversation001
Revises: c6telegramalert001
Create Date: 2026-12-07 12:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c6tgconversation001"
down_revision: str | None = "c6telegramalert001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "telegram_conversation_state"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("bot_id", sa.String(length=64), nullable=False),
        sa.Column("chat_id", sa.String(length=64), nullable=False),
        sa.Column("last_update_id", sa.BigInteger(), nullable=False),
        sa.Column("recent_update_ids", sa.JSON(), nullable=False),
        sa.Column("turns", sa.JSON(), nullable=False),
        sa.Column("pending", sa.JSON(), nullable=True),
        sa.Column("pending_expires_at", sa.DateTime(timezone=True), nullable=True),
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
            name="fk_telegram_conversation_state_organization_id_organizations",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_telegram_conversation_state"),
        sa.UniqueConstraint("bot_id", "chat_id", name="uq_telegram_conversation_state_chat"),
    )


def downgrade() -> None:
    op.drop_table(_TABLE)

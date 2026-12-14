"""telegram conversation version and owner

Two nullable-safe columns on ``telegram_conversation_state``:

- ``version`` (BIGINT, default 0): bumped by every save and pending consumption under a
  row lock, so a save from a stale load appends its turns but never restores a stale
  pending question, and a pending question is consumed exactly once.
- ``user_id`` (nullable, FK users): the owner the memory belongs to. Existing rows stay
  NULL: they are unverifiable and never shown to the model; the next save by the
  bound owner starts a fresh memory. A chat re-linked to another user never inherits
  the previous owner's turns.

No data changes. Downgrade drops both columns (the counter and the owner stamp only;
turns and pending are untouched).

Revision ID: c10tgmemory001
Revises: c9tgreplay001
Create Date: 2026-12-14 12:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c10tgmemory001"
down_revision: str | None = "c9tgreplay001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "telegram_conversation_state"
_OWNER_FK = "fk_telegram_conversation_state_user_id_users"


def upgrade() -> None:
    op.add_column(
        _TABLE,
        sa.Column("version", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(_TABLE, sa.Column("user_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(_OWNER_FK, _TABLE, "users", ["user_id"], ["id"], ondelete="CASCADE")


def downgrade() -> None:
    op.drop_constraint(_OWNER_FK, _TABLE, type_="foreignkey")
    op.drop_column(_TABLE, "user_id")
    op.drop_column(_TABLE, "version")

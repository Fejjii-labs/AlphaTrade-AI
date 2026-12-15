"""telegram conversation version and owner

Two nullable-safe columns on ``telegram_conversation_state``:

- ``version`` (BIGINT, default 0): bumped by every save and pending consumption under a
  row lock, so a save from a stale load appends its turns but never restores a stale
  pending question, and a pending question is consumed exactly once.
- ``user_id`` (nullable, FK users): the owner the memory belongs to. A chat re-linked
  to another user never inherits the previous owner's turns.

Data step (owner decision, Sofien 2026-12-15): existing chat memory is **cleared**, not
migrated. Every ``telegram_conversation_state`` row is deleted (turns, pending
clarification, legacy replay window). Legacy rows have no owner and their turns no
``trade_ids``, so they could never be verified; the next message from the bound owner
starts a fresh memory. The legacy replay window was already copied into
``telegram_update_replay_ledger`` by ``c9tgreplay001``, which runs first, so no
re-delivered update loses its claim.

Downgrade clears the rows too, then drops both columns: memory written under owner and
version rules is not handed to code that checks neither. Nothing is lost for replay:
rows saved at this revision keep an empty legacy window, and below ``c9tgreplay001``
the restored unique constraint takes back the instruction replay role.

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

# destructive-ok: owner-approved (Sofien, 2026-12-15) wipe of legacy chat memory; the
# replay window was already copied into the ledger by c9tgreplay001.
_TABLE = "telegram_conversation_state"
_CLEAR_MEMORY = f"DELETE FROM {_TABLE}"
_OWNER_FK = "fk_telegram_conversation_state_user_id_users"


def upgrade() -> None:
    op.add_column(
        _TABLE,
        sa.Column("version", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(_TABLE, sa.Column("user_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(_OWNER_FK, _TABLE, "users", ["user_id"], ["id"], ondelete="CASCADE")
    op.execute(_CLEAR_MEMORY)


def downgrade() -> None:
    op.execute(_CLEAR_MEMORY)
    op.drop_constraint(_OWNER_FK, _TABLE, type_="foreignkey")
    op.drop_column(_TABLE, "user_id")
    op.drop_column(_TABLE, "version")

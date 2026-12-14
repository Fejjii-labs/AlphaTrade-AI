"""telegram update replay ledger

Adds ``telegram_update_replay_ledger``: one insert-only claim per owner Telegram update
``(bot_id, chat_id, update_id)``, taken before any effect by both message paths, with
the instruction id reserved for it. No foreign key to purgeable tables; it is KEEP in
the fresh-start purge and pruned by age only.

Backfill (PostgreSQL), conservative:
1. Instruction rows received in the last 7 days: the chat comes from the security
   receipt of the same bot/update (same organization and user), else from the single
   active binding of that organization/user/bot. The instruction's own id is kept as
   the reserved id. Any recent row whose chat cannot be attributed this way, or is
   ambiguous, fails the migration (preflight): stop and reconcile by hand.
2. The legacy conversation replay window (``recent_update_ids``), dated with the row's
   ``updated_at`` (there is no per-id time). An instruction claim wins on overlap. A
   high-water id is never read as a range of claimed ids.

Cutover: the replay role moves to the ledger, so ``uq_telegram_trade_instructions_update``
is replaced by a plain index (the update id stays as provenance). Downgrade restores
the unique constraint only when no duplicate ``(bot_id, telegram_update_id)`` exists,
and refuses otherwise; it then drops the ledger (claims are lost: the restored
constraint and the conversation's own window take back the replay role).

Revision ID: c9tgreplay001
Revises: c8weekreview001
Create Date: 2026-12-14 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c9tgreplay001"
down_revision: str | None = "c8weekreview001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# destructive-ok: upgrade drops only uq_telegram_trade_instructions_update (no rows)
_TABLE = "telegram_update_replay_ledger"
_INSTRUCTIONS = "telegram_trade_instructions"
_UNIQUE = "uq_telegram_trade_instructions_update"
_INDEX = "ix_telegram_trade_instructions_update"

_RECENT = "i.received_at > now() - interval '7 days'"

_BACKFILL_FROM_RECEIPTS = f"""
INSERT INTO telegram_update_replay_ledger (bot_id, chat_id, update_id, instruction_id, claimed_at)
SELECT i.bot_id, min(r.chat_id), i.telegram_update_id, i.id, i.received_at
FROM telegram_trade_instructions i
JOIN telegram_security_action_receipts r
  ON r.bot_id = i.bot_id AND r.update_id = i.telegram_update_id
 AND r.organization_id = i.organization_id AND r.user_id = i.user_id
WHERE {_RECENT}
GROUP BY i.id, i.bot_id, i.telegram_update_id, i.received_at
HAVING count(DISTINCT r.chat_id) = 1
ON CONFLICT DO NOTHING
"""

_BACKFILL_FROM_BINDINGS = f"""
INSERT INTO telegram_update_replay_ledger (bot_id, chat_id, update_id, instruction_id, claimed_at)
SELECT i.bot_id, min(b.chat_id), i.telegram_update_id, i.id, i.received_at
FROM telegram_trade_instructions i
JOIN telegram_security_bindings b
  ON b.bot_id = i.bot_id AND b.organization_id = i.organization_id
 AND b.user_id = i.user_id AND b.revoked_at IS NULL
WHERE {_RECENT}
  AND NOT EXISTS (SELECT 1 FROM telegram_update_replay_ledger l WHERE l.instruction_id = i.id)
GROUP BY i.id, i.bot_id, i.telegram_update_id, i.received_at
HAVING count(DISTINCT b.chat_id) = 1
ON CONFLICT DO NOTHING
"""

_UNATTRIBUTED = f"""
SELECT count(*) FROM telegram_trade_instructions i
WHERE {_RECENT}
  AND NOT EXISTS (SELECT 1 FROM telegram_update_replay_ledger l WHERE l.instruction_id = i.id)
"""

_BACKFILL_FROM_CONVERSATIONS = """
INSERT INTO telegram_update_replay_ledger (bot_id, chat_id, update_id, instruction_id, claimed_at)
SELECT s.bot_id, s.chat_id, e.value::bigint, gen_random_uuid(), s.updated_at
FROM telegram_conversation_state s
CROSS JOIN LATERAL json_array_elements_text(s.recent_update_ids) AS e(value)
WHERE e.value ~ '^[0-9]+$'
ON CONFLICT DO NOTHING
"""

_DUPLICATE_UPDATES = """
SELECT count(*) FROM (
  SELECT 1 FROM telegram_trade_instructions
  GROUP BY bot_id, telegram_update_id HAVING count(*) > 1
) d
"""


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("bot_id", sa.String(length=64), nullable=False),
        sa.Column("chat_id", sa.String(length=64), nullable=False),
        sa.Column("update_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("instruction_id", sa.Uuid(), nullable=False),
        sa.Column(
            "claimed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("bot_id", "chat_id", "update_id"),
        sa.UniqueConstraint("instruction_id", name="uq_telegram_update_replay_instruction"),
    )
    op.create_index("ix_telegram_update_replay_claimed_at", _TABLE, ["claimed_at"])
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(_BACKFILL_FROM_RECEIPTS)
        op.execute(_BACKFILL_FROM_BINDINGS)
        missing = bind.execute(sa.text(_UNATTRIBUTED)).scalar_one()
        if missing:
            raise RuntimeError(
                f"c9tgreplay001 preflight: {missing} telegram instruction row(s) from the "
                "last 7 days cannot be attributed to exactly one chat (no matching security "
                "receipt and no single active binding). Reconcile them before upgrading."
            )
        op.execute(_BACKFILL_FROM_CONVERSATIONS)
    op.create_index(_INDEX, _INSTRUCTIONS, ["bot_id", "telegram_update_id"])
    op.drop_constraint(_UNIQUE, _INSTRUCTIONS, type_="unique")


def downgrade() -> None:
    bind = op.get_bind()
    duplicates = bind.execute(sa.text(_DUPLICATE_UPDATES)).scalar_one()
    if duplicates:
        raise RuntimeError(
            f"c9tgreplay001 downgrade refused: {duplicates} (bot_id, telegram_update_id) "
            "pair(s) occur more than once, so the old unique constraint cannot be restored "
            "without deleting audit rows. Resolve them by hand first."
        )
    op.create_unique_constraint(_UNIQUE, _INSTRUCTIONS, ["bot_id", "telegram_update_id"])
    op.drop_index(_INDEX, table_name=_INSTRUCTIONS)
    op.drop_index("ix_telegram_update_replay_claimed_at", table_name=_TABLE)
    op.drop_table(_TABLE)

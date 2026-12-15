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

The existing ``uq_telegram_trade_instructions_update`` constraint still guards instruction
inserts after a ledger claim is pruned, and its unique index serves lookups. Downgrade
drops the ledger and its claims. The instruction constraint remains in place.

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

_TABLE = "telegram_update_replay_ledger"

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


def downgrade() -> None:
    op.drop_table(_TABLE)

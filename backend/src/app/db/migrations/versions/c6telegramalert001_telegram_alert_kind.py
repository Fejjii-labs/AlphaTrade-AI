"""telegram market alerts: allow kind 'alert' on telegram_trade_instructions

Owner request (Sofien, 7 Dec 2026): Telegram alerts ("tell me when SOL hits 145",
"notify me when volume spikes on HYPE", "alert me when BTC reaches support") are
stored as instruction rows of a new kind ``alert``. They only send a Telegram
message and never trade. One CHECK constraint gains one allowed value; PostgreSQL
cannot alter a CHECK, so it is dropped and created again with the wider expression
in the same transaction. No row is read, changed or deleted, and every existing row
satisfies the new expression.

Revision ID: c6telegramalert001
Revises: c5ownerinstr001
Create Date: 2026-12-07 12:00:00
"""

# destructive-ok: drop_constraint only widens one CHECK (re-created at once); no data touched

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c6telegramalert001"
down_revision: str | None = "c5ownerinstr001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "telegram_trade_instructions"
_NAME = "ck_telegram_trade_instructions_kind"
_NEW = "kind IS NULL OR kind IN ('now', 'level', 'alert')"
_OLD = "kind IS NULL OR kind IN ('now', 'level')"


def upgrade() -> None:
    op.drop_constraint(_NAME, _TABLE, type_="check")
    op.create_check_constraint(_NAME, _TABLE, _NEW)


def downgrade() -> None:
    bind = op.get_bind()
    present = bind.execute(
        sa.text(f"SELECT 1 FROM {_TABLE} WHERE kind = 'alert' LIMIT 1")  # noqa: S608
    ).first()
    if present is not None:
        raise RuntimeError("telegram alert rows exist; remove them before downgrading")
    op.drop_constraint(_NAME, _TABLE, type_="check")
    op.create_check_constraint(_NAME, _TABLE, _OLD)

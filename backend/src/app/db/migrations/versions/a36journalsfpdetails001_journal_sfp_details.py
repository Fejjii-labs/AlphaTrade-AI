"""journal trades: optional owner-entered "SFP details" (JSON)

Adds one nullable JSON column, ``journal_trades.sfp_details``. Existing rows keep
NULL; nothing is backfilled. Validated by schemas.journal_trades.JournalSfpDetails.

Revision ID: a36journalsfpdetails001
Revises: a35sfpspotter001
Create Date: 2026-11-28 18:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a36journalsfpdetails001"
down_revision: str | None = "a35sfpspotter001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("journal_trades", sa.Column("sfp_details", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("journal_trades", "sfp_details")

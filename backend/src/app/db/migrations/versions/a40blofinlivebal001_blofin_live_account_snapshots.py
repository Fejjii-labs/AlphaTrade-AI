"""blofin live account snapshots: latest real-money balance, read-only mirror

One new table; no existing table changes. One row per owner, overwritten by the
live journal cycle with BloFin's own balance figures (strings).

Revision ID: a40blofinlivebal001
Revises: a39agentattach001
Create Date: 2026-12-01 18:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a40blofinlivebal001"
down_revision: str | None = "a39agentattach001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "blofin_live_account_snapshots"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("total_equity_usd", sa.String(length=64), nullable=True),
        sa.Column("balances", sa.JSON(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_blofin_live_account_snapshots_organization_id_organizations",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_blofin_live_account_snapshots_user_id_users"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_blofin_live_account_snapshots"),
        sa.UniqueConstraint(
            "organization_id", "user_id", name="uq_blofin_live_account_snapshots_owner"
        ),
    )
    op.create_index(f"ix_{_TABLE}_organization_id", _TABLE, ["organization_id"])


def downgrade() -> None:
    op.drop_index(f"ix_{_TABLE}_organization_id", table_name=_TABLE)
    op.drop_table(_TABLE)

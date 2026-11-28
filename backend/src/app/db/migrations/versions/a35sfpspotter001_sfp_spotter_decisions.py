"""sfp spotter: the owner's Take/Skip decisions on confirmed SFP setups

One new table, ``sfp_spotter_decisions``; no existing table changes. It holds
one row per confirmed SFP setup alerted on Telegram, the owner's decision
(take/skip/none), skip reasons, a note, and an outcome simulated from public
candles. Nothing here places, changes or cancels an order.

Revision ID: a35sfpspotter001
Revises: a34twofactorauth001
Create Date: 2026-11-28 12:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a35sfpspotter001"
down_revision: str | None = "a34twofactorauth001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PRICE = sa.Numeric(38, 18)
_R = sa.Numeric(12, 4)


def upgrade() -> None:
    op.create_table(
        "sfp_spotter_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("strategy_version_id", sa.Uuid(), nullable=True),
        sa.Column("setup_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=True),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("direction", sa.String(length=8), nullable=False),
        sa.Column("timeframe", sa.String(length=8), nullable=False),
        sa.Column("level", sa.JSON(), nullable=False),
        sa.Column("entry_price", _PRICE, nullable=False),
        sa.Column("stop_price", _PRICE, nullable=False),
        sa.Column("target_price", _PRICE, nullable=False),
        sa.Column("planned_r", _R, nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("alerted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("telegram_queued", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("telegram_chat_id", sa.String(length=64), nullable=True),
        sa.Column("telegram_message_id", sa.String(length=64), nullable=True),
        sa.Column("decision", sa.String(length=8), server_default="none", nullable=False),
        sa.Column("reasons", sa.JSON(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("filled", sa.Boolean(), nullable=True),
        sa.Column("fill_bars", sa.Integer(), nullable=True),
        sa.Column("mfe_r", _R, nullable=True),
        sa.Column("mae_r", _R, nullable=True),
        sa.Column("result_r", _R, nullable=True),
        sa.Column("outcome_code", sa.String(length=32), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_sfp_spotter_decisions_organization_id_organizations",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_sfp_spotter_decisions"),
        sa.UniqueConstraint("organization_id", "setup_id", name="uq_sfp_spotter_decisions_setup"),
    )
    op.create_index(
        "ix_sfp_spotter_decisions_org_alerted",
        "sfp_spotter_decisions",
        ["organization_id", "alerted_at"],
        unique=False,
    )
    op.create_index(
        "ix_sfp_spotter_decisions_due",
        "sfp_spotter_decisions",
        ["reviewed_at", "alerted_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_sfp_spotter_decisions_due", table_name="sfp_spotter_decisions")
    op.drop_index("ix_sfp_spotter_decisions_org_alerted", table_name="sfp_spotter_decisions")
    op.drop_table("sfp_spotter_decisions")

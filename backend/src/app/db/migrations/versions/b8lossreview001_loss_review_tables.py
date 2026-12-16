"""loss review tables

Revision ID: b8lossreview001
Revises: b7guestdemo001
Create Date: 2026-12-03 01:15:46.773607
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b8lossreview001"
down_revision: str | None = "b7guestdemo001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Only the two loss-review tables. (An autogenerate run against a stale DB also
    # proposed dropping unrelated Telegram tables and altering other columns; removed.)
    op.create_table(
        "loss_review_summaries",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("period_kind", sa.String(length=8), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("reviewed", sa.Integer(), nullable=False),
        sa.Column("totals", sa.JSON(), nullable=False),
        sa.Column("agent_text", sa.Text(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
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
            name=op.f("fk_loss_review_summaries_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_loss_review_summaries")),
        sa.UniqueConstraint(
            "organization_id", "period_kind", "period_start", name="uq_loss_review_summaries_period"
        ),
    )
    op.create_table(
        "loss_reviews",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("journal_trade_id", sa.Uuid(), nullable=False),
        sa.Column("week_start", sa.Date(), nullable=False),
        sa.Column("exit_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("strategy_family", sa.String(length=60), nullable=False),
        sa.Column("timeframe", sa.String(length=8), nullable=False),
        sa.Column("coin", sa.String(length=20), nullable=False),
        sa.Column("direction", sa.String(length=8), nullable=False),
        sa.Column("outcome", sa.String(length=12), nullable=False),
        sa.Column("net_r", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("best_r", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("reached_half_r", sa.Boolean(), nullable=True),
        sa.Column("trend", sa.String(length=8), nullable=False),
        sa.Column("vol_percentile", sa.Integer(), nullable=True),
        sa.Column("swing_what_if_positive", sa.Boolean(), nullable=True),
        sa.Column("half_r_what_if_positive", sa.Boolean(), nullable=True),
        sa.Column("original_stop_what_if_positive", sa.Boolean(), nullable=True),
        sa.Column("sentence", sa.Text(), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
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
            ["journal_trade_id"],
            ["journal_trades.id"],
            name=op.f("fk_loss_reviews_journal_trade_id_journal_trades"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_loss_reviews_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_loss_reviews")),
        sa.UniqueConstraint("journal_trade_id", "week_start", name="uq_loss_reviews_trade_week"),
    )
    op.create_index(
        "ix_loss_reviews_org_exit", "loss_reviews", ["organization_id", "exit_time"], unique=False
    )
    op.create_index(
        "ix_loss_reviews_org_week", "loss_reviews", ["organization_id", "week_start"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_loss_reviews_org_week", table_name="loss_reviews")
    op.drop_index("ix_loss_reviews_org_exit", table_name="loss_reviews")
    op.drop_table("loss_reviews")
    op.drop_table("loss_review_summaries")

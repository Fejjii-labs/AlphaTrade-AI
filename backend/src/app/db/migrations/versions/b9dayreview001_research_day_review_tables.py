"""research day review tables

Revision ID: b9dayreview001
Revises: b8lossreview001
Create Date: 2026-12-03 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b9dayreview001"
down_revision: str | None = "b8lossreview001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamps() -> list[sa.Column]:
    return [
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
    ]


def upgrade() -> None:
    # Additive only: two new tables and one index.
    op.create_table(
        "research_day_reviews",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("final", sa.Boolean(), nullable=False),
        sa.Column("sim_version", sa.String(length=40), nullable=False),
        sa.Column("candle_source", sa.String(length=60), nullable=False),
        sa.Column("setup_count", sa.Integer(), nullable=False),
        sa.Column("ladder", sa.JSON(), nullable=False),
        sa.Column("summary", sa.JSON(), nullable=False),
        sa.Column("setups", sa.JSON(), nullable=False),
        sa.Column("what_if", sa.JSON(), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_research_day_reviews_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_research_day_reviews")),
        sa.UniqueConstraint("organization_id", "day", name="uq_research_day_reviews_org_day"),
    )
    op.create_table(
        "research_setup_feedback",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("setup_key", sa.String(length=64), nullable=False),
        sa.Column("verdict", sa.String(length=16), nullable=False),
        sa.Column("note", sa.String(length=280), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_research_setup_feedback_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_research_setup_feedback_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_research_setup_feedback")),
        sa.UniqueConstraint(
            "organization_id", "setup_key", name="uq_research_setup_feedback_org_setup"
        ),
    )
    op.create_index(
        "ix_research_setup_feedback_org_day",
        "research_setup_feedback",
        ["organization_id", "day"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_research_setup_feedback_org_day", table_name="research_setup_feedback")
    op.drop_table("research_setup_feedback")
    op.drop_table("research_day_reviews")

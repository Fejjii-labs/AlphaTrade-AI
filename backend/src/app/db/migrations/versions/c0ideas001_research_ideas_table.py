"""research ideas tables

Revision ID: c0ideas001
Revises: b9dayreview001
Create Date: 2026-12-04 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c0ideas001"
down_revision: str | None = "b9dayreview001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Additive only: two new tables and two indexes.
    op.create_table(
        "research_ideas",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("text", sa.String(length=1000), nullable=False),
        sa.Column("family", sa.String(length=10), nullable=False),
        sa.Column("coins", sa.JSON(), nullable=False),
        sa.Column("timeframe", sa.String(length=4), nullable=True),
        sa.Column("examples", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("rule", sa.JSON(), nullable=True),
        sa.Column("rule_source", sa.String(length=8), nullable=True),
        sa.Column("draft_prompt_id", sa.String(length=80), nullable=True),
        sa.Column("draft_prompt_version", sa.Integer(), nullable=True),
        sa.Column("draft_model", sa.String(length=80), nullable=True),
        sa.Column("drafted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_sha256", sa.String(length=64), nullable=True),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("comments", sa.JSON(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("draft_state", sa.String(length=10), nullable=False),
        sa.Column("draft_token", sa.String(length=32), nullable=True),
        sa.Column("draft_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("draft_error", sa.String(length=24), nullable=True),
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
            name=op.f("fk_research_ideas_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_research_ideas_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_research_ideas")),
    )
    op.create_index(
        "ix_research_ideas_org_status_confirmed",
        "research_ideas",
        ["organization_id", "status", "confirmed_at"],
        unique=False,
    )
    op.create_table(
        "research_idea_draft_requests",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("idea_id", sa.Uuid(), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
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
            name=op.f("fk_research_idea_draft_requests_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["idea_id"],
            ["research_ideas.id"],
            name=op.f("fk_research_idea_draft_requests_idea_id_research_ideas"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_research_idea_draft_requests")),
    )
    op.create_index(
        "ix_research_idea_draft_requests_org_requested",
        "research_idea_draft_requests",
        ["organization_id", "requested_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_research_idea_draft_requests_org_requested",
        table_name="research_idea_draft_requests",
    )
    op.drop_table("research_idea_draft_requests")
    op.drop_index("ix_research_ideas_org_status_confirmed", table_name="research_ideas")
    op.drop_table("research_ideas")

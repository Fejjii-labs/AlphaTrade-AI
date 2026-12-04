"""research idea apply requests and the export stamp

Revision ID: c1applyreq001
Revises: c0ideas001
Create Date: 2026-12-04 18:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c1applyreq001"
down_revision: str | None = "c0ideas001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Additive only: one nullable column, one new table and two indexes.
    op.add_column(
        "research_ideas",
        sa.Column("exported_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "research_idea_apply_requests",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("idea_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("confirmed_sha256", sa.String(length=64), nullable=False),
        sa.Column("result_run_key", sa.String(length=120), nullable=False),
        sa.Column("result_status", sa.String(length=16), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by", sa.Uuid(), nullable=True),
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
            name=op.f("fk_research_idea_apply_requests_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["idea_id"],
            ["research_ideas.id"],
            name=op.f("fk_research_idea_apply_requests_idea_id_research_ideas"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_research_idea_apply_requests_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["resolved_by"],
            ["users.id"],
            name=op.f("fk_research_idea_apply_requests_resolved_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_research_idea_apply_requests")),
    )
    op.create_index(
        "uq_research_idea_apply_requests_open_idea",
        "research_idea_apply_requests",
        ["idea_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
        sqlite_where=sa.text("status = 'open'"),
    )
    op.create_index(
        "ix_research_idea_apply_requests_org_status",
        "research_idea_apply_requests",
        ["organization_id", "status", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_research_idea_apply_requests_org_status",
        table_name="research_idea_apply_requests",
    )
    op.drop_index(
        "uq_research_idea_apply_requests_open_idea",
        table_name="research_idea_apply_requests",
    )
    op.drop_table("research_idea_apply_requests")
    op.drop_column("research_ideas", "exported_at")

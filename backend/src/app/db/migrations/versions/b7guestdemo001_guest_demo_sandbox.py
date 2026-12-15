"""Guest demo sandbox flag and expiry on organizations."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b7guestdemo001"
down_revision = "a39agentattach001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "organizations",
        sa.Column("is_guest_sandbox", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "organizations",
        sa.Column("guest_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_organizations_is_guest_sandbox", "organizations", ["is_guest_sandbox"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_organizations_is_guest_sandbox", table_name="organizations")
    op.drop_column("organizations", "guest_expires_at")
    op.drop_column("organizations", "is_guest_sandbox")

"""sfp spotter: what the bot did with each confirmed SFP setup

SFP forward test (approved by Sofien on 28 Nov 2026, BloFin DEMO only): the bot
now trades every confirmed SFP setup it can at a reduced risk, and the owner
rates it. Three nullable columns on ``sfp_spotter_decisions`` record whether
the bot took the setup, the refusal code when it did not, and the risk percent
shown. Existing rows keep NULL (written before the forward test). No other
table changes; nothing here places, changes or cancels an order.

Revision ID: a38sfpspotterbot001
Revises: a37agentmemory001
Create Date: 2026-11-28 18:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a38sfpspotterbot001"
down_revision: str | None = "a37agentmemory001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "sfp_spotter_decisions", sa.Column("bot_action", sa.String(length=16), nullable=True)
    )
    op.add_column(
        "sfp_spotter_decisions", sa.Column("bot_reason", sa.String(length=80), nullable=True)
    )
    op.add_column(
        "sfp_spotter_decisions",
        sa.Column("bot_risk_percent", sa.Numeric(6, 4), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("sfp_spotter_decisions", "bot_risk_percent")
    op.drop_column("sfp_spotter_decisions", "bot_reason")
    op.drop_column("sfp_spotter_decisions", "bot_action")

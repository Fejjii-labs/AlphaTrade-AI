"""Last equity reading for the account daily equity stop (AT-ADR-152).

A UTC day whose first check comes after the grace window takes its baseline
from the last reading before 00:00 UTC, when that reading is recent. These
columns hold that reading. All are nullable with no backfill: a NULL row has
no reading to carry and behaves as before until its next check.

Revision ID: c3equitystoplast001
Revises: c2guestcleanup001
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c3equitystoplast001"
down_revision: str | None = "c2guestcleanup001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = (
    ("risk_policy_breaker_states", "last_equity", sa.Numeric(20, 8)),
    ("risk_policy_breaker_states", "last_equity_balance", sa.Numeric(20, 8)),
    ("risk_policy_breaker_states", "last_equity_at", sa.DateTime(timezone=True)),
    ("account_risk_accounting_states", "demo_equity_last", sa.Numeric(20, 8)),
    ("account_risk_accounting_states", "demo_equity_last_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    for table, name, kind in _COLUMNS:
        op.add_column(table, sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    for table, name, _kind in reversed(_COLUMNS):
        op.drop_column(table, name)

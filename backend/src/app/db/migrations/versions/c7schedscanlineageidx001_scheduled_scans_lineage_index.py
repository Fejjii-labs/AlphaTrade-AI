"""watcher_scheduled_scans index on lineage_id (nightly retention timeout)

The retention policy for ``watcher_scan_lineages`` keeps a lineage while a
scheduled scan still points at it (NOT EXISTS on ``watcher_scheduled_scans``
by ``lineage_id``). That column had no index, so the check scanned the whole
table once per lineage and the batch hit the 60 s statement timeout every
night (``db_retention_table_failed`` at about 02:01 UTC since 3 Dec 2026).
Index only; no data changes.

Revision ID: c7schedscanlineageidx001
Revises: c6tgconversation001
Create Date: 2026-12-09 13:40:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "c7schedscanlineageidx001"
down_revision: str | None = "c6tgconversation001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_watcher_scheduled_scans_lineage_id",
        "watcher_scheduled_scans",
        ["lineage_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_watcher_scheduled_scans_lineage_id", table_name="watcher_scheduled_scans")

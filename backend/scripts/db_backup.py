"""Back the database up to S3-compatible storage (Cloudflare R2), or restore it.

The code lives in ``app.operations.db_backup`` so it ships in the Docker image; on
Render run ``python -m app.operations.db_backup``. Needs ``BACKUP_S3_ENDPOINT``,
``BACKUP_S3_BUCKET``, ``BACKUP_S3_ACCESS_KEY_ID`` and ``BACKUP_S3_SECRET_ACCESS_KEY``
(optional ``BACKUP_S3_REGION``, default ``auto``, and ``BACKUP_S3_PREFIX``, default
``alphatrade-db/``). Secrets and URLs are never printed. Runbook:
``docs/runbooks/database_move_supabase.md``.

    uv run python scripts/db_backup.py --keep 7                     # back up DATABASE_URL
    uv run python scripts/db_backup.py --list
    uv run python scripts/db_backup.py --restore latest --target-env TARGET_DATABASE_URL
"""

from __future__ import annotations

from app.operations.db_backup import main

if __name__ == "__main__":
    raise SystemExit(main())

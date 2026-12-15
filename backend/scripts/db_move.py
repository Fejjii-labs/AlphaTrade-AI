"""Copy the whole database to another PostgreSQL server (Render -> Supabase move).

The code lives in ``app.operations.db_move`` so it ships in the Docker image; on a
Render one-off job run ``python -m app.operations.db_move`` (this file is the same
entry point for a local checkout). Reads the URLs from ``SOURCE_DATABASE_URL`` and
``TARGET_DATABASE_URL`` (or the env var names given by ``--source-env`` /
``--target-env``) and never prints them. Runbook:
``docs/runbooks/database_move_supabase.md``.

    uv run python scripts/db_move.py --dry-run          # sizes, copy order, target probe
    uv run python scripts/db_move.py                    # move and verify
    uv run python scripts/db_move.py --resume           # continue an interrupted move
"""

from __future__ import annotations

from app.operations.db_move import main

if __name__ == "__main__":
    raise SystemExit(main())

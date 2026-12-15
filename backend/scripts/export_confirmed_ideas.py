"""Print the owner's confirmed Research ideas waiting for tonight's lab run, as JSON (read-only).

The nightly lab loop has no database access. The trigger session runs this on staging (from
``backend/``, with staging's ``DATABASE_URL``) and hands the JSON to the loop
(``research/lab/AGENT_LOOP.md``, "Owner ideas"):

    uv run python scripts/export_confirmed_ideas.py > /tmp/owner_ideas.json

At most 5 ideas a night, in confirmation order; the rest wait for the next night. An idea that
already has a result in the lab's web export (``frontend/src/lib/research-lab/research-lab.json``:
a run listing it in ``ideaIds``, or an ``ideaOutcomes`` entry) is not exported again, nor is a
withdrawn idea or one whose stored content no longer hashes to its ``confirmed_sha256``. Each idea
carries ``confirmed_payload`` and ``confirmed_sha256``: the SHA-256 of
``json.dumps(confirmed_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)``
in UTF-8, so the loop can check it. The organization
defaults to ``GOVERNED_BLOFIN_DEMO_ORGANIZATION_ID``; a guest demo sandbox is refused. The export
reads in a READ ONLY transaction (PostgreSQL). Its one write, in a separate short transaction, is
``research_ideas.exported_at`` on the printed ideas (first export only): once handed to the loop,
an idea can no longer be withdrawn. ``--dry-run`` skips that stamp. Prints no connection details.

Exit codes: 0 printed; 2 refused (no organization, guest sandbox, unreadable lab export). If the
stamp cannot be written the JSON is still printed (exit 0) with a warning on stderr.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import text

REPO = Path(__file__).resolve().parents[2]
DEFAULT_LAB_JSON = REPO / "frontend" / "src" / "lib" / "research-lab" / "research-lab.json"


def _fail(message: str) -> int:
    print(f"export_confirmed_ideas: {message}", file=sys.stderr)
    return 2


def _read_lab(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def run(argv: list[str] | None = None, *, session_factory: Any = None) -> int:
    from app.core.config import get_settings
    from app.core.guest_sandbox import organization_is_guest
    from app.services.research_ideas import NIGHTLY_LIMIT, export_for_tonight, mark_exported

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--organization-id", help="default: GOVERNED_BLOFIN_DEMO_ORGANIZATION_ID")
    parser.add_argument("--lab-json", type=Path, default=DEFAULT_LAB_JSON)
    parser.add_argument("--limit", type=int, default=NIGHTLY_LIMIT)
    parser.add_argument(
        "--dry-run", action="store_true", help="print only; do not stamp the ideas as exported"
    )
    args = parser.parse_args(argv)

    raw_org = args.organization_id or get_settings().governed_blofin_demo_organization_id
    try:
        organization_id = uuid.UUID(str(raw_org).strip())
    except ValueError:
        return _fail("no organization: pass --organization-id or set the bot organization id")
    if not 1 <= args.limit <= NIGHTLY_LIMIT:
        return _fail(f"--limit must be between 1 and {NIGHTLY_LIMIT}")
    lab = _read_lab(args.lab_json)
    if lab is None:
        return _fail(f"cannot read the lab export {args.lab_json}")

    try:
        if session_factory is None:
            from app.db.session import get_session_factory

            session_factory = get_session_factory()
        with session_factory() as session:
            if session.get_bind().dialect.name == "postgresql":
                session.execute(text("SET TRANSACTION READ ONLY"))
            if organization_is_guest(session, organization_id):
                return _fail("a guest demo sandbox has no ideas to export")
            data = export_for_tonight(session, organization_id, lab, limit=args.limit)
            session.rollback()
    except Exception as exc:  # no traceback: it could name the host or the database user
        return _fail(f"the database could not be read ({type(exc).__name__})")
    if not args.dry_run:
        _stamp(session_factory, organization_id, [i["id"] for i in data["ideas"]], mark_exported)
    print(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


def _stamp(session_factory: Any, organization_id: uuid.UUID, ids: list[str], mark: Any) -> None:
    """Record that these ideas were handed to the loop. A failure never blocks the export."""
    try:
        with session_factory() as session:
            mark(session, organization_id, ids)
    except Exception as exc:  # no traceback: it could name the host or the database user
        print(
            "export_confirmed_ideas: warning: could not record the export "
            f"({type(exc).__name__}); these ideas can still be withdrawn",
            file=sys.stderr,
        )


if __name__ == "__main__":
    raise SystemExit(run())

"""Print the owner's open "Ask to apply to the bot" requests as JSON (read-only).

The scheduled morning check picks these up and prepares each change as a pull request for the
owner to review. Nothing here, and nothing that reads this list, changes a bot setting, an env
value, a strategy or an order. Run from ``backend/`` with the environment's ``DATABASE_URL``:

    uv run python scripts/export_apply_requests.py > /tmp/apply_requests.json

The worker image has no ``scripts/`` folder; there, call the service function directly:
``app.services.research_apply_requests.export_apply_requests(session, organization_id)``.

Each request is checked against the lab's web export
(``frontend/src/lib/research-lab/research-lab.json``, path overridable; ``--no-lab`` skips it):
``result_check`` is ``matches`` when that passing run exists and lists the idea. The organization
defaults to ``GOVERNED_BLOFIN_DEMO_ORGANIZATION_ID``; a guest demo sandbox is refused. Writes
nothing (on PostgreSQL the transaction is READ ONLY) and prints no connection details.

Exit codes: 0 printed; 2 refused (no organization, guest sandbox, unreadable lab export,
database error).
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
    print(f"export_apply_requests: {message}", file=sys.stderr)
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
    from app.services.research_apply_requests import export_apply_requests

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--organization-id", help="default: GOVERNED_BLOFIN_DEMO_ORGANIZATION_ID")
    parser.add_argument("--lab-json", type=Path, default=DEFAULT_LAB_JSON)
    parser.add_argument("--no-lab", action="store_true", help="do not check results")
    args = parser.parse_args(argv)

    raw_org = args.organization_id or get_settings().governed_blofin_demo_organization_id
    try:
        organization_id = uuid.UUID(str(raw_org).strip())
    except ValueError:
        return _fail("no organization: pass --organization-id or set the bot organization id")
    lab = None
    if not args.no_lab:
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
                return _fail("a guest demo sandbox has no apply requests")
            data = export_apply_requests(session, organization_id, lab=lab)
            session.rollback()
    except Exception as exc:  # no traceback: it could name the host or the database user
        return _fail(f"the database could not be read ({type(exc).__name__})")
    print(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(run())

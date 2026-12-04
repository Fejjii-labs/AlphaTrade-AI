"""Research -> Ideas: "Ask to apply to the bot" requests on passed ideas, and their export.

The owner asks, from a passed idea's card, for the change to be prepared for the bot. This module
only **records** that request (idea, confirmed hash, the lab result it is based on, an optional
note, open / done / declined). Nothing here, or anything that reads these rows, changes a bot
setting, an env value, a strategy or an order: Claude prepares the change in a separate pull
request that the owner reviews and confirms before anything goes live.

``export_apply_requests(session, organization_id)`` is the read-only hand-off to the scheduled
morning check. It is import-safe on purpose (no settings, network, filesystem or side effects at
import time; only SQLAlchemy and the ORM rows), because the worker image has no ``scripts/``
folder and calls it directly.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.db.research_ideas import ResearchIdeaApplyRequestRow, ResearchIdeaRow
from app.schemas.research_ideas import ApplyRequest, ApplyRequestCreate, ApplyResult

logger = structlog.get_logger(__name__)

APPLY_EXPORT_VERSION = 1


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def to_apply_request(row: ResearchIdeaApplyRequestRow) -> ApplyRequest:
    return ApplyRequest(
        id=row.id,
        idea_id=row.idea_id,
        status=row.status,
        confirmed_sha256=row.confirmed_sha256,
        result=ApplyResult.model_validate(row.result),
        note=row.note,
        created_at=_aware(row.created_at) or _now(),
        resolved_at=_aware(row.resolved_at),
    )


def requests_by_idea(
    session: Session, organization_id: uuid.UUID
) -> dict[uuid.UUID, list[ApplyRequest]]:
    """Every apply request of the organization, grouped by idea, newest first (one query)."""
    out: dict[uuid.UUID, list[ApplyRequest]] = {}
    rows = session.scalars(
        select(ResearchIdeaApplyRequestRow)
        .where(ResearchIdeaApplyRequestRow.organization_id == organization_id)
        .order_by(ResearchIdeaApplyRequestRow.created_at.desc(), ResearchIdeaApplyRequestRow.id)
    )
    for row in rows:
        out.setdefault(row.idea_id, []).append(to_apply_request(row))
    return out


def _locked_idea(
    session: Session, organization_id: uuid.UUID, idea_id: uuid.UUID
) -> ResearchIdeaRow:
    row = session.scalar(
        select(ResearchIdeaRow)
        .where(ResearchIdeaRow.id == idea_id, ResearchIdeaRow.organization_id == organization_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise NotFoundError("That idea does not exist.")
    return row


def _open_request(session: Session, idea_id: uuid.UUID) -> ResearchIdeaApplyRequestRow | None:
    return session.scalar(
        select(ResearchIdeaApplyRequestRow).where(
            ResearchIdeaApplyRequestRow.idea_id == idea_id,
            ResearchIdeaApplyRequestRow.status == "open",
        )
    )


def create_apply_request(
    session: Session,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    idea_id: uuid.UUID,
    body: ApplyRequestCreate,
) -> ResearchIdeaApplyRequestRow:
    """Record the owner's request. Records only: it changes no setting, strategy or order.

    The idea must be confirmed (never withdrawn) and the hash sent must be its confirmed hash,
    so the request names exactly what was tested. At most one open request per idea: checked
    under the idea's row lock, and enforced by a partial unique index.
    """
    idea = _locked_idea(session, organization_id, idea_id)
    if idea.status != "confirmed" or idea.withdrawn_at is not None:
        raise ConflictError("Only a confirmed, tested idea can be asked to apply to the bot.")
    if not idea.confirmed_sha256 or body.confirmed_sha256 != idea.confirmed_sha256:
        raise ConflictError(
            "This request does not match the idea as it was confirmed. Reload the page."
        )
    if _open_request(session, idea.id) is not None:
        raise ConflictError("A request to apply this idea is already open.")
    note = (body.note or "").strip() or None
    row = ResearchIdeaApplyRequestRow(
        id=uuid.uuid4(),
        organization_id=organization_id,
        idea_id=idea.id,
        user_id=user_id,
        confirmed_sha256=idea.confirmed_sha256,
        result_run_key=body.result.run_key,
        result_status=body.result.status,
        result=body.result.model_dump(mode="json"),
        note=note,
        status="open",
    )
    session.add(row)
    session.commit()
    logger.info(
        "research_apply_request_created",
        idea_id=str(idea.id),
        request_id=str(row.id),
        run_key=row.result_run_key,
    )
    return row


def resolve_apply_request(
    session: Session,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    idea_id: uuid.UUID,
    request_id: uuid.UUID,
    status: str,
) -> ResearchIdeaApplyRequestRow:
    """Mark an open request done or declined (the owner, from the card)."""
    _locked_idea(session, organization_id, idea_id)  # serializes with a new request
    row = session.scalar(
        select(ResearchIdeaApplyRequestRow)
        .where(
            ResearchIdeaApplyRequestRow.id == request_id,
            ResearchIdeaApplyRequestRow.idea_id == idea_id,
            ResearchIdeaApplyRequestRow.organization_id == organization_id,
        )
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise NotFoundError("That request does not exist.")
    if row.status != "open":
        raise ConflictError(f"This request is already {row.status}.")
    row.status = status
    row.resolved_at = _now()
    row.resolved_by = user_id
    session.commit()
    logger.info(
        "research_apply_request_resolved",
        idea_id=str(idea_id),
        request_id=str(row.id),
        status=status,
    )
    return row


# --------------------------------------------------------------------------- #
# Read-only export for the scheduled morning check
# --------------------------------------------------------------------------- #


def _result_check(
    row: ResearchIdeaApplyRequestRow, runs: Mapping[str, Mapping[str, Any]] | None
) -> str:
    """not_checked (no lab export given) | matches | not_found (no passing run with that key
    that lists this idea)."""
    if runs is None:
        return "not_checked"
    run = runs.get(row.result_run_key)
    if run is None or not run.get("passed"):
        return "not_found"
    ideas = run.get("ideaIds")
    linked = isinstance(ideas, list) and str(row.idea_id) in {str(i) for i in ideas}
    return "matches" if linked else "not_found"


def export_apply_requests(
    session: Session,
    organization_id: uuid.UUID,
    *,
    lab: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The organization's open apply requests, oldest first, as plain JSON data. Read-only.

    Each request carries the idea's confirmed payload pieces the change is prepared from (title,
    precise rule, scope, confirmed hash), the result it is based on and the owner's note. When
    ``lab`` (the parsed ``research-lab.json``) is given, ``result_check`` says whether that
    passing run exists and lists the idea. Deterministic for the same database and lab export.
    """
    runs: dict[str, Mapping[str, Any]] | None = None
    if lab is not None:
        runs = {
            str(r["key"]): r
            for r in lab.get("runs") or []
            if isinstance(r, Mapping) and r.get("key") is not None
        }
    pairs = session.execute(
        select(ResearchIdeaApplyRequestRow, ResearchIdeaRow)
        .join(ResearchIdeaRow, ResearchIdeaRow.id == ResearchIdeaApplyRequestRow.idea_id)
        .where(
            ResearchIdeaApplyRequestRow.organization_id == organization_id,
            ResearchIdeaRow.organization_id == organization_id,
            ResearchIdeaApplyRequestRow.status == "open",
        )
        .order_by(ResearchIdeaApplyRequestRow.created_at, ResearchIdeaApplyRequestRow.id)
    ).all()
    requests = []
    for request, idea in pairs:
        rule = idea.rule or {}
        requests.append(
            {
                "request_id": str(request.id),
                "idea_id": str(idea.id),
                "requested_at": (_aware(request.created_at) or _now()).isoformat(),
                "owner_note": request.note,
                "confirmed_sha256": request.confirmed_sha256,
                "idea_hash_still_matches": idea.confirmed_sha256 == request.confirmed_sha256,
                "title": rule.get("title"),
                "precise_rule": {
                    "change": rule.get("change"),
                    "applies_to": rule.get("applies_to"),
                    "compared_with": rule.get("compared_with"),
                    "lab_fit": rule.get("lab_fit"),
                    "lab_note": rule.get("lab_note"),
                },
                "owner_words": idea.text,
                "family": idea.family,
                "coins": list(idea.coins or []),
                "timeframe": idea.timeframe,
                "result": dict(request.result or {}),
                "result_check": _result_check(request, runs),
            }
        )
    return {
        "export_version": APPLY_EXPORT_VERSION,
        "note": "Requests only. Prepare each change as a pull request for the owner to review; "
        "never change a bot setting, env value, strategy or order from this list.",
        "open_total": len(requests),
        "requests": requests,
    }

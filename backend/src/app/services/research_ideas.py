"""Research -> Ideas: create, draft, edit, confirm, withdraw and comment; the nightly export.

The owner writes an idea in plain words; a model drafts the precise rule
(``services/research_idea_draft``); the owner edits it and confirms it for the nightly lab run.
Only draft / confirmed / withdrawn are stored. Tested results come back through the lab's web
export (``frontend/src/lib/research-lab/research-lab.json``: runs carry ``ideaIds``, and
``ideaOutcomes`` lists ideas the lab could not express); ``idea_status`` derives the status from
it. At most ``NIGHTLY_LIMIT`` confirmed ideas are exported a night, in confirmation order.

Concurrency: every state change loads the row ``FOR UPDATE`` and re-checks its status inside
that transaction, and bumps ``revision`` when the words, scope, rule or status change. A model
draft runs after the request has answered, with no transaction open during the call; its result
is applied under a fresh lock only when the idea is still a draft at the revision the draft
started from (and the draft is still the latest one requested). Confirm carries the revision
the owner saw and is refused when the idea changed since. The 30-a-day draft cap is counted
under a per-organization PostgreSQL advisory lock, so parallel requests cannot overshoot it. The
export re-hashes every confirmed idea and skips any whose content no longer matches what was
confirmed; ``mark_exported`` stamps ``exported_at`` the first time an idea is handed to the loop,
and an exported idea can no longer be withdrawn (the API cannot see lab results, which live in the
repo; an idea only gets one after it was exported).

Nothing here places, changes or cancels an order, changes a bot setting, calls an exchange or
sends a message.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import func, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, ValidationAppError
from app.db.research_ideas import ResearchIdeaDraftRequestRow, ResearchIdeaRow
from app.providers.llm import LLMProvider
from app.schemas.research_ideas import (
    ApplyRequest,
    Idea,
    IdeaComment,
    IdeaCreate,
    IdeaExample,
    IdeaRule,
    IdeaUpdate,
)
from app.services.research_idea_draft import DraftResult, IdeaScope, draft_rule

logger = structlog.get_logger(__name__)

NIGHTLY_LIMIT = 5
MAX_COMMENTS = 50
DAILY_DRAFT_LIMIT = 30  # model drafts (create + "try drafting again") per organization, UTC day
# Longer than the worst case of one routed call (Tier A 60 s, one retry, a Tier B fallback).
DRAFT_STALE_AFTER = timedelta(minutes=5)
EXPORT_VERSION = 2


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None) -> str | None:
    aware = _aware(value)
    return None if aware is None else aware.isoformat()


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


# --------------------------------------------------------------------------- #
# Read model
# --------------------------------------------------------------------------- #


def draft_in_progress(row: ResearchIdeaRow, now: datetime | None = None) -> bool:
    """A model draft was requested and has not finished (nor gone stale)."""
    started = _aware(row.draft_started_at)
    if row.draft_state != "drafting" or started is None:
        return False
    return (now or _now()) - started < DRAFT_STALE_AFTER


def _drafting(row: ResearchIdeaRow) -> bool:
    """Only a draft can be drafting: a withdrawn or confirmed idea never shows it."""
    return row.status == "draft" and draft_in_progress(row)


def _draft_error(row: ResearchIdeaRow, drafting: bool) -> str | None:
    if row.status != "draft" or drafting:
        return None
    if row.draft_state == "drafting":
        return "interrupted"  # the worker running the draft never reported back
    return row.draft_error


def to_idea(row: ResearchIdeaRow, apply_requests: Iterable[ApplyRequest] = ()) -> Idea:
    drafting = _drafting(row)
    return Idea(
        id=row.id,
        text=row.text,
        family=row.family,  # type: ignore[arg-type]
        coins=list(row.coins or []),
        timeframe=row.timeframe,  # type: ignore[arg-type]
        examples=[IdeaExample.model_validate(e) for e in row.examples or []],
        status=row.status,  # type: ignore[arg-type]
        rule=None if row.rule is None else IdeaRule.model_validate(row.rule),
        rule_source=row.rule_source,  # type: ignore[arg-type]
        needs_writing=row.status == "draft" and row.rule is None and not drafting,
        drafting=drafting,
        draft_error=_draft_error(row, drafting),  # type: ignore[arg-type]
        draft_prompt_id=row.draft_prompt_id,
        draft_prompt_version=row.draft_prompt_version,
        draft_model=row.draft_model,
        drafted_at=_aware(row.drafted_at),
        created_at=_aware(row.created_at) or _now(),
        updated_at=_aware(row.updated_at) or _now(),
        confirmed_at=_aware(row.confirmed_at),
        confirmed_sha256=row.confirmed_sha256,
        withdrawn_at=_aware(row.withdrawn_at),
        comments=[IdeaComment.model_validate(c) for c in row.comments or []],
        revision=row.revision or 1,
        exported_at=_aware(row.exported_at),
        apply_requests=list(apply_requests),
    )


def list_ideas(session: Session, organization_id: uuid.UUID) -> list[ResearchIdeaRow]:
    """The organization's ideas, newest first."""
    return list(
        session.scalars(
            select(ResearchIdeaRow)
            .where(ResearchIdeaRow.organization_id == organization_id)
            .order_by(ResearchIdeaRow.created_at.desc(), ResearchIdeaRow.id)
        )
    )


def get_idea(session: Session, organization_id: uuid.UUID, idea_id: uuid.UUID) -> ResearchIdeaRow:
    row = session.scalar(
        select(ResearchIdeaRow).where(
            ResearchIdeaRow.id == idea_id, ResearchIdeaRow.organization_id == organization_id
        )
    )
    if row is None:
        raise NotFoundError("That idea does not exist.")
    return row


def _locked(session: Session, organization_id: uuid.UUID, idea_id: uuid.UUID) -> ResearchIdeaRow:
    """The idea, locked ``FOR UPDATE`` until this transaction ends, freshly read."""
    row = session.scalar(
        select(ResearchIdeaRow)
        .where(ResearchIdeaRow.id == idea_id, ResearchIdeaRow.organization_id == organization_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise NotFoundError("That idea does not exist.")
    return row


def _bump(row: ResearchIdeaRow) -> None:
    row.revision = (row.revision or 0) + 1


def _require_draft(row: ResearchIdeaRow, action: str) -> None:
    if row.status != "draft":
        raise ConflictError(f"Only a draft can be {action}; this idea is {row.status}.")


# --------------------------------------------------------------------------- #
# Model drafts (requested in a request, run after it, applied under a fresh lock)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class DraftJob:
    """One requested model draft. Applied only if the idea is unchanged when it finishes."""

    organization_id: uuid.UUID
    user_id: uuid.UUID
    idea_id: uuid.UUID
    token: str
    revision: int
    scope: IdeaScope


def drafts_used_today(session: Session, organization_id: uuid.UUID, now: datetime) -> int:
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(
        session.scalar(
            select(func.count())
            .select_from(ResearchIdeaDraftRequestRow)
            .where(
                ResearchIdeaDraftRequestRow.organization_id == organization_id,
                ResearchIdeaDraftRequestRow.requested_at >= start,
            )
        )
        or 0
    )


def _cap_lock_key(organization_id: uuid.UUID) -> int:
    """A stable signed 64-bit advisory-lock key for one organization's daily draft cap."""
    digest = hashlib.sha256(b"research_idea_draft_cap:" + organization_id.bytes).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def _lock_draft_cap(session: Session, organization_id: uuid.UUID) -> None:
    """Serialize count-then-insert of the daily cap per organization until this transaction
    ends. PostgreSQL only; SQLite (tests, local) serializes writers on its own."""
    if session.get_bind().dialect.name != "postgresql":
        return
    session.execute(
        text("SELECT pg_advisory_xact_lock(:key)"), {"key": _cap_lock_key(organization_id)}
    )


def _start_draft(session: Session, row: ResearchIdeaRow, user_id: uuid.UUID) -> DraftJob | None:
    """Mark the (locked) idea as drafting and count the request. None over the daily cap."""
    _lock_draft_cap(session, row.organization_id)
    now = _now()
    if drafts_used_today(session, row.organization_id, now) >= DAILY_DRAFT_LIMIT:
        row.draft_state, row.draft_token, row.draft_error = "idle", None, "daily_limit"
        return None
    session.add(
        ResearchIdeaDraftRequestRow(
            organization_id=row.organization_id, idea_id=row.id, requested_at=now
        )
    )
    token = uuid.uuid4().hex
    row.draft_state, row.draft_token, row.draft_started_at = "drafting", token, now
    row.draft_error = None
    return DraftJob(
        organization_id=row.organization_id,
        user_id=user_id,
        idea_id=row.id,
        token=token,
        revision=row.revision,
        scope=IdeaScope(
            text=row.text,
            family=row.family,
            coins=list(row.coins or []),
            timeframe=row.timeframe,
            examples=list(row.examples or []),
        ),
    )


def apply_draft_result(
    session: Session, job: DraftJob, drafted: DraftResult | None
) -> ResearchIdeaRow | None:
    """Apply a finished draft under a fresh lock, only if nothing changed since it started."""
    try:
        row = _locked(session, job.organization_id, job.idea_id)
    except NotFoundError:
        return None
    if row.draft_token != job.token:
        session.rollback()  # a newer draft was requested; that one decides
        return row
    row.draft_state, row.draft_token = "idle", None
    if row.status != "draft" or row.revision != job.revision:
        if row.status == "draft":
            row.draft_error = "discarded"
        logger.info(
            "research_idea_draft_discarded",
            idea_id=str(row.id),
            status=row.status,
            revision=row.revision,
            started_revision=job.revision,
        )
    elif drafted is None:
        row.draft_error = "unavailable"
    else:
        row.rule = drafted.rule.model_dump(mode="json")
        row.rule_source = "model"
        row.draft_prompt_id = drafted.prompt_id
        row.draft_prompt_version = drafted.prompt_version
        row.draft_model = drafted.model[:80] or None
        row.drafted_at = _now()
        row.draft_error = None
        _bump(row)
    session.commit()
    return row


def run_draft(
    engine: Engine,
    job: DraftJob,
    settings: Settings,
    llm_provider: LLMProvider | None = None,
) -> None:
    """Make the model call with no transaction open, then apply the result. Never raises."""
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    drafted: DraftResult | None = None
    try:
        with factory() as telemetry_session:  # only supplies the engine to the call record
            drafted = draft_rule(
                job.scope,
                settings=settings,
                session=telemetry_session,
                organization_id=job.organization_id,
                user_id=job.user_id,
                idea_id=job.idea_id,
                llm_provider=llm_provider,
            )
    except Exception as exc:  # draft_rule already swallows model errors; belt and braces
        logger.warning("research_idea_draft_crashed", error_type=type(exc).__name__)
    try:
        with factory() as session:
            apply_draft_result(session, job, drafted)
    except Exception as exc:
        logger.warning("research_idea_draft_apply_failed", error_type=type(exc).__name__)


# --------------------------------------------------------------------------- #
# Writes (the routes refuse guest sandboxes before calling these)
# --------------------------------------------------------------------------- #


def _examples_json(examples: Iterable[IdeaExample]) -> list[dict[str, Any]]:
    return [e.model_dump(mode="json") for e in examples]


def create_idea(
    session: Session,
    *,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    body: IdeaCreate,
) -> tuple[ResearchIdeaRow, DraftJob | None]:
    """Store the owner's idea as a draft and request its model draft (run after the request)."""
    row = ResearchIdeaRow(
        id=uuid.uuid4(),
        organization_id=organization_id,
        user_id=user_id,
        text=body.text,
        family=body.family,
        coins=list(body.coins),
        timeframe=body.timeframe,
        examples=_examples_json(body.examples),
        status="draft",
        rule=None,
        comments=[],
        revision=1,
        draft_state="idle",
    )
    session.add(row)
    session.flush()
    job = _start_draft(session, row, user_id)
    session.commit()
    return row, job


def request_redraft(
    session: Session, organization_id: uuid.UUID, user_id: uuid.UUID, idea_id: uuid.UUID
) -> tuple[ResearchIdeaRow, DraftJob | None]:
    row = _locked(session, organization_id, idea_id)
    _require_draft(row, "drafted again")
    if draft_in_progress(row):
        raise ConflictError("A draft is already being written for this idea.")
    job = _start_draft(session, row, user_id)
    session.commit()
    return row, job


def update_idea(
    session: Session, organization_id: uuid.UUID, idea_id: uuid.UUID, body: IdeaUpdate
) -> ResearchIdeaRow:
    row = _locked(session, organization_id, idea_id)
    _require_draft(row, "edited")
    fields = body.model_fields_set
    if "text" in fields and body.text is not None:
        row.text = body.text
    if "family" in fields and body.family is not None:
        row.family = body.family
    if "coins" in fields and body.coins is not None:
        row.coins = list(body.coins)
    if "timeframe" in fields:
        row.timeframe = body.timeframe
    if "examples" in fields and body.examples is not None:
        row.examples = _examples_json(body.examples)
    if "rule" in fields and body.rule is not None:
        row.rule = body.rule.model_dump(mode="json")
        row.rule_source = "owner"
        if not draft_in_progress(row):
            row.draft_error = None  # the owner's rule replaces a failed draft's reason
    _bump(row)  # a draft still running for the old content is discarded when it finishes
    session.commit()
    return row


def confirmed_payload(row: ResearchIdeaRow) -> dict[str, Any]:
    """Exactly what is pre-registered: the owner's words, the scope and the precise rule."""
    return {
        "id": str(row.id),
        "text": row.text,
        "family": row.family,
        "coins": list(row.coins or []),
        "timeframe": row.timeframe,
        "examples": list(row.examples or []),
        "rule": row.rule,
    }


def payload_sha256(payload: Mapping[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def confirm_idea(
    session: Session, organization_id: uuid.UUID, idea_id: uuid.UUID, *, revision: int
) -> ResearchIdeaRow:
    """Queue the idea for the nightly run. Needs a complete precise rule; no edits afterwards.

    ``revision`` is the one the owner saw: if the idea changed since (a draft landed, an edit
    from another tab), confirming is refused so nothing is queued that he did not read.
    """
    row = _locked(session, organization_id, idea_id)
    _require_draft(row, "confirmed")
    if row.revision != revision:
        raise ConflictError(
            "This idea changed since you opened it (for example a new draft arrived, or it was "
            "edited in another tab). Check it again, then confirm."
        )
    if draft_in_progress(row):
        raise ConflictError("A draft is still being written; confirm once it has arrived.")
    if row.rule is None:
        raise ValidationAppError("Write the precise rule before confirming the idea.")
    IdeaRule.model_validate(row.rule)  # a stored rule is always complete; check again anyway
    row.status = "confirmed"
    row.confirmed_at = _now()
    row.confirmed_sha256 = payload_sha256(confirmed_payload(row))
    _bump(row)
    session.commit()
    return row


def withdraw_idea(
    session: Session, organization_id: uuid.UUID, idea_id: uuid.UUID
) -> ResearchIdeaRow:
    row = _locked(session, organization_id, idea_id)
    if row.status not in {"draft", "confirmed"}:
        raise ConflictError(f"This idea is already {row.status}.")
    if row.exported_at is not None:
        raise ConflictError(
            "This idea was already handed to a nightly lab run, so it can no longer be "
            "withdrawn. Its result will show here."
        )
    row.status = "withdrawn"
    row.withdrawn_at = _now()
    # A draft still running is dropped when it finishes (its token no longer matches).
    row.draft_state, row.draft_token = "idle", None
    _bump(row)
    session.commit()
    return row


def add_comment(
    session: Session, organization_id: uuid.UUID, idea_id: uuid.UUID, text: str
) -> ResearchIdeaRow:
    row = _locked(session, organization_id, idea_id)
    comments = list(row.comments or [])
    if len(comments) >= MAX_COMMENTS:
        raise ValidationAppError(f"An idea holds at most {MAX_COMMENTS} comments.")
    comments.append({"text": text, "created_at": _now().isoformat()})
    row.comments = comments  # a new list, so the JSON column is marked changed
    session.commit()
    return row


# --------------------------------------------------------------------------- #
# Lab results (from the web export) and the derived status
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class LabResult:
    """What the lab export says about one idea."""

    status: str  # passed_dev | failed_dev | passed_holdout | failed_holdout | not_expressible
    run_key: str | None


def _run_ideas(run: Mapping[str, Any]) -> list[str]:
    ids = run.get("ideaIds")
    return [str(i) for i in ids] if isinstance(ids, list) else []


def lab_results(lab: Mapping[str, Any]) -> dict[str, LabResult]:
    """Index the lab export by idea id. A holdout run outranks a dev run; the newest wins.

    A run carries every idea linked to its candidate (``ideaIds``), so an idea that duplicates a
    candidate already tested shares that candidate's result.
    """
    runs = [r for r in lab.get("runs") or [] if isinstance(r, Mapping) and _run_ideas(r)]
    out: dict[str, LabResult] = {}
    for outcome in lab.get("ideaOutcomes") or []:
        if isinstance(outcome, Mapping) and outcome.get("ideaId"):
            out[str(outcome["ideaId"])] = LabResult("not_expressible", None)
    ranked = sorted(
        runs,
        key=lambda r: (r.get("set") == "holdout", str(r.get("timestamp") or ""), str(r["key"])),
    )
    for run in ranked:  # later (more decisive) entries overwrite earlier ones
        verdict = "passed" if run.get("passed") else "failed"
        stage = "holdout" if run.get("set") == "holdout" else "dev"
        for idea_id in _run_ideas(run):
            out[idea_id] = LabResult(f"{verdict}_{stage}", str(run["key"]))
    return out


def idea_status(status: str, idea_id: uuid.UUID | str, results: Mapping[str, LabResult]) -> str:
    """draft | withdrawn | waiting | passed_dev | failed_dev | passed_holdout | failed_holdout |
    not_expressible. A confirmed idea with no result is waiting for a nightly run."""
    if status != "confirmed":
        return status
    result = results.get(str(idea_id))
    return "waiting" if result is None else result.status


def waiting_ideas(
    session: Session, organization_id: uuid.UUID, results: Mapping[str, LabResult]
) -> list[ResearchIdeaRow]:
    """Confirmed, never-withdrawn ideas without a lab result, in confirmation order."""
    rows = session.scalars(
        select(ResearchIdeaRow)
        .where(
            ResearchIdeaRow.organization_id == organization_id,
            ResearchIdeaRow.status == "confirmed",
            ResearchIdeaRow.withdrawn_at.is_(None),
        )
        .order_by(ResearchIdeaRow.confirmed_at, ResearchIdeaRow.id)
    )
    return [row for row in rows if str(row.id) not in results]


def _intact(row: ResearchIdeaRow, payload: Mapping[str, Any]) -> bool:
    """The stored content still hashes to what the owner confirmed."""
    if row.confirmed_sha256 and payload_sha256(payload) == row.confirmed_sha256:
        return True
    logger.warning("research_idea_export_hash_mismatch", idea_id=str(row.id))
    return False


def export_for_tonight(
    session: Session,
    organization_id: uuid.UUID,
    lab: Mapping[str, Any],
    *,
    limit: int = NIGHTLY_LIMIT,
) -> dict[str, Any]:
    """The ideas the nightly loop tests tonight (at most ``limit``), as plain JSON data.

    Read-only. Deterministic for the same database and lab export (no clock). Each idea carries
    its canonical confirmed payload and SHA-256 so the loop can check it; an idea whose stored
    content no longer matches its confirmed hash is skipped (and logged).
    """
    checked = []
    skipped = 0
    for row in waiting_ideas(session, organization_id, lab_results(lab)):
        payload = confirmed_payload(row)
        if _intact(row, payload):
            checked.append((row, payload))
        else:
            skipped += 1
    ideas = []
    for position, (row, payload) in enumerate(checked[:limit], start=1):
        rule = row.rule or {}
        ideas.append(
            {
                "id": str(row.id),
                "queue_position": position,
                "title": rule.get("title"),
                "precise_rule": {
                    "change": rule.get("change"),
                    "applies_to": rule.get("applies_to"),
                    "compared_with": rule.get("compared_with"),
                    "lab_fit": rule.get("lab_fit"),
                    "lab_note": rule.get("lab_note"),
                },
                "owner_words": row.text,
                "family": row.family,
                "coins": list(row.coins or []),
                "timeframe": row.timeframe,
                "example_setups": list(row.examples or []),
                "confirmed_at": _iso(row.confirmed_at),
                "confirmed_payload": payload,
                "confirmed_sha256": row.confirmed_sha256,
            }
        )
    return {
        "export_version": EXPORT_VERSION,
        "nightly_limit": limit,
        "waiting_total": len(checked),
        "waiting_after_tonight": max(0, len(checked) - limit),
        "skipped_changed_after_confirm": skipped,
        "ideas": ideas,
    }


def mark_exported(
    session: Session,
    organization_id: uuid.UUID,
    idea_ids: Iterable[uuid.UUID | str],
    now: datetime | None = None,
) -> int:
    """Stamp ``exported_at`` on ideas the nightly export handed to the loop (first time only).

    The only write of the export, in its own short transaction after the read-only one. Once
    stamped, the idea can no longer be withdrawn. Returns how many rows were stamped.
    """
    ids = [uuid.UUID(str(i)) for i in idea_ids]
    if not ids:
        return 0
    result = session.execute(
        update(ResearchIdeaRow)
        .where(
            ResearchIdeaRow.organization_id == organization_id,
            ResearchIdeaRow.id.in_(ids),
            ResearchIdeaRow.status == "confirmed",
            ResearchIdeaRow.exported_at.is_(None),
        )
        .values(exported_at=now or _now())
        .execution_options(synchronize_session=False)
    )
    session.commit()
    return int(getattr(result, "rowcount", 0) or 0)

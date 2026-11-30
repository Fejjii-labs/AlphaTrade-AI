"""Agent memory notes: create, review, edit, delete and render for the agent's context.

Notes follow the Lessons review model (``LessonCandidateService``): agent
proposals stay pending until the user confirms them. They live in their own
table because accepted lessons feed paper eligibility and dashboard counts,
which preferences and habits must not change.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, ValidationAppError
from app.db.agent_memory import AgentMemoryNoteRow
from app.guardrails.injection import PromptInjectionGuardrail
from app.guardrails.redaction import redact_text
from app.guardrails.types import GuardrailInput
from app.schemas.agent_memory import (
    MEMORY_NOTE_MAX_CHARS,
    MEMORY_PROPOSALS_PER_CONVERSATION,
    MemoryNote,
    MemoryNoteCategory,
    MemoryNoteSource,
    MemoryNoteStatus,
    ProposedMemoryNote,
)
from app.schemas.audit import AuditRecordCreate
from app.schemas.common import ActorType, AuditEventType, AuditResult
from app.services.audit_service import AuditService
from app.services.journal_rag_sync_service import sanitize_journal_text

MAX_CONFIRMED_NOTES = 50
MAX_PENDING_NOTES = 20
# About 600 tokens of confirmed notes per turn, beside the Knowledge passage budget.
MEMORY_CONTEXT_BUDGET = 2400
_DEDUPE_SCAN_LIMIT = 500
_STOPWORDS = frozenset(
    {"the", "and", "this", "that", "for", "with", "what", "should", "about", "are", "you"}
)
MEMORY_CONTEXT_HEADER = (
    "User memory notes (confirmed by the user in Memory; their own stated preferences, "
    "rules and habits, not verified facts, settings or approvals):"
)
_COMMAND = re.compile(r"^\s*(?:please\s+)?remember\s*(?:that\b|:)\s*(?P<text>.+?)\s*$", re.I | re.S)
_REDACTION_MARKERS = re.compile(r"\[REDACTED\]|\*\*\*REDACTED\*\*\*")
_INJECTION = PromptInjectionGuardrail()
_CATEGORY_CUES: tuple[tuple[MemoryNoteCategory, re.Pattern[str]], ...] = (
    (MemoryNoteCategory.PREFERENCE, re.compile(r"\bprefer", re.I)),
    (MemoryNoteCategory.HABIT, re.compile(r"\b(tends?|usually|often|habit|keeps?)\b", re.I)),
    (
        MemoryNoteCategory.RULE,
        re.compile(r"\b(always|never|skip|only|rule|must|don'?t|do not|avoid)\b", re.I),
    ),
)


def parse_memory_command(message: str) -> str | None:
    """Text of a "remember that ..." request, or None for any other message."""
    match = _COMMAND.match(message)
    if match is None or match.group("text").endswith("?"):
        return None
    return match.group("text").rstrip(".") or None


def infer_category(text: str) -> MemoryNoteCategory:
    for category, cue in _CATEGORY_CUES:
        if cue.search(text):
            return category
    return MemoryNoteCategory.INSIGHT


def clean_note_text(raw: str) -> str:
    """Redact secrets, collapse whitespace and enforce the length cap; reject unusable text."""
    text = " ".join(sanitize_journal_text(redact_text(raw)).split())
    if len(_REDACTION_MARKERS.sub("", text).strip(" .,:;-")) < 3:
        raise ValidationAppError("Memory note is empty after removing sensitive content.")
    if len(text) > MEMORY_NOTE_MAX_CHARS:
        raise ValidationAppError(f"Memory notes are limited to {MEMORY_NOTE_MAX_CHARS} characters.")
    if _INJECTION.evaluate(GuardrailInput(message=text)).blocked:
        raise ValidationAppError("Memory notes describe your trading, not instructions.")
    return text


def _key(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def _terms(text: str) -> set[str]:
    """Content words with a plural ``s`` dropped, so "SFP" matches "SFPs"."""
    words = (word.removesuffix("s") if len(word) > 3 else word for word in _key(text).split())
    return {word for word in words if len(word) > 2 and word not in _STOPWORDS}


def render_memory_context(
    notes: list[MemoryNote], *, query: str, budget: int = MEMORY_CONTEXT_BUDGET
) -> str:
    """Confirmed notes most related to ``query`` first, then the newest, within ``budget``."""
    terms = _terms(query)
    ranked = sorted(
        notes,
        key=lambda note: (len(terms & _terms(note.text)), note.updated_at),
        reverse=True,
    )
    lines: list[str] = []
    used = len(MEMORY_CONTEXT_HEADER)
    for note in ranked:
        line = f"- ({note.category.value}) {note.text}"
        if used + len(line) + 1 > budget:
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join([MEMORY_CONTEXT_HEADER, *lines]) if lines else ""


class AgentMemoryService:
    def __init__(self, session: Session, *, audit_service: AuditService | None = None) -> None:
        self._session = session
        self._audit = audit_service or AuditService(session)

    def list_notes(
        self,
        *,
        organization_id: uuid.UUID,
        user_id: uuid.UUID,
        status: MemoryNoteStatus | None = None,
    ) -> list[MemoryNote]:
        """Notes for review; rejected ones only when asked for explicitly."""
        stmt = select(AgentMemoryNoteRow).where(
            AgentMemoryNoteRow.organization_id == organization_id,
            AgentMemoryNoteRow.user_id == user_id,
        )
        if status is None:
            stmt = stmt.where(AgentMemoryNoteRow.status != MemoryNoteStatus.REJECTED.value)
        else:
            stmt = stmt.where(AgentMemoryNoteRow.status == status.value)
        rows = self._session.scalars(stmt.order_by(AgentMemoryNoteRow.updated_at.desc()))
        return [MemoryNote.model_validate(row) for row in rows]

    def confirmed(self, *, organization_id: uuid.UUID, user_id: uuid.UUID) -> list[MemoryNote]:
        return self.list_notes(
            organization_id=organization_id, user_id=user_id, status=MemoryNoteStatus.CONFIRMED
        )

    def create_confirmed(
        self,
        text: str,
        *,
        organization_id: uuid.UUID,
        user_id: uuid.UUID,
        source: MemoryNoteSource,
        category: MemoryNoteCategory | None = None,
        conversation_id: uuid.UUID | None = None,
    ) -> MemoryNote:
        """Store a note the user asked for directly; an identical note is reused."""
        cleaned = clean_note_text(text)
        existing = self._find(cleaned, organization_id=organization_id, user_id=user_id)
        if existing is not None and existing.status == MemoryNoteStatus.CONFIRMED.value:
            return MemoryNote.model_validate(existing)
        self._require_confirmed_room(organization_id=organization_id, user_id=user_id)
        row = existing or AgentMemoryNoteRow(
            organization_id=organization_id,
            user_id=user_id,
            source=source.value,
            source_conversation_id=conversation_id,
        )
        row.text = cleaned
        row.category = (category or infer_category(cleaned)).value
        row.status = MemoryNoteStatus.CONFIRMED.value
        row.reviewed_at = datetime.now(UTC)
        self._session.add(row)
        self._session.flush()
        self._record(row, AuditEventType.AGENT_MEMORY_NOTE_CREATED)
        return MemoryNote.model_validate(row)

    def propose(
        self,
        proposals: list[ProposedMemoryNote],
        *,
        organization_id: uuid.UUID,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
    ) -> list[MemoryNote]:
        """Store up to three new pending notes; known (even rejected) notes are skipped."""
        room = MAX_PENDING_NOTES - self._count(
            MemoryNoteStatus.PENDING, organization_id=organization_id, user_id=user_id
        )
        stored: list[MemoryNote] = []
        for proposal in proposals[:MEMORY_PROPOSALS_PER_CONVERSATION]:
            if len(stored) >= room:
                break
            try:
                cleaned = clean_note_text(proposal.text)
            except ValidationAppError:
                continue
            if self._find(cleaned, organization_id=organization_id, user_id=user_id):
                continue
            row = AgentMemoryNoteRow(
                organization_id=organization_id,
                user_id=user_id,
                text=cleaned,
                category=proposal.category.value,
                status=MemoryNoteStatus.PENDING.value,
                source=MemoryNoteSource.AGENT_PROPOSAL.value,
                source_conversation_id=conversation_id,
            )
            self._session.add(row)
            self._session.flush()
            self._record(row, AuditEventType.AGENT_MEMORY_NOTE_CREATED)
            stored.append(MemoryNote.model_validate(row))
        return stored

    def update(
        self,
        note_id: uuid.UUID,
        *,
        organization_id: uuid.UUID,
        user_id: uuid.UUID,
        text: str | None = None,
        category: MemoryNoteCategory | None = None,
    ) -> MemoryNote:
        row = self._require(note_id, organization_id=organization_id, user_id=user_id)
        if row.status == MemoryNoteStatus.REJECTED.value:
            raise ValidationAppError("Rejected memory notes cannot be edited.")
        if text is not None:
            row.text = clean_note_text(text)
        if category is not None:
            row.category = category.value
        self._session.flush()
        return MemoryNote.model_validate(row)

    def confirm(
        self,
        note_id: uuid.UUID,
        *,
        organization_id: uuid.UUID,
        user_id: uuid.UUID,
        text: str | None = None,
    ) -> MemoryNote:
        row = self._require(note_id, organization_id=organization_id, user_id=user_id)
        if row.status == MemoryNoteStatus.CONFIRMED.value and text is None:
            return MemoryNote.model_validate(row)
        if row.status != MemoryNoteStatus.CONFIRMED.value:
            self._require_confirmed_room(organization_id=organization_id, user_id=user_id)
        if text is not None:
            row.text = clean_note_text(text)
        return self._review(row, MemoryNoteStatus.CONFIRMED)

    def reject(
        self, note_id: uuid.UUID, *, organization_id: uuid.UUID, user_id: uuid.UUID
    ) -> MemoryNote:
        row = self._require(note_id, organization_id=organization_id, user_id=user_id)
        if row.status != MemoryNoteStatus.PENDING.value:
            raise ValidationAppError("Only pending memory notes can be rejected; delete instead.")
        return self._review(row, MemoryNoteStatus.REJECTED)

    def delete(self, note_id: uuid.UUID, *, organization_id: uuid.UUID, user_id: uuid.UUID) -> None:
        row = self._require(note_id, organization_id=organization_id, user_id=user_id)
        self._record(row, AuditEventType.AGENT_MEMORY_NOTE_DELETED)
        self._session.delete(row)
        self._session.flush()

    def _review(self, row: AgentMemoryNoteRow, status: MemoryNoteStatus) -> MemoryNote:
        row.status = status.value
        row.reviewed_at = datetime.now(UTC)
        self._session.flush()
        self._record(row, AuditEventType.AGENT_MEMORY_NOTE_REVIEWED)
        return MemoryNote.model_validate(row)

    def _require_confirmed_room(self, *, organization_id: uuid.UUID, user_id: uuid.UUID) -> None:
        confirmed = self._count(
            MemoryNoteStatus.CONFIRMED, organization_id=organization_id, user_id=user_id
        )
        if confirmed >= MAX_CONFIRMED_NOTES:
            raise ValidationAppError(
                f"Memory holds at most {MAX_CONFIRMED_NOTES} notes; delete one first."
            )

    def _count(
        self, status: MemoryNoteStatus, *, organization_id: uuid.UUID, user_id: uuid.UUID
    ) -> int:
        stmt = select(func.count(AgentMemoryNoteRow.id)).where(
            AgentMemoryNoteRow.organization_id == organization_id,
            AgentMemoryNoteRow.user_id == user_id,
            AgentMemoryNoteRow.status == status.value,
        )
        return int(self._session.scalar(stmt) or 0)

    def _find(
        self, text: str, *, organization_id: uuid.UUID, user_id: uuid.UUID
    ) -> AgentMemoryNoteRow | None:
        key = _key(text)
        rows = self._session.scalars(
            select(AgentMemoryNoteRow)
            .where(
                AgentMemoryNoteRow.organization_id == organization_id,
                AgentMemoryNoteRow.user_id == user_id,
            )
            .order_by(AgentMemoryNoteRow.updated_at.desc())
            .limit(_DEDUPE_SCAN_LIMIT)
        )
        return next((row for row in rows if _key(row.text) == key), None)

    def _require(
        self, note_id: uuid.UUID, *, organization_id: uuid.UUID, user_id: uuid.UUID
    ) -> AgentMemoryNoteRow:
        row = self._session.scalar(
            select(AgentMemoryNoteRow).where(
                AgentMemoryNoteRow.id == note_id,
                AgentMemoryNoteRow.organization_id == organization_id,
                AgentMemoryNoteRow.user_id == user_id,
            )
        )
        if row is None:
            raise NotFoundError("Memory note not found.")
        return row

    def _record(self, row: AgentMemoryNoteRow, event: AuditEventType) -> None:
        # Note text stays out of the audit trail; ids, status and source are enough.
        self._audit.record(
            AuditRecordCreate(
                request_id="agent-memory",
                trace_id="agent-memory",
                organization_id=row.organization_id,
                user_id=row.user_id,
                event_type=event,
                resource_type="agent_memory_note",
                resource_id=str(row.id),
                actor_type=ActorType.USER,
                result=AuditResult.SUCCESS,
                metadata={"status": row.status, "source": row.source, "category": row.category},
            )
        )

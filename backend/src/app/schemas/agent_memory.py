"""Agent memory note contracts: short user-reviewed facts the agent recalls."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import Field

from app.schemas.common import ORMModel, StrictModel

MEMORY_NOTE_MAX_CHARS = 280
MEMORY_PROPOSALS_PER_CONVERSATION = 3


class MemoryNoteCategory(StrEnum):
    PREFERENCE = "preference"
    RULE = "rule"
    HABIT = "habit"
    INSIGHT = "insight"


class MemoryNoteStatus(StrEnum):
    """Same review lifecycle as Lessons: proposals wait for the user."""

    PENDING = "pending"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class MemoryNoteSource(StrEnum):
    USER_COMMAND = "user_command"
    AGENT_PROPOSAL = "agent_proposal"
    MANUAL = "manual"


class MemoryNote(ORMModel):
    id: UUID
    text: str
    category: MemoryNoteCategory
    status: MemoryNoteStatus
    source: MemoryNoteSource
    source_conversation_id: UUID | None = None
    created_at: datetime
    updated_at: datetime
    reviewed_at: datetime | None = None


class MemoryNoteList(StrictModel):
    items: list[MemoryNote]
    confirmed_limit: int
    max_chars: int


class MemoryNoteCreate(StrictModel):
    """A note the user writes on the Memory page; it is confirmed on creation."""

    text: str = Field(min_length=1, max_length=MEMORY_NOTE_MAX_CHARS)
    category: MemoryNoteCategory = MemoryNoteCategory.PREFERENCE


class MemoryNoteUpdate(StrictModel):
    text: str | None = Field(default=None, min_length=1, max_length=MEMORY_NOTE_MAX_CHARS)
    category: MemoryNoteCategory | None = None


class MemoryNoteConfirm(StrictModel):
    """Confirm a pending note, optionally with edited text."""

    text: str | None = Field(default=None, min_length=1, max_length=MEMORY_NOTE_MAX_CHARS)


class MemoryProposalRequest(StrictModel):
    conversation_id: UUID


class MemoryProposalResult(StrictModel):
    proposed: list[MemoryNote]
    unavailable_reason: str | None = None


class ProposedMemoryNote(StrictModel):
    """Model output for one proposal; never stored without redaction and caps."""

    text: str
    category: MemoryNoteCategory


class MemoryProposalPlan(StrictModel):
    notes: list[ProposedMemoryNote]

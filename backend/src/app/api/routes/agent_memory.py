"""Agent memory notes: list, write, review, edit and delete; propose at conversation end.

Only confirmed notes reach the agent. Proposals stay pending until the user
confirms, edits or rejects them.
"""

from __future__ import annotations

import uuid

import structlog
from fastapi import APIRouter, Depends, Query, Response, status
from starlette.concurrency import run_in_threadpool

from app.core.dependencies import SessionDep, SettingsDep
from app.interactive_agent.memory import (
    TRANSCRIPT_TURNS,
    MemoryProposer,
    transcript_payload,
)
from app.schemas.agent_memory import (
    MEMORY_NOTE_MAX_CHARS,
    MemoryNote,
    MemoryNoteConfirm,
    MemoryNoteCreate,
    MemoryNoteList,
    MemoryNoteSource,
    MemoryNoteStatus,
    MemoryNoteUpdate,
    MemoryProposalRequest,
    MemoryProposalResult,
)
from app.security.rate_limit import tenant_rate_limit_dependency
from app.security.rbac import TraderDep
from app.services.agent_memory_service import MAX_CONFIRMED_NOTES, AgentMemoryService
from app.services.conversation_service import ConversationService

logger = structlog.get_logger(__name__)
router = APIRouter(prefix="/agent/memory", tags=["agent"])
_proposal_rate_limit = tenant_rate_limit_dependency(
    "agent:memory_propose", limit=30, window_seconds=3600, ip_limit=60, user_limit=30
)
PROPOSALS_UNAVAILABLE = "Memory suggestions are unavailable right now; try again later."


@router.get("", response_model=MemoryNoteList, summary="List memory notes")
async def list_memory_notes(
    tenant: TraderDep,
    session: SessionDep,
    status_filter: MemoryNoteStatus | None = Query(default=None, alias="status"),
) -> MemoryNoteList:
    items = AgentMemoryService(session).list_notes(
        organization_id=tenant.organization_id, user_id=tenant.user_id, status=status_filter
    )
    return MemoryNoteList(
        items=items, confirmed_limit=MAX_CONFIRMED_NOTES, max_chars=MEMORY_NOTE_MAX_CHARS
    )


@router.post(
    "",
    response_model=MemoryNote,
    status_code=status.HTTP_201_CREATED,
    summary="Write a confirmed memory note",
)
async def create_memory_note(
    body: MemoryNoteCreate, tenant: TraderDep, session: SessionDep
) -> MemoryNote:
    note = AgentMemoryService(session).create_confirmed(
        body.text,
        organization_id=tenant.organization_id,
        user_id=tenant.user_id,
        source=MemoryNoteSource.MANUAL,
        category=body.category,
    )
    session.commit()
    return note


@router.post(
    "/propose",
    response_model=MemoryProposalResult,
    summary="Propose up to 3 pending memory notes from a conversation",
    dependencies=[Depends(_proposal_rate_limit)],
)
async def propose_memory_notes(
    body: MemoryProposalRequest, tenant: TraderDep, session: SessionDep, settings: SettingsDep
) -> MemoryProposalResult:
    org, user = tenant.organization_id, tenant.user_id
    conversations = ConversationService(session)
    conversation = conversations.require(body.conversation_id, organization_id=org, user_id=user)
    turns = conversations.history_turns(conversation, limit=TRANSCRIPT_TURNS)
    if not any(turn.role == "user" for turn in turns):
        return MemoryProposalResult(proposed=[])
    service = AgentMemoryService(session)
    payload = transcript_payload(turns, service.list_notes(organization_id=org, user_id=user))
    # No transaction stays open while the model runs.
    session.commit()
    try:
        plan = await run_in_threadpool(
            MemoryProposer(settings).propose,
            organization_id=org,
            user_id=user,
            conversation_id=conversation.id,
            payload=payload,
        )
    except Exception as exc:
        logger.warning("agent_memory_proposal_unavailable", error_type=type(exc).__name__)
        return MemoryProposalResult(proposed=[], unavailable_reason=PROPOSALS_UNAVAILABLE)
    proposed = service.propose(
        plan.notes, organization_id=org, user_id=user, conversation_id=conversation.id
    )
    session.commit()
    return MemoryProposalResult(proposed=proposed)


@router.patch("/{note_id}", response_model=MemoryNote, summary="Edit a memory note")
async def update_memory_note(
    note_id: uuid.UUID, body: MemoryNoteUpdate, tenant: TraderDep, session: SessionDep
) -> MemoryNote:
    note = AgentMemoryService(session).update(
        note_id,
        organization_id=tenant.organization_id,
        user_id=tenant.user_id,
        text=body.text,
        category=body.category,
    )
    session.commit()
    return note


@router.post("/{note_id}/confirm", response_model=MemoryNote, summary="Confirm a memory note")
async def confirm_memory_note(
    note_id: uuid.UUID, body: MemoryNoteConfirm, tenant: TraderDep, session: SessionDep
) -> MemoryNote:
    note = AgentMemoryService(session).confirm(
        note_id, organization_id=tenant.organization_id, user_id=tenant.user_id, text=body.text
    )
    session.commit()
    return note


@router.post("/{note_id}/reject", response_model=MemoryNote, summary="Reject a proposed note")
async def reject_memory_note(
    note_id: uuid.UUID, tenant: TraderDep, session: SessionDep
) -> MemoryNote:
    note = AgentMemoryService(session).reject(
        note_id, organization_id=tenant.organization_id, user_id=tenant.user_id
    )
    session.commit()
    return note


@router.delete("/{note_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a memory note")
async def delete_memory_note(
    note_id: uuid.UUID, tenant: TraderDep, session: SessionDep
) -> Response:
    AgentMemoryService(session).delete(
        note_id, organization_id=tenant.organization_id, user_id=tenant.user_id
    )
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)

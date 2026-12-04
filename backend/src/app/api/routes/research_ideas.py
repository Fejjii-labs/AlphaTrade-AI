"""Research -> Ideas: the owner's rule-change ideas for the nightly lab run.

Owner only and tenant-scoped. A guest demo sandbox reads three made-up sample ideas and cannot
write (refused by the guest gate and again here, before any model call). Creating an idea, or
drafting it again, makes one routed model call that drafts the precise rule; confirming queues it
for the nightly lab run. Nothing here places, changes or cancels an order, changes a bot setting,
calls an exchange or sends a message.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, status

from app.core.dependencies import SessionDep, SettingsDep
from app.core.guest_sandbox import ensure_not_guest
from app.repositories.watcher_watchlist import WatcherWatchlistRepository
from app.schemas.research_ideas import (
    Idea,
    IdeaCommentCreate,
    IdeaCreate,
    IdeasResponse,
    IdeaUpdate,
)
from app.security.rbac import OwnerDep
from app.security.tenant import TenantContext
from app.services import research_ideas as service
from app.services.research_ideas_sample import SAMPLE_WATCHLIST, sample_ideas

router = APIRouter(prefix="/research/ideas", tags=["research"])

_WHAT = "research_ideas"


def _guard(tenant: TenantContext) -> None:
    ensure_not_guest(tenant, what=_WHAT)


@router.get("", response_model=IdeasResponse, summary="The owner's ideas and their queue")
def list_research_ideas(tenant: OwnerDep, session: SessionDep) -> IdeasResponse:
    if tenant.is_guest_sandbox:
        return IdeasResponse(
            sample=True,
            nightly_limit=service.NIGHTLY_LIMIT,
            watchlist=list(SAMPLE_WATCHLIST),
            ideas=sample_ideas(),
        )
    config = WatcherWatchlistRepository(session).load(tenant.organization_id)
    return IdeasResponse(
        sample=False,
        nightly_limit=service.NIGHTLY_LIMIT,
        watchlist=[slot.symbol for slot in config.slots if slot.enabled],
        ideas=[service.to_idea(row) for row in service.list_ideas(session, tenant.organization_id)],
    )


@router.post(
    "",
    response_model=Idea,
    status_code=status.HTTP_201_CREATED,
    summary="Propose an idea; the precise rule is drafted by a model (editable, not queued)",
)
def create_research_idea(
    body: IdeaCreate, tenant: OwnerDep, session: SessionDep, settings: SettingsDep
) -> Idea:
    _guard(tenant)
    row = service.create_idea(
        session,
        organization_id=tenant.organization_id,
        user_id=tenant.user_id,
        body=body,
        settings=settings,
    )
    return service.to_idea(row)


@router.post("/{idea_id}/draft", response_model=Idea, summary="Draft the precise rule again")
def redraft_research_idea(
    idea_id: UUID, tenant: OwnerDep, session: SessionDep, settings: SettingsDep
) -> Idea:
    _guard(tenant)
    row = service.get_idea(session, tenant.organization_id, idea_id)
    return service.to_idea(service.redraft_idea(session, row, settings=settings))


@router.patch("/{idea_id}", response_model=Idea, summary="Edit a draft idea or its precise rule")
def update_research_idea(
    idea_id: UUID, body: IdeaUpdate, tenant: OwnerDep, session: SessionDep
) -> Idea:
    _guard(tenant)
    row = service.get_idea(session, tenant.organization_id, idea_id)
    return service.to_idea(service.update_idea(session, row, body))


@router.post(
    "/{idea_id}/confirm",
    response_model=Idea,
    summary="Confirm for tonight: queue the idea, exactly as written, for the nightly lab run",
)
def confirm_research_idea(idea_id: UUID, tenant: OwnerDep, session: SessionDep) -> Idea:
    _guard(tenant)
    row = service.get_idea(session, tenant.organization_id, idea_id)
    return service.to_idea(service.confirm_idea(session, row))


@router.post("/{idea_id}/withdraw", response_model=Idea, summary="Withdraw an idea before it runs")
def withdraw_research_idea(idea_id: UUID, tenant: OwnerDep, session: SessionDep) -> Idea:
    _guard(tenant)
    row = service.get_idea(session, tenant.organization_id, idea_id)
    return service.to_idea(service.withdraw_idea(session, row))


@router.post("/{idea_id}/comments", response_model=Idea, summary="Add a comment to an idea")
def comment_research_idea(
    idea_id: UUID, body: IdeaCommentCreate, tenant: OwnerDep, session: SessionDep
) -> Idea:
    _guard(tenant)
    row = service.get_idea(session, tenant.organization_id, idea_id)
    return service.to_idea(service.add_comment(session, row, body.text))

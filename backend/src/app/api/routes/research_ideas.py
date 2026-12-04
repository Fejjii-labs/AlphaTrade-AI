"""Research -> Ideas: the owner's rule-change ideas for the nightly lab run.

Owner only and tenant-scoped. A guest demo sandbox reads three made-up sample ideas and cannot
write (refused by the guest gate and again here, before any model call). Creating an idea, or
drafting it again, answers at once with the idea marked "drafting"; one routed model call then
drafts the precise rule after the response (at most 30 drafts per organization a UTC day), and
the page refreshes until it lands. Confirming (with the revision the owner saw) queues the idea
for the nightly lab run. On a passed idea the owner can ask for it to be applied to the bot: that
only records the request (open / done / declined). Nothing here places, changes or cancels an
order, changes a bot setting, an env value or a strategy, calls an exchange or sends a message.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, status
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.dependencies import SessionDep, SettingsDep
from app.core.guest_sandbox import ensure_not_guest
from app.db.research_ideas import ResearchIdeaRow
from app.repositories.watcher_watchlist import WatcherWatchlistRepository
from app.schemas.research_ideas import (
    ApplyRequestCreate,
    ApplyRequestResolve,
    Idea,
    IdeaCommentCreate,
    IdeaConfirm,
    IdeaCreate,
    IdeasResponse,
    IdeaUpdate,
)
from app.security.rbac import OwnerDep
from app.security.tenant import TenantContext
from app.services import research_apply_requests as apply_service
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
    requests = apply_service.requests_by_idea(session, tenant.organization_id)
    return IdeasResponse(
        sample=False,
        nightly_limit=service.NIGHTLY_LIMIT,
        watchlist=[slot.symbol for slot in config.slots if slot.enabled],
        ideas=[
            service.to_idea(row, requests.get(row.id, ()))
            for row in service.list_ideas(session, tenant.organization_id)
        ],
    )


def _with_requests(session: Session, row: ResearchIdeaRow) -> Idea:
    requests = apply_service.requests_by_idea(session, row.organization_id)
    return service.to_idea(row, requests.get(row.id, ()))


@router.post(
    "",
    response_model=Idea,
    status_code=status.HTTP_201_CREATED,
    summary="Propose an idea; the precise rule is drafted by a model (editable, not queued)",
)
def create_research_idea(
    body: IdeaCreate,
    tenant: OwnerDep,
    session: SessionDep,
    settings: SettingsDep,
    background: BackgroundTasks,
) -> Idea:
    _guard(tenant)
    row, job = service.create_idea(
        session, organization_id=tenant.organization_id, user_id=tenant.user_id, body=body
    )
    idea = service.to_idea(row)
    _schedule(background, session, job, settings)
    return idea


@router.post(
    "/{idea_id}/draft",
    response_model=Idea,
    summary="Draft the precise rule again (answers at once; the draft lands when ready)",
)
def redraft_research_idea(
    idea_id: UUID,
    tenant: OwnerDep,
    session: SessionDep,
    settings: SettingsDep,
    background: BackgroundTasks,
) -> Idea:
    _guard(tenant)
    row, job = service.request_redraft(session, tenant.organization_id, tenant.user_id, idea_id)
    idea = service.to_idea(row)
    _schedule(background, session, job, settings)
    return idea


def _schedule(
    background: BackgroundTasks, session: Session, job: service.DraftJob | None, settings: Settings
) -> None:
    """Run the model call after the response, on its own sessions (none held during the call)."""
    if job is None:
        return
    bind = session.get_bind()
    background.add_task(service.run_draft, getattr(bind, "engine", bind), job, settings)


@router.patch("/{idea_id}", response_model=Idea, summary="Edit a draft idea or its precise rule")
def update_research_idea(
    idea_id: UUID, body: IdeaUpdate, tenant: OwnerDep, session: SessionDep
) -> Idea:
    _guard(tenant)
    return service.to_idea(service.update_idea(session, tenant.organization_id, idea_id, body))


@router.post(
    "/{idea_id}/confirm",
    response_model=Idea,
    summary="Confirm for tonight: queue the idea, exactly as written, for the nightly lab run",
)
def confirm_research_idea(
    idea_id: UUID, body: IdeaConfirm, tenant: OwnerDep, session: SessionDep
) -> Idea:
    _guard(tenant)
    return service.to_idea(
        service.confirm_idea(session, tenant.organization_id, idea_id, revision=body.revision)
    )


@router.post(
    "/{idea_id}/withdraw",
    response_model=Idea,
    summary="Withdraw an idea before the nightly export has handed it to the lab",
)
def withdraw_research_idea(idea_id: UUID, tenant: OwnerDep, session: SessionDep) -> Idea:
    _guard(tenant)
    return _with_requests(session, service.withdraw_idea(session, tenant.organization_id, idea_id))


@router.post("/{idea_id}/comments", response_model=Idea, summary="Add a comment to an idea")
def comment_research_idea(
    idea_id: UUID, body: IdeaCommentCreate, tenant: OwnerDep, session: SessionDep
) -> Idea:
    _guard(tenant)
    row = service.add_comment(session, tenant.organization_id, idea_id, body.text)
    return _with_requests(session, row)


@router.post(
    "/{idea_id}/apply-requests",
    response_model=Idea,
    status_code=status.HTTP_201_CREATED,
    summary="Ask to apply a passed idea to the bot (records the request only; changes nothing)",
)
def request_apply_research_idea(
    idea_id: UUID, body: ApplyRequestCreate, tenant: OwnerDep, session: SessionDep
) -> Idea:
    _guard(tenant)
    apply_service.create_apply_request(
        session,
        organization_id=tenant.organization_id,
        user_id=tenant.user_id,
        idea_id=idea_id,
        body=body,
    )
    return _with_requests(session, service.get_idea(session, tenant.organization_id, idea_id))


@router.post(
    "/{idea_id}/apply-requests/{request_id}/resolve",
    response_model=Idea,
    summary="Mark an open apply request done or declined (records only; changes nothing)",
)
def resolve_apply_research_idea(
    idea_id: UUID,
    request_id: UUID,
    body: ApplyRequestResolve,
    tenant: OwnerDep,
    session: SessionDep,
) -> Idea:
    _guard(tenant)
    apply_service.resolve_apply_request(
        session,
        organization_id=tenant.organization_id,
        user_id=tenant.user_id,
        idea_id=idea_id,
        request_id=request_id,
        status=body.status,
    )
    return _with_requests(session, service.get_idea(session, tenant.organization_id, idea_id))

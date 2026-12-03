"""Interactive agent API. Turns propose. Confirm is a separate request.

Images and documents are uploaded through ``/agent/attachments`` and read by a
turn that names them. The legacy screenshot and voice contract routes still
accept no image or audio bytes.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Request, Response, UploadFile
from starlette.concurrency import run_in_threadpool

from app.api.knowledge_file_route import KnowledgeFileRoute
from app.core.dependencies import AuditServiceDep, SessionDep, SettingsDep
from app.evidence_pipeline.service import CanonicalEvidenceService
from app.interactive_agent.canonical_market import CanonicalPerpetualQuoteReader
from app.interactive_agent.contracts import (
    AgentAttachment,
    AgentCapabilityCatalog,
    AgentTurnRequest,
    AgentTurnResult,
    ProposalDecisionRequest,
    ProposalLifecycle,
    ScreenshotAnalysisContract,
    ScreenshotAnalysisRequest,
    StructuredActionProposal,
    VoiceInputRequest,
    VoiceIoContract,
    VoiceOutputRequest,
)
from app.interactive_agent.conversation import ModelConversationalResponder
from app.interactive_agent.document_suggestion import DocumentSuggestion
from app.interactive_agent.proposals import find_proposal
from app.interactive_agent.service import InteractiveAgentService
from app.interactive_agent.turn_contracts import TURN_CONFLICT_RESPONSES
from app.schemas.trading_profile import TradingProfile
from app.security.guest import GUEST_SEARCH_RATE_LIMIT, GUEST_UPLOAD_RATE_LIMIT, GuestUploadGuard
from app.security.rate_limit import tenant_rate_limit_dependency
from app.security.rbac import TraderDep
from app.services.agent_paper_execution import AgentPaperExecutionService
from app.services.turn_policy import TURN_DEPENDENCIES

router = APIRouter(prefix="/agent", tags=["agent"])
# Multipart uploads are byte- and time-bounded before Starlette spools them.
attachments_router = APIRouter(prefix="/agent", tags=["agent"], route_class=KnowledgeFileRoute)
_attachment_upload_rate_limit = Depends(
    tenant_rate_limit_dependency(
        "agent:attachment-upload", limit=60, window_seconds=3600, ip_limit=120, user_limit=60
    )
)
_document_suggestion_rate_limit = Depends(
    tenant_rate_limit_dependency(
        "agent:document-suggestion", limit=60, window_seconds=3600, ip_limit=120, user_limit=60
    )
)
_knowledge_application_rate_limit = tenant_rate_limit_dependency(
    "knowledge:ingest", limit=20, window_seconds=3600, ip_limit=40, user_limit=20
)


def _service(
    session: SessionDep,
    settings: SettingsDep,
    organization_id: uuid.UUID,
    paper_execution: AgentPaperExecutionService | None = None,
) -> InteractiveAgentService:
    """Wire canonical evidence and the existing model. Neither path confirms."""
    return InteractiveAgentService(
        session,
        settings=settings,
        market_reader=CanonicalPerpetualQuoteReader(
            CanonicalEvidenceService(settings, session=session),
            organization_id,
        ),
        responder=ModelConversationalResponder(session, settings),
        paper_execution=paper_execution,
    )


def _paper_authority(
    request: Request, session: SessionDep, settings: SettingsDep
) -> AgentPaperExecutionService:
    from app.db.session import get_session_factory
    from app.runtime.canonical import ProductionCanonicalRuntime, build_production_canonical_runtime

    runtime = getattr(request.app.state, "canonical_runtime", None)
    if not isinstance(runtime, ProductionCanonicalRuntime):
        runtime = build_production_canonical_runtime(get_session_factory(), settings=settings)
    return AgentPaperExecutionService(
        session, settings, runtime, CanonicalEvidenceService(settings, session=session)
    )


@router.get("/capabilities", response_model=AgentCapabilityCatalog, summary="Agent capabilities")
async def agent_capabilities(
    tenant: TraderDep,
    session: SessionDep,
    settings: SettingsDep,
) -> AgentCapabilityCatalog:
    del tenant
    return InteractiveAgentService(session, settings=settings).catalog()


@router.get(
    "/trading-profile",
    response_model=TradingProfile,
    summary="Trading profile: how the owner trades and decides (read-only)",
)
def agent_trading_profile(tenant: TraderDep, session: SessionDep) -> TradingProfile:
    """SFP Take/Skip calls, hand trades, bot trade reviews and accepted lessons.

    Computed in code on every read from recorded data; each figure carries its
    sample size. Reads only; no model call, order, strategy or setting change.
    """
    from datetime import UTC, datetime

    from app.services.trading_profile import load_profile

    return load_profile(
        session,
        organization_id=tenant.organization_id,
        user_id=tenant.user_id,
        now=datetime.now(UTC),
    )


@router.post(
    "/turns",
    response_model=AgentTurnResult,
    summary="Run one agent turn",
    dependencies=TURN_DEPENDENCIES,
    responses=TURN_CONFLICT_RESPONSES,
)
async def agent_turn(
    body: AgentTurnRequest,
    tenant: TraderDep,
    session: SessionDep,
    settings: SettingsDep,
    request: Request,
    idempotency_key: str | None = Header(
        default=None, description="Stable UUID for turn recovery."
    ),
) -> AgentTurnResult:
    from functools import partial

    from starlette.concurrency import run_in_threadpool

    from app.interactive_agent.turn_runtime import run_interactive
    from app.services.turn_coordinator import TurnCoordinator, request_key

    key = request_key(idempotency_key)
    coordinator = TurnCoordinator.from_request_session(session)
    result = await run_in_threadpool(
        partial(
            coordinator.run,
            channel="interactive",
            key=key,
            body=body.model_dump(mode="json"),
            organization_id=tenant.organization_id,
            user_id=tenant.user_id,
            conversation_id=body.conversation_id,
            strategy_id=body.strategy_id,
            work=lambda reservation: run_interactive(
                coordinator,
                settings,
                reservation,
                body,
                paper_factory=lambda phase_session: _paper_authority(
                    request, phase_session, settings
                ),
            ),
        )
    )
    return AgentTurnResult.model_validate(result)


@router.post(
    "/proposals/{proposal_id}/confirm",
    response_model=StructuredActionProposal,
    summary="Confirm one structured agent proposal",
)
async def confirm_agent_proposal(
    proposal_id: uuid.UUID,
    body: ProposalDecisionRequest,
    tenant: TraderDep,
    session: SessionDep,
    settings: SettingsDep,
    background_tasks: BackgroundTasks,
    request: Request,
    audit_service: AuditServiceDep,
) -> StructuredActionProposal:
    _, pending = find_proposal(
        session,
        conversation_id=body.conversation_id,
        organization_id=tenant.organization_id,
        user_id=tenant.user_id,
        proposal_id=proposal_id,
        lock=True,
    )
    if pending.status is ProposalLifecycle.PROPOSED and pending.payload.get("ingest_request"):
        _knowledge_application_rate_limit(
            request=request, tenant=tenant, session=session, audit_service=audit_service
        )
    service = (
        _service(
            session,
            settings,
            tenant.organization_id,
            paper_execution=_paper_authority(request, session, settings),
        )
        if (pending.payload.get("action") or {}).get("name") == "paper_trade.prepare_execution"
        else _service(session, settings, tenant.organization_id)
    )
    result = service.confirm(
        proposal_id,
        body,
        organization_id=tenant.organization_id,
        user_id=tenant.user_id,
    )
    session.commit()
    if (
        service.confirmation_changed
        and result.application_result.get("record_type") == "backtest_runs"
    ):
        from app.api.routes.backtests import enqueue_backtest_if_needed
        from app.schemas.backtest import BacktestRun

        enqueue_backtest_if_needed(
            result=BacktestRun.model_validate(result.application_result["backtest"]),
            session=session,
            settings=settings,
            background_tasks=background_tasks,
        )
    return result


@router.post(
    "/proposals/{proposal_id}/reject",
    response_model=StructuredActionProposal,
    summary="Reject one structured agent proposal",
)
async def reject_agent_proposal(
    proposal_id: uuid.UUID,
    body: ProposalDecisionRequest,
    tenant: TraderDep,
    session: SessionDep,
    settings: SettingsDep,
) -> StructuredActionProposal:
    result = _service(session, settings, tenant.organization_id).reject(
        proposal_id,
        body,
        organization_id=tenant.organization_id,
        user_id=tenant.user_id,
    )
    session.commit()
    return result


@router.post(
    "/screenshots/analyze",
    response_model=ScreenshotAnalysisContract,
    summary="Screenshot analysis contract",
)
async def analyze_screenshot(
    body: ScreenshotAnalysisRequest,
    tenant: TraderDep,
    session: SessionDep,
    settings: SettingsDep,
) -> ScreenshotAnalysisContract:
    result = _service(session, settings, tenant.organization_id).screenshot_contract(
        body,
        organization_id=tenant.organization_id,
        user_id=tenant.user_id,
    )
    session.commit()
    return result


@router.post(
    "/voice/transcribe",
    response_model=VoiceIoContract,
    summary="Voice input contract",
)
async def transcribe_voice(
    body: VoiceInputRequest,
    tenant: TraderDep,
    session: SessionDep,
    settings: SettingsDep,
) -> VoiceIoContract:
    result = _service(session, settings, tenant.organization_id).voice_input_contract(
        body,
        organization_id=tenant.organization_id,
        user_id=tenant.user_id,
    )
    session.commit()
    return result


@router.post("/voice/speak", response_model=VoiceIoContract, summary="Voice output contract")
async def speak_voice(
    body: VoiceOutputRequest,
    tenant: TraderDep,
    session: SessionDep,
    settings: SettingsDep,
) -> VoiceIoContract:
    result = _service(session, settings, tenant.organization_id).voice_output_contract(
        body,
        organization_id=tenant.organization_id,
        user_id=tenant.user_id,
    )
    session.commit()
    return result


@attachments_router.post(
    "/attachments",
    response_model=AgentAttachment,
    dependencies=[_attachment_upload_rate_limit, GuestUploadGuard, GUEST_UPLOAD_RATE_LIMIT],
    summary="Attach an image or document to an agent chat message",
)
async def upload_agent_attachment(
    file: UploadFile,
    tenant: TraderDep,
    session: SessionDep,
    settings: SettingsDep,
) -> AgentAttachment:
    """Store one PNG/JPEG/WebP image or PDF/DOCX/MD/TXT document for the next message.

    Documents are read with the Knowledge extractor but are not saved to Knowledge.
    """
    from app.interactive_agent.attachments import create_attachment
    from app.rag.file_import_worker import MAX_FILE_BYTES

    try:
        content = await file.read(MAX_FILE_BYTES + 1)
    finally:
        await file.close()
    if not content or len(content) > MAX_FILE_BYTES:
        from app.core.errors import ValidationAppError

        raise ValidationAppError("Choose a nonempty file no larger than 5 MiB.")

    def store() -> tuple[Any, list[str]]:
        stored, notes = create_attachment(
            session,
            settings,
            content=content,
            filename=file.filename or "",
            media_type=file.content_type,
            organization_id=tenant.organization_id,
            user_id=tenant.user_id,
        )
        session.commit()
        return stored, notes

    # Parsing, the multi-MiB insert and its commit all stay off the event loop.
    row, warnings = await run_in_threadpool(store)
    return AgentAttachment(
        attachment_id=row.id,
        kind="image" if row.kind == "image" else "document",
        filename=row.filename,
        content_type=row.content_type,
        size_bytes=row.size_bytes,
        extracted_characters=len(row.extracted_text) if row.extracted_text else None,
        text_preview=row.extracted_text[:4000] if row.extracted_text else None,
        warnings=warnings,
    )


@router.delete(
    "/attachments/{attachment_id}",
    status_code=204,
    response_class=Response,
    summary="Remove an attachment that was not sent",
)
def delete_agent_attachment(
    attachment_id: uuid.UUID,
    tenant: TraderDep,
    session: SessionDep,
) -> Response:
    from app.interactive_agent.attachments import delete_unsent_attachment

    delete_unsent_attachment(
        session, attachment_id, organization_id=tenant.organization_id, user_id=tenant.user_id
    )
    session.commit()
    return Response(status_code=204)


@router.post(
    "/attachments/{attachment_id}/knowledge-suggestion",
    response_model=DocumentSuggestion,
    dependencies=[_document_suggestion_rate_limit, GUEST_SEARCH_RATE_LIMIT],
    summary="Suggest a Knowledge title, category and summary for an attached document",
)
def suggest_agent_attachment_knowledge(
    attachment_id: uuid.UUID,
    tenant: TraderDep,
    session: SessionDep,
    settings: SettingsDep,
) -> DocumentSuggestion:
    """A suggestion only: nothing is saved to Knowledge here, and images get none."""
    from app.core.errors import ValidationAppError
    from app.interactive_agent.attachments import owned_attachment
    from app.interactive_agent.document_suggestion import suggest_for_document

    row = owned_attachment(
        session, attachment_id, organization_id=tenant.organization_id, user_id=tenant.user_id
    )
    if row.kind != "document":
        raise ValidationAppError("Only documents can be saved to Knowledge.")
    filename, text = row.filename, row.extracted_text or ""
    # Sync handler (threadpool): no transaction stays open while the model runs.
    session.commit()
    return suggest_for_document(
        filename=filename,
        text=text,
        settings=settings,
        organization_id=tenant.organization_id,
        user_id=tenant.user_id,
        resource_id=attachment_id,
        session=session,
    )


@router.get(
    "/attachments/{attachment_id}/content",
    response_class=Response,
    summary="Download one of your agent chat attachments",
)
def download_agent_attachment(
    attachment_id: uuid.UUID,
    tenant: TraderDep,
    session: SessionDep,
) -> Response:
    from app.interactive_agent.attachments import attachment_content, owned_attachment

    row = owned_attachment(
        session, attachment_id, organization_id=tenant.organization_id, user_id=tenant.user_id
    )
    safe_name = (
        "".join(char for char in row.filename if 32 <= ord(char) < 127 and char not in '"\\')
        or "attachment"
    )
    disposition = "inline" if row.kind == "image" else "attachment"
    return Response(
        content=attachment_content(row),
        media_type=row.content_type,
        headers={
            "Content-Disposition": f'{disposition}; filename="{safe_name}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=3600",
        },
    )

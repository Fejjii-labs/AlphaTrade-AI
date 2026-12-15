"""FastAPI side of the guest demo sandbox guard (docs/guest_demo.md)."""

from __future__ import annotations

import json
import uuid
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.requests import HTTPConnection
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from app.core.auth import TenantDep
from app.core.config import Settings, get_settings
from app.core.dependencies import SessionDep
from app.core.errors import AuthError
from app.core.guest_sandbox import (
    GUEST_SEED_SOURCE,
    GuestDemoAgentDisabledError,
    GuestDemoLimitError,
    GuestSandboxBlockedError,
    ensure_not_guest,
    guest_agent_path_blocked,
    guest_path_blocked,
)
from app.security.tenant import TenantContext
from app.security.tokens import GUEST_CLAIM, decode_access_token


class _ConnectionBearer(HTTPBearer):
    """``HTTPBearer`` that also resolves on a WebSocket.

    The gate is an app-wide dependency, so FastAPI runs it for WebSocket routes too. The stock
    ``HTTPBearer.__call__`` takes a ``Request``, which FastAPI cannot supply in a WebSocket
    scope, so every WebSocket route failed with a ``TypeError``. ``HTTPConnection`` covers both;
    the parent only reads the ``Authorization`` header. The scheme name stays ``HTTPBearer``.
    """

    async def __call__(self, request: HTTPConnection) -> HTTPAuthorizationCredentials | None:
        return await super().__call__(request)  # type: ignore[arg-type]


_bearer = _ConnectionBearer(auto_error=False, scheme_name="HTTPBearer")


def guest_sandbox_gate(
    request: HTTPConnection,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    settings: Settings = Depends(get_settings),
) -> None:
    """Global dependency: a guest token may only reach reviewed, in-sandbox routes.

    Reads the guest marker from the verified JWT (no DB hit for ordinary users).
    ``AuthService.resolve_tenant`` re-checks the marker against the organization row, so a
    guest token without the marker, or a marker on a non-guest org, is refused there. While
    ``guest_demo_agent_enabled`` is off, guest requests that would call a model are refused too.
    Runs for HTTP and WebSocket routes; a guest token on any WebSocket is refused (fail closed:
    the only WebSocket routes are paid voice sessions, which a guest may never open).
    """
    if credentials is None or credentials.scheme.lower() != "bearer":
        return
    try:
        payload = decode_access_token(credentials.credentials, settings)
    except AuthError:
        return  # The route's own tenant dependency answers an invalid token.
    if not payload.get(GUEST_CLAIM):
        return
    if not isinstance(request, Request):  # a WebSocket
        raise GuestSandboxBlockedError("route_not_available_in_demo")
    if guest_path_blocked(request.method, request.url.path):
        raise GuestSandboxBlockedError("route_not_available_in_demo")
    # Agent off: refused here, before any route dependency, quota check or model call.
    if not settings.guest_demo_agent_enabled and guest_agent_path_blocked(
        request.method, request.url.path
    ):
        raise GuestDemoAgentDisabledError()


def forbid_guest_sandbox(tenant: TenantDep) -> TenantContext:
    """Second layer for routes that reach outside the sandbox: refuse by the DB-backed flag."""
    ensure_not_guest(tenant)
    return tenant


NotGuestDep = Annotated[TenantContext, Depends(forbid_guest_sandbox)]


def guest_rate_limit(scope: str, *, limit_attr: str, window_seconds: int) -> object:
    """Per-sandbox rate limit that applies to guest tenants only (ordinary users pass).

    The limit is read from ``Settings.<limit_attr>`` per request and keyed by organization, so
    one guest cannot spend another's budget and a sandbox cannot dodge it by changing IP.
    """

    def _dependency(
        tenant: TenantDep,
        settings: Settings = Depends(get_settings),
    ) -> None:
        if not tenant.is_guest_sandbox:
            return
        from app.security.rate_limit import RateLimitExceededError, get_rate_limiter

        try:
            get_rate_limiter().check(
                f"guest:{scope}:org:{tenant.organization_id}",
                limit=int(getattr(settings, limit_attr)),
                window_seconds=window_seconds,
            )
        except RateLimitExceededError as exc:
            raise GuestDemoLimitError(scope=scope) from exc

    return Depends(_dependency)


async def guest_upload_guard(
    request: Request,
    tenant: TenantDep,
    session: SessionDep,
    settings: Settings = Depends(get_settings),
) -> None:
    """Small size and count caps on guest uploads (journal, agent chat and Knowledge files).

    A guest request must declare ``Content-Length`` (chunked bodies are refused), so the cap
    holds before any multipart parsing. The cap is on the whole request body, which is at least
    the file size.
    """
    if not tenant.is_guest_sandbox:
        return
    raw = request.headers.get("content-length")
    if raw is None or not raw.isdigit():
        raise GuestDemoLimitError(reason="content_length_required")
    if int(raw) > settings.guest_demo_upload_max_bytes:
        raise GuestDemoLimitError(
            f"Demo uploads are limited to {settings.guest_demo_upload_max_bytes // 1024} KB.",
            reason="upload_too_large",
        )
    if request.headers.get("content-type", "").startswith("application/json"):
        # The seeded-document marker is server-owned: a guest cannot claim it to dodge the count.
        try:
            body = json.loads(await request.body())
        except ValueError:
            body = None
        uri = body.get("source_uri") if isinstance(body, dict) else None
        if isinstance(uri, str) and uri.lower().startswith(GUEST_SEED_SOURCE):
            raise GuestDemoLimitError("That source is reserved.", reason="reserved_source")
    if guest_upload_count(session, tenant.organization_id) >= settings.guest_demo_upload_max_count:
        raise GuestDemoLimitError(
            f"Demo sandboxes allow {settings.guest_demo_upload_max_count} uploads.",
            reason="upload_count",
        )


def guest_upload_count(session: Session, organization_id: uuid.UUID) -> int:
    """Uploads a guest made: journal attachments, agent attachments and non-seeded documents."""
    from app.db.models import AgentChatAttachment, Document, JournalTradeAttachment

    def _count(model: Any, *extra: ColumnElement[bool]) -> int:
        stmt = (
            select(func.count())
            .select_from(model)
            .where(model.organization_id == organization_id, *extra)
        )
        return int(session.scalar(stmt) or 0)

    seeded = func.coalesce(Document.uri, "").like(f"{GUEST_SEED_SOURCE}:%")
    documents = _count(Document, ~seeded)
    return _count(JournalTradeAttachment) + _count(AgentChatAttachment) + documents


GUEST_CHAT_RATE_LIMIT = guest_rate_limit(
    "chat", limit_attr="guest_demo_chat_per_minute", window_seconds=60
)
GUEST_SEARCH_RATE_LIMIT = guest_rate_limit(
    "knowledge-search", limit_attr="guest_demo_search_per_minute", window_seconds=60
)
GUEST_UPLOAD_RATE_LIMIT = guest_rate_limit(
    "upload", limit_attr="guest_demo_upload_per_hour", window_seconds=3600
)
GuestUploadGuard = Depends(guest_upload_guard)

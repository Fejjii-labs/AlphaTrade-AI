"""FastAPI side of the guest demo sandbox guard (docs/guest_demo.md)."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.auth import TenantDep
from app.core.config import Settings, get_settings
from app.core.errors import AuthError
from app.core.guest_sandbox import GuestSandboxBlockedError, ensure_not_guest, guest_path_blocked
from app.security.tenant import TenantContext
from app.security.tokens import GUEST_CLAIM, decode_access_token

_bearer = HTTPBearer(auto_error=False)


def guest_sandbox_gate(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    settings: Settings = Depends(get_settings),
) -> None:
    """Global dependency: a guest token may only reach reviewed, in-sandbox routes.

    Reads the guest marker from the verified JWT (no DB hit for ordinary users).
    ``AuthService.resolve_tenant`` re-checks the marker against the organization row, so a
    guest token without the marker, or a marker on a non-guest org, is refused there.
    """
    if credentials is None or credentials.scheme.lower() != "bearer":
        return
    try:
        payload = decode_access_token(credentials.credentials, settings)
    except AuthError:
        return  # The route's own tenant dependency answers an invalid token.
    if payload.get(GUEST_CLAIM) and guest_path_blocked(request.method, request.url.path):
        raise GuestSandboxBlockedError("route_not_available_in_demo")


def forbid_guest_sandbox(tenant: TenantDep) -> TenantContext:
    """Second layer for routes that reach outside the sandbox: refuse by the DB-backed flag."""
    ensure_not_guest(tenant)
    return tenant


NotGuestDep = Annotated[TenantContext, Depends(forbid_guest_sandbox)]

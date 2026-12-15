"""Owner "Close now" for the bot's open BloFin demo ladder trades.

Owner only, never a guest sandbox, and only for the configured governed demo
account. The routes record a durable close request; the worker's ladder step closes
the position with the bot's own reduce-only orders (services/demo_close_requests.py).
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends

from app.core.dependencies import SessionDep, SettingsDep
from app.schemas.demo_close import DemoCloseTrade, DemoCloseTradesView
from app.security.guest import forbid_guest_sandbox
from app.security.rate_limit import tenant_rate_limit_dependency
from app.security.rbac import OwnerDep
from app.services.demo_close_requests import list_demo_close_trades, request_demo_close

router = APIRouter(
    prefix="/autonomous/demo-trades",
    tags=["autonomous-trading"],
    dependencies=[Depends(forbid_guest_sandbox)],  # guest sandboxes never reach this router
)

_READ = Depends(
    tenant_rate_limit_dependency(
        "autonomous:demo-trades:read", limit=240, window_seconds=3600, user_limit=240
    )
)
_WRITE = Depends(
    tenant_rate_limit_dependency(
        "autonomous:demo-trades:close", limit=30, window_seconds=3600, user_limit=30
    )
)


@router.get(
    "",
    response_model=DemoCloseTradesView,
    summary="Open bot demo ladder trades the owner can close now",
    dependencies=[_READ],
)
def list_open_bot_demo_trades(
    tenant: OwnerDep, settings: SettingsDep, session: SessionDep
) -> DemoCloseTradesView:
    return list_demo_close_trades(session, settings, organization_id=tenant.organization_id)


@router.post(
    "/close-all",
    response_model=list[DemoCloseTrade],
    summary="Ask the bot to close every open demo ladder trade now",
    dependencies=[_WRITE],
)
def close_all_bot_demo_trades(
    tenant: OwnerDep, settings: SettingsDep, session: SessionDep
) -> list[DemoCloseTrade]:
    items = request_demo_close(session, settings, tenant)
    session.commit()
    return items


@router.post(
    "/{command_id}/close",
    response_model=DemoCloseTrade,
    summary="Ask the bot to close one open demo ladder trade now",
    dependencies=[_WRITE],
)
def close_bot_demo_trade(
    command_id: UUID, tenant: OwnerDep, settings: SettingsDep, session: SessionDep
) -> DemoCloseTrade:
    items = request_demo_close(session, settings, tenant, command_id=command_id)
    session.commit()
    return items[0]

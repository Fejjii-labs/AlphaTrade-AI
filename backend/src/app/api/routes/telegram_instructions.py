"""Bot page "Telegram instructions" card (read-only).

The owner sees his own Telegram trade instructions; a guest sandbox sees its own
sample instructions, labelled as a simulation. Nothing here changes an instruction.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.core.dependencies import SessionDep, SettingsDep
from app.schemas.telegram_instructions import TelegramInstructionsView
from app.security.rate_limit import tenant_rate_limit_dependency
from app.security.rbac import OwnerDep
from app.telegram_trade_instructions.view import telegram_instructions_view

router = APIRouter(prefix="/autonomous", tags=["autonomous-trading"])

_READ = Depends(
    tenant_rate_limit_dependency(
        "autonomous:telegram-instructions:read", limit=240, window_seconds=3600, user_limit=240
    )
)


@router.get(
    "/telegram-instructions",
    response_model=TelegramInstructionsView,
    summary="Telegram trade instructions (read-only)",
    dependencies=[_READ],
)
def get_telegram_instructions(
    tenant: OwnerDep, session: SessionDep, settings: SettingsDep
) -> TelegramInstructionsView:
    return telegram_instructions_view(session, settings, organization_id=tenant.organization_id)

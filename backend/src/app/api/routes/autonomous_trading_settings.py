"""Autonomous trading settings API (issue #284)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.core.config import Settings, get_settings
from app.core.dependencies import AutonomousTradingSettingsServiceDep, SessionDep
from app.db.models import BotRiskSettings
from app.schemas.autonomous_activity import AutonomousActivityView
from app.schemas.autonomous_settings_bounds import AutonomousSettingsBoundsView
from app.schemas.autonomous_trading_settings import (
    AutonomousTradingSettingsUpdate,
    AutonomousTradingSettingsView,
)
from app.schemas.common import MembershipRole
from app.schemas.trading_limits import TradingLimitsOverview
from app.security.rate_limit import tenant_rate_limit_dependency
from app.security.rbac import OwnerDep, ReaderDep
from app.services.autonomous_activity import AutonomousActivityService
from app.services.autonomous_settings_bounds import autonomous_settings_bounds
from app.services.autonomous_trading_settings_service import AutonomousSettingsValidationError
from app.services.trading_limits_overview import build_trading_limits_overview

router = APIRouter(prefix="/autonomous", tags=["autonomous-trading"])

_READ = Depends(
    tenant_rate_limit_dependency(
        "autonomous:settings:read", limit=120, window_seconds=3600, user_limit=120
    )
)
# Own bucket so polling the activity card never throttles settings reads, and
# the reverse (Griller C2 on #368).
_ACTIVITY_READ = Depends(
    tenant_rate_limit_dependency(
        "autonomous:activity:read", limit=120, window_seconds=3600, user_limit=120
    )
)
# Own bucket so loading the page's bounds never throttles settings reads.
_BOUNDS_READ = Depends(
    tenant_rate_limit_dependency(
        "autonomous:settings:bounds", limit=120, window_seconds=3600, user_limit=120
    )
)
# Own bucket: the dashboard strip polls this on every refresh.
_LIMITS_READ = Depends(
    tenant_rate_limit_dependency(
        "autonomous:limits:read", limit=600, window_seconds=3600, user_limit=600
    )
)
_WRITE = Depends(
    tenant_rate_limit_dependency(
        "autonomous:settings:write", limit=30, window_seconds=3600, user_limit=30
    )
)


@router.get(
    "/settings",
    response_model=AutonomousTradingSettingsView,
    summary="Get autonomous trading settings",
    dependencies=[_READ],
)
def get_autonomous_trading_settings(
    tenant: ReaderDep,
    service: AutonomousTradingSettingsServiceDep,
    session: SessionDep,
    settings: Settings = Depends(get_settings),
) -> AutonomousTradingSettingsView:
    view = service.get(organization_id=tenant.organization_id, user_id=tenant.user_id)
    return _with_demo_risk_leverage(view, session, settings)


def _with_demo_risk_leverage(
    view: AutonomousTradingSettingsView, session: SessionDep, settings: Settings
) -> AutonomousTradingSettingsView:
    if str(view.organization_id) != settings.governed_blofin_demo_organization_id:
        view.risk_model_v2_enabled = False
    if view.risk_model_v2_enabled:
        row = session.get(BotRiskSettings, 1)
        view.demo_risk_v2_leverage = None if row is None else row.leverage
    return view


@router.get(
    "/settings/bounds",
    response_model=AutonomousSettingsBoundsView,
    summary="Ceilings and configured bands the settings page renders (read-only)",
    dependencies=[_BOUNDS_READ],
)
def get_autonomous_settings_bounds(
    tenant: ReaderDep,
    settings: Settings = Depends(get_settings),
) -> AutonomousSettingsBoundsView:
    del tenant
    return autonomous_settings_bounds(settings)


@router.get(
    "/limits",
    response_model=TradingLimitsOverview,
    summary="Limits the demo bot trades under, in percent of live demo equity (read-only)",
    dependencies=[_LIMITS_READ],
)
def get_trading_limits_overview(
    tenant: ReaderDep,
    service: AutonomousTradingSettingsServiceDep,
    session: SessionDep,
    settings: Settings = Depends(get_settings),
) -> TradingLimitsOverview:
    worker_v2: bool | None = None
    if not tenant.is_guest_sandbox:
        view = service.get(organization_id=tenant.organization_id, user_id=tenant.user_id)
        worker_v2 = view.risk_model_v2_enabled
    # Same check as PUT /risk-policy/demo-bot-settings, so the page offers the
    # risk input only to the one person that route accepts.
    can_edit_risk = (
        not tenant.is_guest_sandbox
        and tenant.membership_role is MembershipRole.OWNER
        and str(tenant.organization_id) == settings.governed_blofin_demo_organization_id
        and str(tenant.user_id) == settings.risk_policy_owner_user_id
    )
    return build_trading_limits_overview(
        session,
        settings,
        organization_id=tenant.organization_id,
        is_guest_sandbox=tenant.is_guest_sandbox,
        worker_v2_enabled=worker_v2,
        can_edit_risk=can_edit_risk,
    )


@router.get(
    "/activity",
    response_model=AutonomousActivityView,
    summary="What the autonomous paper bot did today",
    dependencies=[_ACTIVITY_READ],
)
def get_autonomous_activity(
    tenant: ReaderDep,
    session: SessionDep,
) -> AutonomousActivityView:
    return AutonomousActivityService(session).view(
        organization_id=tenant.organization_id, user_id=tenant.user_id
    )


@router.patch(
    "/settings",
    response_model=AutonomousTradingSettingsView,
    summary="Update autonomous trading settings",
    dependencies=[_WRITE],
)
def update_autonomous_trading_settings(
    payload: AutonomousTradingSettingsUpdate,
    tenant: OwnerDep,
    service: AutonomousTradingSettingsServiceDep,
    session: SessionDep,
    settings: Settings = Depends(get_settings),
) -> AutonomousTradingSettingsView:
    try:
        result = service.update(
            payload,
            organization_id=tenant.organization_id,
            user_id=tenant.user_id,
        )
        result = _with_demo_risk_leverage(result, session, settings)
        session.commit()
        return result
    except AutonomousSettingsValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.code) from exc

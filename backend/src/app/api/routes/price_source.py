"""Bot page "Price source" status (read-only).

The owner sees which venue the bot reads prices from (Binance, or the Bybit
backup), since when and why, and the last few switches, from the rows the paper
worker publishes. A stale or missing report reads "unknown". Market data is shared
by the platform's bot, so it is the same for every owner; a guest sandbox sees a
sample, labelled as a simulation. Nothing here switches a source or calls a venue.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.core.dependencies import SessionDep, SettingsDep
from app.schemas.price_source import PriceSourceView
from app.security.rate_limit import tenant_rate_limit_dependency
from app.security.rbac import OwnerDep
from app.services.price_source_status import price_source_view

router = APIRouter(prefix="/autonomous", tags=["autonomous-trading"])

_READ = Depends(
    tenant_rate_limit_dependency(
        "autonomous:price-source:read", limit=240, window_seconds=3600, user_limit=240
    )
)


@router.get(
    "/price-source",
    response_model=PriceSourceView,
    summary="Which price source the bot reads (read-only)",
    dependencies=[_READ],
)
def get_price_source(
    tenant: OwnerDep, session: SessionDep, settings: SettingsDep
) -> PriceSourceView:
    return price_source_view(session, settings, organization_id=tenant.organization_id)

"""Open positions shown on the dashboard, under the P&L calendar."""

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import Field

from app.schemas.common import StrictModel

PriceSource = Literal["market_feed", "blofin_demo_mark", "sample"]


class OpenPositionPrice(StrictModel):
    """Current price with where it came from and whether it is fresh enough to use."""

    value: Decimal | None = None
    source: PriceSource | None = None
    as_of: datetime | None = None
    stale: bool = Field(
        default=True, description="True: no fresh price, so no price-based figure is given."
    )


class OpenPositionTarget(StrictModel):
    label: str = Field(description="'TP1', 'TP2', ... or 'Runner'.")
    price: Decimal | None = Field(default=None, description="None for a trailing runner.")
    size_percent: Decimal | None = Field(default=None, description="Share of the opening size.")
    status: Literal["open", "partial", "filled"] = "open"
    pnl_if_hit: Decimal | None = Field(
        default=None, description="$ for the part still open, if this target fills. Before fees."
    )
    realized_pnl: Decimal | None = Field(
        default=None, description="$ already taken at this target. Before fees."
    )


class OpenPosition(StrictModel):
    trade_id: UUID = Field(description="Journal trade; used for the row key and Journal link.")
    symbol: str
    direction: Literal["long", "short"]
    strategy: str = Field(description="'Nested', 'D-line', 'SFP', ... or 'Manual'.")
    kind: Literal["bot", "manual"]
    opened_at: datetime | None = None
    entry_price: Decimal
    quantity: Decimal | None = Field(default=None, description="Coins still open.")
    price: OpenPositionPrice
    unrealized_pnl: Decimal | None = Field(default=None, description="$ on what is still open.")
    unrealized_pnl_percent: Decimal | None = Field(
        default=None, description="Price move from entry in the trade's favour, in percent."
    )
    unrealized_r: Decimal | None = Field(
        default=None, description="Unrealized $ divided by the $ risked at entry (first stop)."
    )
    realized_pnl: Decimal | None = Field(default=None, description="$ from partial exits so far.")
    stop_price: Decimal | None = Field(default=None, description="Current stop, after any move.")
    stop_moved: bool = False
    stop_distance_percent: Decimal | None = None
    risk_from_here: Decimal | None = Field(
        default=None, description="$ lost from the current price if the stop is hit."
    )
    targets: list[OpenPositionTarget] = Field(default_factory=list)
    can_close: bool = Field(
        default=False, description="True when the Bot page offers 'Close now' for this trade."
    )


class DashboardOpenPositions(StrictModel):
    sample: bool = Field(
        default=False, description="True in a guest demo: sample positions, sample prices."
    )
    generated_at: datetime
    items: list[OpenPosition] = Field(default_factory=list)

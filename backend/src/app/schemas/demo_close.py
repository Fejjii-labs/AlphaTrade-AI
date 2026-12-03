"""Owner "Close now" for the bot's open BloFin demo ladder trades."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

DemoCloseStatus = Literal["none", "requested", "sent", "refused"]


class DemoCloseTrade(BaseModel):
    """One open bot demo ladder trade and the state of the owner's close request."""

    model_config = ConfigDict(extra="forbid")

    command_id: UUID
    journal_trade_id: UUID
    symbol: str
    direction: str
    entry_price: Decimal | None = None
    entry_time: datetime | None = None
    close_status: DemoCloseStatus = Field(
        description=(
            "none: no request; requested: waiting for the next bot cycle; sent: the bot's "
            "own closing order is on BloFin; refused: the bot could not close it (see reason)."
        )
    )
    close_reason: str | None = Field(
        default=None, description="Why a request was refused, e.g. 'unexplained_order'."
    )


class DemoCloseTradesView(BaseModel):
    """Open bot demo ladder trades the owner can close now."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(
        description="False when demo partial exits are off: the bot cannot close a trade."
    )
    items: list[DemoCloseTrade] = Field(default_factory=list)

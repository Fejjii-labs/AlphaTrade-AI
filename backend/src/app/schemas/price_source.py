"""Bot page "Price source" status (read-only). Owner: the worker's report; guest: a sample."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# Which venue the bot reads prices from. ``mixed``: some coins on the backup.
# ``paused``: Binance blocked the server and no backup is configured.
PriceSourceState = Literal["binance", "bybit", "mixed", "paused"]
PriceSourceReason = Literal["banned", "rate_limited", "unreachable", "recovered", "restart"]


class PriceSourceSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    at: datetime
    from_source: PriceSourceState
    to_source: PriceSourceState
    reason: PriceSourceReason | None = None
    coins: list[str] = Field(
        default_factory=list,
        description="Coins that moved when only some did (to 'mixed'); empty means all coins.",
    )


class PriceSourceView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: PriceSourceState | Literal["unknown"] = Field(
        description="'unknown' when the worker has not reported recently: never a guess."
    )
    since: datetime | None = None
    reason: PriceSourceReason | None = Field(
        default=None, description="Why the bot is on the backup (or paused); null on Binance."
    )
    backup_coins: list[str] = Field(
        default_factory=list, description="Coins read from Bybit while the state is 'mixed'."
    )
    checked_at: datetime | None = Field(
        default=None, description="The worker's last report, also when it is too old to trust."
    )
    simulation: bool = Field(default=False, description="Guest demo: sample data, not real.")
    switches: list[PriceSourceSwitch] = Field(
        default_factory=list, description="The last few switches, newest first."
    )

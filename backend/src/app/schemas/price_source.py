"""Bot page "Price source" status (read-only). Owner: the worker's report; guest: a sample."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# Which venue the bot reads prices from. ``mixed``: some coins on the backup.
# ``switching``: Binance refuses reads and no coin has moved to the backup yet.
# ``paused``: Binance refuses reads and no backup is configured.
PriceSourceState = Literal["binance", "bybit", "mixed", "paused", "switching"]
PriceSourceReason = Literal[
    "banned", "rate_limited", "on_hold", "unreachable", "recovered", "restart"
]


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
    coin_count: int = Field(
        default=0, description="How many coins moved; 'coins' may list fewer when there are many."
    )


class PriceSourceView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: PriceSourceState | Literal["unknown"] = Field(
        description="'unknown' when the worker has not reported recently: never a guess."
    )
    since: datetime | None = None
    reason: PriceSourceReason | None = Field(
        default=None, description="Why the bot is not on Binance alone; null on Binance."
    )
    backup_coins: list[str] = Field(
        default_factory=list, description="Coins read from Bybit while the state is 'mixed'."
    )
    backup_coin_count: int = Field(
        default=0, description="How many coins are on Bybit; 'backup_coins' may list fewer."
    )
    others_paused: bool = Field(
        default=False,
        description="'mixed' only: Binance refuses reads, so the other coins are paused.",
    )
    checked_at: datetime | None = Field(
        default=None, description="The worker's last report, also when it is too old to trust."
    )
    simulation: bool = Field(default=False, description="Guest demo: sample data, not real.")
    switches: list[PriceSourceSwitch] = Field(
        default_factory=list, description="The last few switches, newest first."
    )

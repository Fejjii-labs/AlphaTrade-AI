"""Bot page "Telegram instructions" card (read-only). Owner: the real table; guest: samples."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

InstructionCardState = Literal[
    "watching",
    "triggered",
    "entered",
    "skipped",
    "refused",
    "expired",
    "cancelled",
    "closed",
    "failed",
]


class TelegramInstructionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    message: str = Field(description="The owner's Telegram message, as typed.")
    coin: str
    side: Literal["long", "short"]
    entry: str = Field(description="'now', 'rises to 3180' or 'falls to 3100'.")
    stop: str
    targets: list[str]
    conditions: list[str] = Field(description="Plain words, e.g. 'volume slows'.")
    state: InstructionCardState
    reason: str | None = Field(default=None, description="Why it was skipped or refused.")
    received_at: datetime
    expires_at: datetime | None = None
    latency_ms: int | None = Field(
        default=None, description="Message received to order acknowledged, when entered."
    )
    route: Literal["venue", "bot"] | None = Field(
        default=None,
        description="Levels only: 'venue' rests on BloFin as a trigger order; 'bot' is "
        "watched by the bot's price feed.",
    )


class TelegramAlertItem(BaseModel):
    """A Telegram market alert (notify only, never trades)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    message: str = Field(description="The owner's Telegram message, as typed.")
    coin: str
    watch: str = Field(description="What is watched, e.g. 'SOL rises to $145'.")
    repeat: bool = Field(description="Every time (with a cooldown) rather than once.")
    state: Literal["watching", "sent", "expired", "cancelled", "failed"]
    sent: int = Field(default=0, description="Telegram messages sent for this alert.")
    last_sent_at: datetime | None = None
    last_message: str | None = Field(default=None, description="The last alert sent.")
    received_at: datetime
    expires_at: datetime | None = None


class TelegramExchangeLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    speaker: Literal["owner", "bot"]
    text: str
    button: str | None = None


class TelegramInstructionsView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(description="TELEGRAM_TRADE_INSTRUCTIONS_ENABLED on this deployment.")
    simulation: bool = Field(description="True in a guest sandbox: sample data, not real trades.")
    items: list[TelegramInstructionItem]
    example: list[TelegramExchangeLine] = Field(
        default_factory=list, description="Guest sandbox only: a sample Telegram exchange."
    )
    alerts_enabled: bool = Field(
        default=False, description="TELEGRAM_MARKET_ALERTS_ENABLED on this deployment."
    )
    alerts: list[TelegramAlertItem] = Field(
        default_factory=list, description="Market alerts (notify only, never trade)."
    )

"""Research -> Ideas: the owner's rule-change ideas, their precise rule and their queue.

Stored statuses are ``draft``, ``confirmed`` and ``withdrawn``. Tested results (passed or failed
dev / holdout, could not be expressed) come from the lab export in the repo and are derived by
the page, not stored here.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import TimestampModel

IdeaFamily = Literal["nested", "dline", "sfp", "all"]
SetupFamily = Literal["nested", "dline", "sfp"]
IdeaTimeframe = Literal["15m", "30m", "1h", "4h"]
IdeaStatus = Literal["draft", "confirmed", "withdrawn"]
LabFit = Literal["expressible", "needs_extension"]
RuleSource = Literal["model", "owner"]
DraftError = Literal["unavailable", "daily_limit", "interrupted", "discarded"]

SYMBOL_PATTERN = r"^[A-Z0-9]{2,30}$"
MAX_COINS = 10
MAX_EXAMPLES = 5


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class IdeaExample(_Input):
    """A Day review setup the owner points to as an example of the idea."""

    day: date
    setup_key: str = Field(pattern=r"^[0-9a-f]{32}$")
    symbol: str = Field(pattern=SYMBOL_PATTERN)
    timeframe: str = Field(pattern=r"^[0-9]{1,3}[mhd]$")
    family: SetupFamily
    description: str = Field(min_length=1, max_length=200)


class IdeaRule(_Input):
    """The precise, testable version: one change with fixed numbers."""

    title: str = Field(min_length=3, max_length=80, description="A short name for the idea")
    change: str = Field(
        min_length=10, max_length=600, description="The one change, with fixed numbers"
    )
    applies_to: str = Field(
        min_length=3, max_length=300, description="Which trades the change applies to"
    )
    compared_with: str = Field(
        min_length=3, max_length=300, description="What it is compared against"
    )
    lab_fit: LabFit = Field(
        description="expressible: the lab's candidate fields can express it as written; "
        "needs_extension: the lab needs a small harness extension first"
    )
    lab_note: str = Field(
        min_length=3,
        max_length=400,
        description="How the lab expresses it, or what extension it needs",
    )


class IdeaCreate(_Input):
    text: str = Field(
        min_length=3, max_length=1000, description="What should change, in plain words"
    )
    family: IdeaFamily = "all"
    coins: list[str] = Field(default_factory=list, max_length=MAX_COINS)
    timeframe: IdeaTimeframe | None = None
    examples: list[IdeaExample] = Field(default_factory=list, max_length=MAX_EXAMPLES)

    @field_validator("coins")
    @classmethod
    def _coins(cls, value: list[str]) -> list[str]:
        return _check_coins(value)


class IdeaUpdate(_Input):
    """Edit a draft. Omitted fields stay as they are; ``timeframe: null`` clears it."""

    text: str | None = Field(default=None, min_length=3, max_length=1000)
    family: IdeaFamily | None = None
    coins: list[str] | None = Field(default=None, max_length=MAX_COINS)
    timeframe: IdeaTimeframe | None = None
    examples: list[IdeaExample] | None = Field(default=None, max_length=MAX_EXAMPLES)
    rule: IdeaRule | None = None

    @field_validator("coins")
    @classmethod
    def _coins(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else _check_coins(value)


class IdeaCommentCreate(_Input):
    text: str = Field(min_length=1, max_length=500)


class IdeaComment(TimestampModel):
    text: str
    created_at: datetime


class Idea(TimestampModel):
    id: UUID
    text: str
    family: IdeaFamily
    coins: list[str]
    timeframe: IdeaTimeframe | None
    examples: list[IdeaExample]
    status: IdeaStatus
    rule: IdeaRule | None
    rule_source: RuleSource | None
    needs_writing: bool = Field(description="A draft whose precise rule is not written yet")
    drafting: bool = Field(description="A model draft is being written (refresh to see it)")
    draft_error: DraftError | None = Field(
        description="Why the last model draft did not land: unavailable (the model could not "
        "draft it), daily_limit (the daily cap of drafts was reached), interrupted (it never "
        "finished), discarded (the idea changed while it was being written)"
    )
    draft_prompt_id: str | None
    draft_prompt_version: int | None
    draft_model: str | None
    drafted_at: datetime | None
    created_at: datetime
    updated_at: datetime
    confirmed_at: datetime | None
    confirmed_sha256: str | None
    withdrawn_at: datetime | None
    comments: list[IdeaComment]


class IdeasResponse(BaseModel):
    sample: bool = Field(description="True for a guest demo sandbox: made-up sample ideas")
    nightly_limit: int = Field(description="At most this many confirmed ideas are tested a night")
    watchlist: list[str]
    ideas: list[Idea]


def _check_coins(coins: list[str]) -> list[str]:
    for coin in coins:
        if not re.fullmatch(SYMBOL_PATTERN, coin):
            raise ValueError("coins must be symbols such as BTCUSDT")
    if len(set(coins)) != len(coins):
        raise ValueError("coins must not repeat")
    return coins

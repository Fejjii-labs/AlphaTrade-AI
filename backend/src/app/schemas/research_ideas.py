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

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.common import TimestampModel

IdeaFamily = Literal["nested", "dline", "sfp", "all"]
SetupFamily = Literal["nested", "dline", "sfp"]
IdeaTimeframe = Literal["15m", "30m", "1h", "4h"]
IdeaStatus = Literal["draft", "confirmed", "withdrawn"]
LabFit = Literal["expressible", "needs_extension"]
RuleSource = Literal["model", "owner"]
DraftError = Literal["unavailable", "daily_limit", "interrupted", "discarded"]
ApplyStatus = Literal["open", "done", "declined"]
PassedStatus = Literal["passed_dev", "passed_holdout"]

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


class IdeaConfirm(_Input):
    """The revision the owner saw. Confirm is refused (409) if the idea changed since then."""

    revision: int = Field(ge=1)


class ApplyResult(_Input):
    """The lab result an apply request is based on (a passing row of ``research-lab.json``).

    The API cannot read the lab export, so the page sends it; the apply-request export checks
    it against the export when given one (``result_check``).
    """

    run_key: str = Field(pattern=r"^[0-9]{1,6}:[A-Za-z0-9_.-]{1,80}:(dev|holdout)$")
    status: PassedStatus
    timestamp: str = Field(max_length=40)
    fingerprint: str = Field(default="", max_length=40)
    diff: float
    ci_low: float
    ci_high: float
    losers_fixed: int = Field(ge=0)
    winners_broken: int = Field(ge=0)
    periods_better: int = Field(ge=0)
    periods_total: int = Field(ge=0)

    @model_validator(mode="after")
    def _status_matches_run(self) -> ApplyResult:
        if not self.run_key.endswith(":" + self.status.removeprefix("passed_")):
            raise ValueError("status must match the run's set (dev or holdout)")
        return self


class ApplyRequestCreate(_Input):
    confirmed_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    result: ApplyResult
    note: str | None = Field(default=None, max_length=500)


class ApplyRequestResolve(_Input):
    status: Literal["done", "declined"]


class ApplyRequest(TimestampModel):
    """The owner asked for this passed idea to be prepared as a change to the bot. A record
    only: nothing goes live until the owner confirms the prepared change."""

    id: UUID
    idea_id: UUID
    status: ApplyStatus
    confirmed_sha256: str
    result: ApplyResult
    note: str | None
    created_at: datetime
    resolved_at: datetime | None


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
    revision: int = Field(
        default=1, description="Bumped by every change; confirm must send the one it saw"
    )
    exported_at: datetime | None = Field(
        default=None,
        description="When the nightly export first handed it to the lab; no withdraw after that",
    )
    apply_requests: list[ApplyRequest] = Field(
        default_factory=list, description="Requests to apply it to the bot, newest first"
    )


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

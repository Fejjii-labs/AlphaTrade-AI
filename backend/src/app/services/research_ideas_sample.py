"""Three made-up sample ideas for a guest demo sandbox (view-only, no model call, no real data).

Fixed ids, words and dates, so every guest sees the same thing. None of them matches a row of
the real lab export, so a confirmed sample shows as waiting for a nightly run.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from app.schemas.research_ideas import Idea, IdeaComment, IdeaExample, IdeaRule

SAMPLE_WATCHLIST = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
_NAMESPACE = uuid.UUID("6f1d3c2a-8b4e-4f7a-9c1d-2e3f4a5b6c7d")


def _id(name: str) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, name)


def _at(day: int, hour: int) -> datetime:
    return datetime(2026, 11, day, hour, 0, tzinfo=UTC)


def sample_ideas() -> list[Idea]:
    """A confirmed idea waiting for its run, a draft and a withdrawn idea, newest first."""
    confirmed = Idea(
        id=_id("sample-confirmed"),
        text="Losers on BTC often run +1R first, then come back to the stop. Lock in break-even "
        "once price has gone 1R in my favour.",
        family="nested",
        coins=["BTCUSDT"],
        timeframe="30m",
        examples=[
            IdeaExample(
                day=datetime(2026, 11, 28).date(),
                setup_key="0" * 31 + "a",
                symbol="BTCUSDT",
                timeframe="30m",
                family="nested",
                description="Sample long, turned down by the 4h-trend filter.",
            )
        ],
        status="confirmed",
        rule=IdeaRule(
            title="Break-even at +1R (sample)",
            change="Move the stop to break-even (entry plus the round-trip fee) once price has "
            "reached +1R, before TP1 if needed.",
            applies_to="Nested trades on BTCUSDT, 30m trigger chart, long and short.",
            compared_with="The current live rules on the same trades, on the two-year dev set.",
            lab_fit="expressible",
            lab_note="stop mode be_at_r with x 1.0, skipping every other coin and timeframe.",
        ),
        rule_source="model",
        needs_writing=False,
        drafting=False,
        draft_error=None,
        draft_prompt_id="research_idea_draft",
        draft_prompt_version=1,
        draft_model=None,
        drafted_at=_at(29, 9),
        created_at=_at(29, 9),
        updated_at=_at(29, 10),
        confirmed_at=_at(29, 10),
        confirmed_sha256=None,
        withdrawn_at=None,
        comments=[IdeaComment(text="Sample comment: check ETH next.", created_at=_at(29, 11))],
    )
    draft = Idea(
        id=_id("sample-draft"),
        text="Skip D-line shorts during the Asian session, they chop.",
        family="dline",
        coins=[],
        timeframe=None,
        examples=[],
        status="draft",
        rule=IdeaRule(
            title="No D-line shorts 00-07 UTC (sample)",
            change="Do not take D-line short signals whose signal time is between 00:00 and "
            "07:59 UTC.",
            applies_to="D-line short trades on every coin; longs and Nested are unchanged.",
            compared_with="The current live rules on the same trades, on the two-year dev set.",
            lab_fit="needs_extension",
            lab_note="The hours filter cannot be limited to shorts yet; it needs a direction "
            "scope on filters.hours_utc.",
        ),
        rule_source="model",
        needs_writing=False,
        drafting=False,
        draft_error=None,
        draft_prompt_id="research_idea_draft",
        draft_prompt_version=1,
        draft_model=None,
        drafted_at=_at(30, 14),
        created_at=_at(30, 14),
        updated_at=_at(30, 14),
        confirmed_at=None,
        confirmed_sha256=None,
        withdrawn_at=None,
        comments=[],
    )
    withdrawn = Idea(
        id=_id("sample-withdrawn"),
        text="Take TP1 a bit later.",
        family="all",
        coins=[],
        timeframe=None,
        examples=[],
        status="withdrawn",
        rule=None,
        rule_source=None,
        needs_writing=False,
        drafting=False,
        draft_error=None,
        draft_prompt_id=None,
        draft_prompt_version=None,
        draft_model=None,
        drafted_at=None,
        created_at=_at(27, 8),
        updated_at=_at(27, 9),
        confirmed_at=None,
        confirmed_sha256=None,
        withdrawn_at=_at(27, 9),
        comments=[],
    )
    return [draft, confirmed, withdrawn]

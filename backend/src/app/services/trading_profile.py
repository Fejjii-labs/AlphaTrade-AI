"""Trading profile: how the owner actually trades and decides (Sofien, 28 Nov 2026).

Computed in code from recorded data on every read, so it is current after each new
decision or trade; no model call produces a number. Sources:

- SFP spotter ratings (``sfp_spotter_decisions``): the owner's one-tap "would you
  have taken it?" (Take / Skip). The bot forward-tests every SFP setup on demo, so
  the outcome is the real demo trade's R (closed Journal trade with the same
  ``candidate_id``) when there is one, else the simulated ``result_r``. Skip
  reasons and notes are older optional data, shown only when recorded;
- closed hand Journal trades (manual, BloFin demo manual, manual demo test,
  imported), with the optional ``sfp_details`` when that column exists;
- closed bot demo trades with the automatic review tag ``review:<code>``;
- accepted Lessons.

Every figure carries its sample size; below ``MIN_SAMPLE`` an average or a rate is
left out and the text says "too few to judge". Read-only: nothing here writes a
row, places an order or changes a strategy or setting.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import JournalTrade, LessonCandidate
from app.db.sfp_spotter import SfpSpotterDecisionRow
from app.schemas.common import (
    JournalTradeSource,
    JournalTradeStatus,
    LessonCandidateStatus,
    TradeResult,
)
from app.schemas.trading_profile import (
    Bucket,
    CodeCount,
    HandProfile,
    ReasonOutcome,
    RStat,
    SfpProfile,
    TradingProfile,
)
from app.services.demo_daily_summary import final_r
from app.services.demo_trade_telegram import _coin
from app.services.sfp_spotter import _LEVEL_WORDS, REASONS
from app.services.trade_review import REVIEW_TAG_PREFIX

MIN_SAMPLE = 10
MAX_ROWS = 2000
CONTEXT_CHARS = 2000
_LESSONS_SHOWN = 3
_LESSON_CHARS = 160
_BUCKETS_SHOWN = 4
_FLAT_R = 0.1
HAND_SOURCES = (
    JournalTradeSource.MANUAL,
    JournalTradeSource.BLOFIN_DEMO_MANUAL,
    JournalTradeSource.MANUAL_DEMO_TEST,
    JournalTradeSource.IMPORTED,
)
_REASON_LABELS = dict(REASONS.values())
_REVIEW_WORDS = {
    "won": "won",
    "won_left_on_table": "won, price ran on",
    "gave_back": "gave back profit",
    "stop_hunted": "stop hunted",
    "level_broke": "level broke",
    "no_follow_through": "no follow-through",
}
_HAND_LEVEL_WORDS = {
    "daily_high": "daily high",
    "daily_low": "daily low",
    "weekly_high": "weekly high",
    "weekly_low": "weekly low",
    "poc": "POC",
    "vah": "VAH",
    "val": "VAL",
    "vwap": "VWAP",
}
_SFP_LABEL = re.compile(r"\bsfp\b|swing\s+failure", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class SfpCall:
    decision: str  # rating: take, skip or none
    reasons: tuple[str, ...]  # legacy, optional
    has_note: bool
    result_r: Decimal | None
    real: bool  # result_r is a real demo trade result, not the simulation
    coin: str
    direction: str
    level_kind: str


@dataclass(frozen=True, slots=True)
class ClosedTrade:
    hand: bool
    result: str
    r: Decimal | None
    review_codes: tuple[str, ...]
    sfp: bool
    sfp_level: str | None


# --------------------------------------------------------------------- figures


def r_stat(values: Iterable[Decimal | None]) -> RStat:
    measured = [float(v) for v in values if v is not None]
    if len(measured) < MIN_SAMPLE:
        return RStat(count=len(measured), enough=False)
    return RStat(
        count=len(measured),
        enough=True,
        average_r=round(sum(measured) / len(measured), 2),
        win_rate=round(sum(v > 0 for v in measured) / len(measured), 2),
    )


def _buckets(calls: Sequence[SfpCall], key: str, labels: dict[str, str]) -> list[Bucket]:
    taken: Counter[str] = Counter()
    skipped: Counter[str] = Counter()
    for call in calls:
        (taken if call.decision == "take" else skipped)[getattr(call, key)] += 1
    keys = sorted(set(taken) | set(skipped), key=lambda k: (-(taken[k] + skipped[k]), k))
    return [
        Bucket(key=k, label=labels.get(k, k), taken=taken[k], skipped=skipped[k])
        for k in keys[:_BUCKETS_SHOWN]
    ]


def sfp_profile(calls: Sequence[SfpCall]) -> SfpProfile:
    decided = [c for c in calls if c.decision in {"take", "skip"}]
    taken = [c for c in decided if c.decision == "take"]
    skipped = [c for c in decided if c.decision == "skip"]
    reasons = Counter(r for c in skipped for r in dict.fromkeys(c.reasons))
    return SfpProfile(
        alerted=len(calls),
        taken=len(taken),
        skipped=len(skipped),
        unanswered=len(calls) - len(decided),
        real_outcomes=sum(c.real and c.result_r is not None for c in decided),
        notes=sum(c.has_note for c in calls),
        taken_outcome=r_stat(c.result_r for c in taken),
        skipped_outcome=r_stat(c.result_r for c in skipped),
        skip_reasons=[
            ReasonOutcome(
                reason=reason,
                label=_REASON_LABELS.get(reason, reason),
                skipped=count,
                outcome=r_stat(c.result_r for c in skipped if reason in c.reasons),
            )
            for reason, count in sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        coins=_buckets(decided, "coin", {}),
        directions=_buckets(decided, "direction", {}),
        levels=_buckets(decided, "level_kind", {**_LEVEL_WORDS, "": "level not recorded"}),
    )


def _codes(counter: Counter[str], words: dict[str, str]) -> list[CodeCount]:
    return [
        CodeCount(code=code, label=words.get(code, code.replace("_", " ")), count=n)
        for code, n in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))
    ]


def hand_profile(trades: Sequence[ClosedTrade]) -> HandProfile:
    hand = [t for t in trades if t.hand]
    decided = [t for t in hand if t.result in {"win", "loss", "breakeven"}]
    win_rate = (
        round(sum(t.result == "win" for t in decided) / len(decided), 2)
        if len(decided) >= MIN_SAMPLE
        else None
    )
    sfp = [t for t in hand if t.sfp]
    return HandProfile(
        closed=len(hand),
        decided=len(decided),
        win_rate=win_rate,
        outcome=r_stat(t.r for t in hand),
        review_codes=_codes(Counter(c for t in hand for c in t.review_codes), _REVIEW_WORDS),
        sfp_trades=len(sfp),
        sfp_levels=_codes(Counter(t.sfp_level for t in sfp if t.sfp_level), _HAND_LEVEL_WORDS),
    )


# ------------------------------------------------------------------------ words


def _r(value: float) -> str:
    return f"{value:+.2f}R"


def stat_words(stat: RStat) -> str:
    if not stat.enough or stat.average_r is None or stat.win_rate is None:
        return f"{stat.count} with an outcome, too few to judge (need {MIN_SAMPLE})"
    return f"{_r(stat.average_r)} average, {stat.win_rate:.0%} above 0R (n={stat.count})"


def _reason_line(item: ReasonOutcome) -> str:
    line = f"Older data, Skip reason '{item.label}' ({item.skipped}×): {stat_words(item.outcome)}"  # noqa: RUF001
    average = item.outcome.average_r
    if average is None:
        return line + "."
    if average <= -_FLAT_R:
        return line + ", so that filter helps (those setups would have lost)."
    if average >= _FLAT_R:
        return line + ", so that filter may cost you (those setups would have made money)."
    return line + ", about break-even, so it neither helps nor hurts yet."


def _bucket_line(title: str, buckets: list[Bucket], decided: int) -> str:
    parts = [f"{b.label} {b.taken} of {b.taken + b.skipped}" for b in buckets]
    note = "" if decided >= MIN_SAMPLE else " (too few calls to judge a preference)"
    return f"{title}: " + ", ".join(parts) + note + "."


def sfp_lines(sfp: SfpProfile) -> list[str]:
    if not sfp.alerted:
        return ["SFP spotter: no setups recorded yet."]
    measured = sfp.taken_outcome.count + sfp.skipped_outcome.count
    lines = [
        f"SFP setups: {sfp.alerted} alerted; you rated {sfp.taken} Take, {sfp.skipped} Skip, "
        f"{sfp.unanswered} not rated. Outcomes: {sfp.real_outcomes} of {measured} from real "
        "demo trades, the rest simulated.",
        f"Rated Take: {stat_words(sfp.taken_outcome)}.",
        f"Rated Skip: {stat_words(sfp.skipped_outcome)}.",
    ]
    taken, skipped = sfp.taken_outcome.average_r, sfp.skipped_outcome.average_r
    if taken is not None and skipped is not None:
        verdict = "adds value" if taken > skipped else "does not add value yet"
        lines.append(
            f"Rated Take minus rated Skip: {_r(taken - skipped)} per setup, so your rating "
            f"{verdict}."
        )
    # Older data: skip reasons and notes were asked before the forward test.
    lines += [_reason_line(item) for item in sfp.skip_reasons]
    if sfp.notes:
        lines.append(f"Older SFP notes recorded: {sfp.notes}.")
    decided = sfp.taken + sfp.skipped
    for title, buckets in (
        ("Rated Take by coin", sfp.coins),
        ("Rated Take by direction", sfp.directions),
        ("Rated Take by level swept", sfp.levels),
    ):
        if buckets:
            lines.append(_bucket_line(title, buckets, decided))
    return lines


def hand_lines(hand: HandProfile) -> list[str]:
    if not hand.closed:
        return ["Hand trades: no closed hand trades in the Journal."]
    rate = (
        f"win rate {hand.win_rate:.0%} (n={hand.decided})"
        if hand.win_rate is not None
        else f"win rate too few to judge ({hand.decided} with a result, need {MIN_SAMPLE})"
    )
    lines = [
        f"Hand trades: {hand.closed} closed; {rate}; R: {stat_words(hand.outcome)} "
        "(R needs entry, exit and a planned stop)."
    ]
    if hand.review_codes:
        lines.append("Hand trade review codes: " + _code_words(hand.review_codes) + ".")
    if hand.sfp_trades:
        levels = f"; levels: {_code_words(hand.sfp_levels)}" if hand.sfp_levels else ""
        lines.append(f"Hand SFP trades: {hand.sfp_trades}{levels}.")
    return lines


def _code_words(codes: list[CodeCount]) -> str:
    return ", ".join(f"{c.label} {c.count}" for c in codes[:_BUCKETS_SHOWN])


def build_profile(
    calls: Sequence[SfpCall],
    trades: Sequence[ClosedTrade],
    lessons: Sequence[str],
    *,
    now: datetime,
) -> TradingProfile:
    sfp = sfp_profile(calls)
    hand = hand_profile(trades)
    bot = [t for t in trades if not t.hand and t.review_codes]
    bot_codes = _codes(Counter(c for t in bot for c in t.review_codes), _REVIEW_WORDS)
    lines = sfp_lines(sfp) + hand_lines(hand)
    if bot:
        lines.append(f"Bot demo trade reviews ({len(bot)} reviewed): {_code_words(bot_codes)}.")
    lines.append(f"Accepted lessons: {len(lessons)}.")
    return TradingProfile(
        generated_at=now,
        min_sample=MIN_SAMPLE,
        sfp=sfp,
        hand=hand,
        bot_reviewed=len(bot),
        bot_review_codes=bot_codes,
        accepted_lessons=len(lessons),
        lessons=[_short(text) for text in lessons[:_LESSONS_SHOWN]],
        lines=lines,
    )


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= _LESSON_CHARS else text[: _LESSON_CHARS - 1] + "…"


def profile_context(profile: TradingProfile, *, limit: int = CONTEXT_CHARS) -> str:
    """The profile for the agent's model context, complete lines within ``limit``."""

    header = (
        "Trading profile (computed from the user's recorded decisions and trades; each "
        f"figure shows its sample size; below {MIN_SAMPLE} it says too few to judge, so do "
        "not draw a conclusion from it; SFP outcomes are simulated, not real fills):"
    )
    body = [f"- {line}" for line in profile.lines]
    body += [f'- Accepted lesson (user\'s own words): "{text}"' for text in profile.lessons]
    kept = [header]
    size = len(header)
    for line in body:
        if size + len(line) + 1 > limit:
            kept.append("- (more profile lines in the Trading profile view)")
            break
        kept.append(line)
        size += len(line) + 1
    return "\n".join(kept)


# ------------------------------------------------------------------------ reads


def _is_sfp(trade: JournalTrade) -> bool:
    tags = [str(tag).strip().lower() for tag in trade.tags or []]
    return "sfp" in tags or bool(_SFP_LABEL.search(trade.strategy_label or ""))


def _sfp_level(trade: JournalTrade) -> str | None:
    # ``sfp_details`` is optional (added with the Journal SFP details); absent -> None.
    details: Any = getattr(trade, "sfp_details", None)
    if not isinstance(details, dict):
        return None
    level = details.get("level_type")
    return str(level) if level else None


def closed_trade(trade: JournalTrade) -> ClosedTrade:
    r = None
    if trade.entry_price and trade.exit_price and trade.planned_stop_price:
        r = final_r(trade.direction, trade.entry_price, trade.planned_stop_price, trade.exit_price)
    result = trade.result.value if isinstance(trade.result, TradeResult) else str(trade.result)
    return ClosedTrade(
        hand=trade.source in HAND_SOURCES,
        result=result,
        r=r,
        review_codes=tuple(
            str(tag).removeprefix(REVIEW_TAG_PREFIX)
            for tag in trade.tags or []
            if str(tag).startswith(REVIEW_TAG_PREFIX)
        ),
        sfp=_is_sfp(trade),
        sfp_level=_sfp_level(trade),
    )


def sfp_call(row: SfpSpotterDecisionRow, real_r: Decimal | None = None) -> SfpCall:
    """One rating; ``real_r`` (the demo trade's R) wins over the simulated outcome."""

    level = row.level if isinstance(row.level, dict) else {}
    return SfpCall(
        decision=row.decision,
        reasons=tuple(str(r) for r in row.reasons or []),
        has_note=bool(row.note),
        result_r=real_r if real_r is not None else row.result_r,
        real=real_r is not None,
        coin=_coin(row.symbol),
        direction=row.direction,
        level_kind=str(level.get("kind") or ""),
    )


def load_profile(
    session: Session,
    *,
    organization_id: UUID,
    user_id: UUID | None,
    now: datetime,
    since: datetime | None = None,
    until: datetime | None = None,
) -> TradingProfile:
    """Read the sources (newest ``MAX_ROWS`` each) and compute the profile.

    ``user_id`` scopes Journal trades and lessons; SFP calls belong to the
    organization (the bound owner chat answers them). ``since`` / ``until`` limit
    SFP calls by alert time and trades by exit time (used by the month in review).
    """

    calls_query = select(SfpSpotterDecisionRow).where(
        SfpSpotterDecisionRow.organization_id == organization_id
    )
    trades_query = select(JournalTrade).where(
        JournalTrade.organization_id == organization_id,
        JournalTrade.status == JournalTradeStatus.CLOSED,
        JournalTrade.source.in_((*HAND_SOURCES, JournalTradeSource.PAPER_EXECUTION)),
    )
    lessons_query = select(LessonCandidate.lesson_text).where(
        LessonCandidate.organization_id == organization_id,
        LessonCandidate.status == LessonCandidateStatus.ACCEPTED.value,
    )
    if user_id is not None:
        trades_query = trades_query.where(JournalTrade.user_id == user_id)
        lessons_query = lessons_query.where(LessonCandidate.user_id == user_id)
    if since is not None:
        calls_query = calls_query.where(SfpSpotterDecisionRow.alerted_at >= since)
        trades_query = trades_query.where(JournalTrade.exit_time >= since)
    if until is not None:
        calls_query = calls_query.where(SfpSpotterDecisionRow.alerted_at < until)
        trades_query = trades_query.where(JournalTrade.exit_time < until)
    calls = session.scalars(
        calls_query.order_by(SfpSpotterDecisionRow.alerted_at.desc()).limit(MAX_ROWS)
    ).all()
    trades = session.scalars(
        trades_query.order_by(JournalTrade.exit_time.desc()).limit(MAX_ROWS)
    ).all()
    real = _demo_results(session, organization_id, [c.candidate_id for c in calls])
    lessons = session.scalars(
        lessons_query.order_by(LessonCandidate.reviewed_at.desc().nulls_last()).limit(MAX_ROWS)
    ).all()
    return build_profile(
        [sfp_call(row, real.get(row.candidate_id) if row.candidate_id else None) for row in calls],
        [closed_trade(trade) for trade in trades],
        list(lessons),
        now=now,
    )


def _demo_results(
    session: Session, organization_id: UUID, candidate_ids: Iterable[UUID | None]
) -> dict[UUID, Decimal]:
    """R of closed bot demo trades opened from these SFP candidates (forward test)."""

    wanted = {cid for cid in candidate_ids if cid is not None}
    if not wanted:
        return {}
    out: dict[UUID, Decimal] = {}
    for trade in session.scalars(
        select(JournalTrade).where(
            JournalTrade.organization_id == organization_id,
            JournalTrade.source == JournalTradeSource.PAPER_EXECUTION,
            JournalTrade.status == JournalTradeStatus.CLOSED,
            JournalTrade.candidate_id.in_(wanted),
        )
    ):
        r = closed_trade(trade).r
        if r is not None and trade.candidate_id is not None:
            out.setdefault(trade.candidate_id, r)
    return out

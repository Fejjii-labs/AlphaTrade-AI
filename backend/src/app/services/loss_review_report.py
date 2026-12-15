"""Loss review wording and totals (pure code, templated text, no model call).

One plain sentence per trade, the weekly totals ("6 of 9 losers reached 0.5R first")
split by strategy, timeframe and coin, the Telegram message and the compact text the
in-app agent reads. Messages carry no ids, hashes or versions: a trade reads as its
coin, direction, strategy family and chart.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.services.loss_review_math import TradeLossReview, WhatIf

_MAX_TRADE_LINES = 8
_MAX_GROUP_LINES = 6
AGENT_TEXT_CHARS = 700


def r_text(r: Decimal) -> str:
    return f"{r:+.2f}R".replace("-", "\u2212")


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _what_if_clause(label: str, what_if: WhatIf) -> str | None:
    if not what_if.applicable or what_if.positive is None:
        return None
    if what_if.positive and what_if.net_r is not None:
        return f"{label} would have ended {r_text(what_if.net_r)}"
    return f"{label} would not have helped"


def trade_sentence(
    *, coin: str, direction: str, family: str, timeframe: str, review: TradeLossReview
) -> str:
    """One templated sentence about one trade. No ids."""

    chart = f"{family} {timeframe}".strip()
    if review.outcome == "breakeven":
        head = f"{coin} {direction} ({chart}) ended at break-even ({r_text(review.net_r)})"
    else:
        head = f"{coin} {direction} ({chart}) lost {abs(review.net_r):.2f}R"
    parts: list[str] = []
    if review.best_r is None:
        parts.append("the best price is unknown")
    elif review.best_r > 0:
        parts.append(f"price got to {r_text(review.best_r)} before the stop")
    else:
        parts.append("price never moved our way before the stop")
    nearest = review.nearest
    if nearest is not None:
        kind = "swing high" if direction == "long" else "swing low"
        reached = (
            ""
            if nearest.reached is None
            else " and was reached"
            if nearest.reached
            else (" and was not reached")
        )
        parts.append(
            f"the nearest {kind} ({nearest.timeframe}) was {nearest.distance_r:.2f}R away{reached}"
        )
    for label, what_if in (
        ("a 0.5R take-profit", review.what_if_half_r),
        ("take-profit 1 at that swing", review.what_if_swing),
        ("keeping the original stop", review.what_if_original_stop),
    ):
        clause = _what_if_clause(label, what_if)
        if clause:
            parts.append(clause)
    if review.trend == "unknown":
        parts.append("the 4h trend was unclear")
    else:
        parts.append(f"the 4h trend was {review.trend} the trade")
    if review.vol_percentile is not None:
        parts.append(f"volatility was in the {_ordinal(review.vol_percentile)} percentile")
    return f"{head}: {', '.join(parts[:-1])}, and {parts[-1]}." if len(parts) > 1 else f"{head}."


@dataclass(slots=True)
class ReviewView:
    """What the totals need from one stored review."""

    strategy_family: str
    timeframe: str
    coin: str
    outcome: str
    net_r: Decimal
    reached_half_r: bool | None
    trend: str
    swing_reached: bool | None
    swing_positive: bool | None
    half_r_positive: bool | None
    original_stop_applicable: bool
    original_stop_positive: bool | None
    sentence: str = ""


@dataclass(slots=True)
class Tally:
    n: int = 0
    net_r: Decimal = Decimal("0")
    half_r_known: int = 0
    half_r_reached: int = 0
    half_r_positive: int = 0
    swing_known: int = 0
    swing_reached: int = 0
    swing_positive: int = 0
    original_stop_known: int = 0
    original_stop_positive: int = 0
    trend_known: int = 0
    against_trend: int = 0

    def add(self, view: ReviewView) -> None:
        self.n += 1
        self.net_r += view.net_r
        if view.reached_half_r is not None:
            self.half_r_known += 1
            self.half_r_reached += view.reached_half_r
        self.half_r_positive += bool(view.half_r_positive)
        if view.swing_reached is not None:
            self.swing_known += 1
            self.swing_reached += view.swing_reached
        self.swing_positive += bool(view.swing_positive)
        if view.original_stop_applicable and view.original_stop_positive is not None:
            self.original_stop_known += 1
            self.original_stop_positive += view.original_stop_positive
        if view.trend != "unknown":
            self.trend_known += 1
            self.against_trend += view.trend == "against"

    def as_dict(self) -> dict[str, Any]:
        return {
            key: str(value) if isinstance(value, Decimal) else value
            for key, value in ((name, getattr(self, name)) for name in self.__dataclass_fields__)
        }


@dataclass(slots=True)
class LossTotals:
    overall: Tally = field(default_factory=Tally)
    by_strategy: dict[str, Tally] = field(default_factory=dict)
    by_timeframe: dict[str, Tally] = field(default_factory=dict)
    by_coin: dict[str, Tally] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "overall": self.overall.as_dict(),
            "by_strategy": {k: v.as_dict() for k, v in self.by_strategy.items()},
            "by_timeframe": {k: v.as_dict() for k, v in self.by_timeframe.items()},
            "by_coin": {k: v.as_dict() for k, v in self.by_coin.items()},
        }


def compute_totals(views: Iterable[ReviewView]) -> LossTotals:
    totals = LossTotals()
    for view in views:
        totals.overall.add(view)
        totals.by_strategy.setdefault(view.strategy_family, Tally()).add(view)
        totals.by_timeframe.setdefault(view.timeframe, Tally()).add(view)
        totals.by_coin.setdefault(view.coin, Tally()).add(view)
    return totals


def _ranked(groups: dict[str, Tally]) -> list[tuple[str, Tally]]:
    return sorted(groups.items(), key=lambda item: (-item[1].n, item[0]))


def half_r_line(label: str, tally: Tally) -> str:
    if not tally.half_r_known:
        return f"{label}: {tally.n} {'loser' if tally.n == 1 else 'losers'}, best price unknown"
    return f"{label}: {tally.half_r_reached} of {tally.half_r_known} losers reached 0.5R first"


def headline(tally: Tally) -> str:
    """ "6 of 9 losers reached 0.5R first", or the plain fallback."""

    if not tally.half_r_known:
        return "Best price is unknown for these trades."
    return f"{tally.half_r_reached} of {tally.half_r_known} losers reached 0.5R first"


def _overall_lines(t: Tally) -> list[str]:
    lines = [f"• {headline(t)}"]
    if t.half_r_known:
        lines.append(
            f"• A 0.5R take-profit would have ended positive in {t.half_r_positive} of {t.n}"
        )
    if t.swing_known:
        lines.append(
            f"• Take-profit 1 at the nearest swing: price reached it in {t.swing_reached} "
            f"of {t.swing_known}, positive in {t.swing_positive}"
        )
    if t.original_stop_known:
        lines.append(
            f"• Original stop instead of break-even: positive in "
            f"{t.original_stop_positive} of {t.original_stop_known}"
        )
    if t.trend_known:
        lines.append(f"• Against the 4h trend: {t.against_trend} of {t.trend_known}")
    return lines


def _group_lines(title: str, groups: dict[str, Tally]) -> list[str]:
    if not groups:
        return []
    ranked = _ranked(groups)
    lines = ["", title]
    lines += [f"• {half_r_line(name, tally)}" for name, tally in ranked[:_MAX_GROUP_LINES]]
    if len(ranked) > _MAX_GROUP_LINES:
        lines.append(f"and {len(ranked) - _MAX_GROUP_LINES} more")
    return lines


def _capped(items: Sequence[str]) -> list[str]:
    extra = len(items) - _MAX_TRADE_LINES
    return [*items[:_MAX_TRADE_LINES], *([f"and {extra} more"] if extra > 0 else [])]


def period_label(kind: str, start: date) -> str:
    if kind == "day":
        return f"{start:%a} {start.day} {start:%b %Y}"
    end = start + timedelta(days=6)
    return f"{start.day} {start:%b} \u2013 {end.day} {end:%b}"


def format_message(kind: str, start: date, views: Sequence[ReviewView]) -> str:
    """The Telegram text. A quiet period still reads as a short message."""

    scope = "this day" if kind == "day" else "this week"
    title = f"\U0001f50d AlphaTrade loss review · {period_label(kind, start)}"
    if not views:
        return f"{title}\n\nNo losing or break-even demo trades {scope}."
    totals = compute_totals(views)
    t = totals.overall
    lines = [
        title,
        "",
        f"{t.n} losing or break-even demo {'trade' if t.n == 1 else 'trades'} "
        f"· {r_text(t.net_r)} after fees",
        *_overall_lines(t),
        *_group_lines("By strategy", totals.by_strategy),
        *_group_lines("By chart", totals.by_timeframe),
        *_group_lines("By coin", totals.by_coin),
        "",
        "Trades",
        *_capped([f"• {view.sentence}" for view in views]),
        "",
        "Read-only review from past candles; nothing here changed a trade.",
    ]
    return "\n".join(lines)


def agent_text(kind: str, start: date, views: Sequence[ReviewView]) -> str:
    """Compact text for the in-app agent (at most ``AGENT_TEXT_CHARS``)."""

    label = period_label(kind, start)
    if not views:
        return f"Loss review {label}: no losing or break-even bot demo trades."
    totals = compute_totals(views)
    t = totals.overall
    parts = [
        f"Loss review {label} (bot demo, losing and break-even trades, R after fees): "
        f"{t.n} trades, {r_text(t.net_r)}."
    ]
    if t.half_r_known:
        parts.append(f"{t.half_r_reached} of {t.half_r_known} reached 0.5R first;")
        parts.append(f"a 0.5R take-profit would have ended positive in {t.half_r_positive}.")
    if t.swing_known:
        parts.append(
            f"Nearest swing reached in {t.swing_reached} of {t.swing_known} "
            f"(positive in {t.swing_positive})."
        )
    if t.original_stop_known:
        parts.append(
            f"Original stop instead of break-even positive in "
            f"{t.original_stop_positive} of {t.original_stop_known}."
        )
    if t.trend_known:
        parts.append(f"Against the 4h trend: {t.against_trend} of {t.trend_known}.")
    for title, groups in (
        ("strategy", totals.by_strategy),
        ("chart", totals.by_timeframe),
        ("coin", totals.by_coin),
    ):
        if groups:
            name, tally = _ranked(groups)[0]
            parts.append(f"Most losers by {title}: {name} ({tally.n}).")
    return " ".join(parts)[:AGENT_TEXT_CHARS]

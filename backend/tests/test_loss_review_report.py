"""Loss review wording and totals: templated, no ids."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from app.services import loss_review_math as m
from app.services import loss_review_report as r

D = Decimal
ID_LIKE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}|\b[0-9a-f]{12,}\b|\bv\d+\b|uuid|trade_id", re.I)


def _review(**over: object) -> m.TradeLossReview:
    values: dict[str, object] = {
        "outcome": "loss",
        "net_r": D("-1.06"),
        "best_r": D("0.60"),
        "best_source": "journal",
        "reached_half_r": True,
        "swings": (m.SwingLevel("4h", D("102"), D("1.00"), False),),
        "nearest": m.SwingLevel("4h", D("102"), D("1.00"), False),
        "what_if_swing": m.WhatIf(True, False, False),
        "what_if_half_r": m.WhatIf(True, True, True, D("0.44")),
        "what_if_original_stop": m.WhatIf(False, None, None, note="stop was not moved"),
        "trend": "against",
        "vol_percentile": 82,
    }
    return m.TradeLossReview(**{**values, **over})  # type: ignore[arg-type]


def test_one_plain_sentence_per_trade() -> None:
    sentence = r.trade_sentence(
        coin="BTC", direction="long", family="D-line", timeframe="1h", review=_review()
    )
    assert sentence == (
        "BTC long (D-line 1h) lost 1.06R: price got to +0.60R before the stop, the nearest swing "
        "high (4h) was 1.00R away and was not reached, a 0.5R take-profit would have ended "
        "+0.44R, take-profit 1 at that swing would not have helped, the 4h trend was against "
        "the trade, and volatility was in the 82nd percentile."
    )
    assert sentence.count(". ") == 0 and sentence.endswith(".")
    be = r.trade_sentence(
        coin="ETH",
        direction="short",
        family="Nested Continuation",
        timeframe="30m",
        review=_review(
            outcome="breakeven",
            net_r=D("-0.06"),
            best_r=None,
            nearest=None,
            what_if_swing=m.WhatIf(False, None, None),
            what_if_half_r=m.WhatIf(True, None, None),
            what_if_original_stop=m.WhatIf(True, True, True, D("1.94")),
            trend="unknown",
            vol_percentile=None,
        ),
    )
    assert be == (
        "ETH short (Nested Continuation 30m) ended at break-even (\u22120.06R): the best price is "
        "unknown, keeping the original stop would have ended +1.94R, and the 4h trend was unclear."
    )
    assert not ID_LIKE.search(sentence + be)


def _view(i: int, **over: object) -> r.ReviewView:
    values: dict[str, object] = {
        "strategy_family": "D-line" if i % 3 else "Nested Continuation",
        "timeframe": "1h" if i % 2 else "15m",
        "coin": ("BTC", "ETH", "SOL")[i % 3],
        "outcome": "loss",
        "net_r": D("-1.00"),
        "reached_half_r": i < 6,  # 6 of 9 reached 0.5R first
        "trend": "against" if i < 5 else "with",
        "swing_reached": i < 2,
        "swing_positive": i < 2,
        "half_r_positive": i < 6,
        "original_stop_applicable": i == 8,
        "original_stop_positive": True if i == 8 else None,
        "sentence": f"Trade {i}: lost 1.00R.",
    }
    return r.ReviewView(**{**values, **over})  # type: ignore[arg-type]


def test_totals_and_splits() -> None:
    views = [_view(i) for i in range(9)]
    totals = r.compute_totals(views)
    t = totals.overall
    assert (t.n, t.net_r, t.half_r_known, t.half_r_reached) == (9, D("-9.00"), 9, 6)
    assert r.headline(t) == "6 of 9 losers reached 0.5R first"
    assert (t.swing_known, t.swing_reached, t.swing_positive) == (9, 2, 2)
    assert (t.original_stop_known, t.original_stop_positive) == (1, 1)
    assert (t.trend_known, t.against_trend) == (9, 5)
    # Splits: every trade lands in exactly one group per split.
    for groups in (totals.by_strategy, totals.by_timeframe, totals.by_coin):
        assert sum(g.n for g in groups.values()) == 9
        assert sum(g.half_r_reached for g in groups.values()) == 6
    assert set(totals.by_timeframe) == {"1h", "15m"}
    assert totals.by_timeframe["1h"].n == 4 and totals.by_coin["BTC"].n == 3
    as_dict = totals.as_dict()
    assert as_dict["overall"]["net_r"] == "-9.00" and as_dict["by_coin"]["ETH"]["n"] == 3


def test_unknown_answers_are_left_out_of_the_denominators() -> None:
    unknown = _view(0, reached_half_r=None, trend="unknown", swing_reached=None)
    t = r.compute_totals([unknown, _view(1)]).overall
    assert (t.n, t.half_r_known, t.half_r_reached, t.trend_known) == (2, 1, 1, 1)
    only_unknown = r.compute_totals([unknown]).overall
    assert r.headline(only_unknown) == "Best price is unknown for these trades."


def test_message_is_short_with_key_points_and_one_line_per_trade() -> None:
    views = [
        _view(
            i,
            direction="short" if i % 2 else "long",
            best_r=D("1.38") if i == 0 else None,
        )
        for i in range(10)
    ]
    text = r.format_message("week", date(2026, 11, 23), views)
    lines = text.splitlines()
    assert lines[0] == "\U0001f50d Weekly loss review \u00b7 23 Nov \u2013 29 Nov"
    assert lines[1] == "10 losses \u00b7 \u221210.00R after fees"
    assert "Key points" in lines and "Trades" in lines
    key = lines[lines.index("Key points") + 1 : lines.index("Trades") - 1]
    assert 2 <= len(key) <= 5 and all(line.startswith("\u2022 ") for line in key)
    assert "\u2022 6 of 10 losers were up +0.5R before the stop" in key
    assert "\u2022 A 0.5R take-profit would have saved 6 of 10" in key
    assert "\u2022 5 of 10 were against the 4h trend" in key
    assert any(line.startswith("\u2022 Biggest drag: ") for line in key)
    # The long per-split sections and per-trade essays are gone.
    assert "By strategy" not in lines and "By coin" not in lines
    assert "volatility" not in text and "percentile" not in text
    trades = lines[lines.index("Trades") + 1 :]
    assert trades[0] == "\u2022 BTC long \u00b7 Nested 15m \u00b7 \u22121.00R \u00b7 was up +1.38R"
    assert "\u2022 ETH short \u00b7 D-line 1h \u00b7 \u22121.00R" in trades
    assert "and 2 more" in trades  # eight trade lines, then the rest
    assert lines[-1] == "Read-only, from past candles."
    assert not ID_LIKE.search(text)
    assert len(text) < 1200  # short enough to read at a glance


def test_key_points_when_nothing_was_up_or_against_the_trend() -> None:
    views = [
        _view(i, reached_half_r=False, half_r_positive=False, trend="with", swing_positive=False)
        for i in range(3)
    ]
    text = r.format_message("week", date(2026, 11, 23), views)
    assert "\u2022 None of the 3 losers was ever +0.5R up: they went straight to the stop" in text
    assert "take-profit would have saved" not in text
    assert "\u2022 None were against the 4h trend" in text


def test_quiet_periods_and_daily_header() -> None:
    assert r.format_message("week", date(2026, 11, 23), []).endswith(
        "No losing or break-even demo trades this week."
    )
    assert (
        r.format_message("day", date(2026, 11, 25), []).splitlines()[0].endswith("Wed 25 Nov 2026")
    )
    one = r.format_message("day", date(2026, 11, 25), [_view(0)])
    assert one.splitlines()[0].startswith("\U0001f50d Daily loss review \u00b7 ")
    assert "1 loss \u00b7 \u22121.00R after fees" in one


def test_compact_agent_text_is_bounded() -> None:
    views = [_view(i) for i in range(9)]
    text = r.agent_text("week", date(2026, 11, 23), views)
    assert text.startswith(
        "Loss review 23 Nov \u2013 29 Nov (bot demo, losing and break-even trades"
    )
    assert "6 of 9 reached 0.5R first" in text and "Against the 4h trend: 5 of 9." in text
    assert len(text) <= r.AGENT_TEXT_CHARS and not ID_LIKE.search(text)
    assert r.agent_text("week", date(2026, 11, 23), []).endswith(
        "no losing or break-even bot demo trades."
    )

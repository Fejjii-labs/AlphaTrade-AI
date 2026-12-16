"""Day review simulation on hand-made candles (pure; no database or network)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.schemas.common import TradeDirection
from app.services.automated_paper_loop import first_level_ladder_legs, htf_swing_levels
from app.services.day_review_sim import (
    Candle,
    LadderSettings,
    PlanInput,
    aggregate,
    build_ladder,
    simulate,
)

D = Decimal
T0 = datetime(2026, 11, 30, 10, 0, tzinfo=UTC)  # confirmation candle closes here
LIVE = LadderSettings(
    ladder_families=frozenset({"nested"}),
    tp1_r=D("0.75"),
    nested_targets="first_level",
    breakeven=False,
)


def path(*ohlc: tuple[float, float, float, float], start: datetime = T0) -> list[Candle]:
    step = timedelta(minutes=5)
    return [
        Candle(
            start + step * i, start + step * (i + 1), D(str(o)), D(str(h)), D(str(lo)), D(str(c))
        )
        for i, (o, h, lo, c) in enumerate(ohlc)
    ]


def trigger(
    lows_highs: list[tuple[float, float]], *, end: datetime, minutes: int = 15
) -> list[Candle]:
    """Trigger candles ending at ``end`` (oldest first); open/close at the mid."""

    step = timedelta(minutes=minutes)
    start = end - step * len(lows_highs)
    out = []
    for i, (lo, hi) in enumerate(lows_highs):
        mid = D(str((lo + hi) / 2))
        out.append(
            Candle(start + step * i, start + step * (i + 1), mid, D(str(hi)), D(str(lo)), mid)
        )
    return out


def nested(direction: TradeDirection = TradeDirection.LONG, **over: object) -> PlanInput:
    base: dict[str, object] = {
        "family": "nested",
        "direction": direction,
        "confirmed_at": T0,
        "stop": D("98") if direction is TradeDirection.LONG else D("102"),
        "targets": (D("104"),) if direction is TradeDirection.LONG else (D("96"),),
        "timeframe_minutes": 15,
    }
    base.update(over)
    return PlanInput(**base)  # type: ignore[arg-type]


def flat_history(n: int = 20) -> list[Candle]:
    return trigger([(99.5, 100.5)] * n, end=T0)


def test_tp1_tp2_then_runner_trails_last_five_closed_candles() -> None:
    # Entry 100 (open of the first 5m candle), stop 98 -> risk 2. No 4x-chart swing beyond
    # TP1, so the live planner puts TP1 at 0.75R = 101.5 (15%), TP2 at the measured move 104
    # (70%, no TP3) and leaves a 15% runner that trails closed 15m candles.
    rising = [(104 + 0.1 * (i - 2), 105 + 0.1 * (i - 2)) for i in range(2, 33)]
    bars = [(100, 101.6, 99.9, 101.4), (101.4, 104.2, 101.3, 104.0)]
    bars += [(round(lo + 0.5, 2), hi, lo, round(lo + 0.5, 2)) for lo, hi in rising]
    last_close = bars[-1][3]
    bars.append((last_close, last_close + 0.1, 100.0, 100.5))  # the drop hits the trail
    p = path(*bars)
    history = flat_history(20) + aggregate(p, 15)
    result = simulate(nested(), settings=LIVE, path=p, trigger_bars=history)
    assert result.status == "closed"
    assert result.entry == D("100")
    assert result.ladder is not None
    assert [(leg.label, leg.price, leg.fraction) for leg in result.ladder.legs] == [
        ("TP1", D("101.50"), D("0.15")),
        ("TP2", D("104"), D("0.7")),
    ]
    assert result.ladder.runner_fraction == D("0.15")
    kinds = [e.kind for e in result.events]
    assert kinds[:3] == ["entry", "tp1", "tp2"]
    assert kinds[-2:] == ["trail", "stop"]
    # Lowest low of the last five closed 15m candles before the drop: candles 6-10, whose
    # lowest 5m low is 104 + 0.1 x 16 = 105.6. The stop fills there.
    assert result.events[-1].price == D("105.6")
    expected = (D("0.15") * D("1.5") + D("0.7") * D("4") + D("0.15") * D("5.6")) / 2
    assert result.r == expected.quantize(D("0.01")) == D("1.93")


def test_stop_before_tp1_is_minus_one_r() -> None:
    p = path((100, 100.8, 99.0, 99.2), (99.2, 99.4, 97.9, 98.1), (98.1, 103, 98, 102))
    result = simulate(nested(), settings=LIVE, path=p, trigger_bars=flat_history())
    assert result.status == "closed"
    assert result.r == D("-1.00")
    assert [e.kind for e in result.events] == ["entry", "stop"]
    assert result.exit_time == T0 + timedelta(minutes=5)


def test_stop_and_target_in_one_candle_counts_the_stop_first() -> None:
    p = path((100, 104.5, 97.5, 103))
    result = simulate(nested(), settings=LIVE, path=p, trigger_bars=flat_history())
    assert result.r == D("-1.00")


def test_gap_through_the_stop_fills_at_the_open() -> None:
    p = path((100, 100.2, 99.5, 99.6), (97.0, 97.5, 96.5, 97.2))
    result = simulate(nested(), settings=LIVE, path=p, trigger_bars=flat_history())
    assert result.events[-1].price == D("97.0")
    assert result.r == D("-1.50")


def test_still_open_at_end_of_data_is_marked_at_the_last_close() -> None:
    p = path((100, 101.6, 99.9, 101.0), (101.0, 101.4, 100.5, 101.2))
    result = simulate(nested(), settings=LIVE, path=p, trigger_bars=flat_history())
    assert result.status == "open"
    assert result.exit_time is None
    assert result.events[-1].kind == "open"
    assert result.events[-1].price == D("101.2")
    # 15% at TP1 (+0.75R) and 85% marked at 101.2 (+0.6R).
    assert result.r == ((D("0.15") * D("1.5") + D("0.85") * D("1.2")) / 2).quantize(D("0.01"))


def test_breakeven_after_tp1_only_when_the_setting_is_on() -> None:
    p = path((100, 101.6, 99.9, 101.0), (101.0, 101.1, 99.0, 99.2), (99.2, 99.3, 97.0, 97.5))
    off = simulate(nested(), settings=LIVE, path=p, trigger_bars=flat_history())
    on_settings = LadderSettings(LIVE.ladder_families, LIVE.tp1_r, LIVE.nested_targets, True)
    on = simulate(nested(), settings=on_settings, path=p, trigger_bars=flat_history())
    # Off (live today): the rest stops at 98 -> 0.15 x 0.75 - 0.85 x 1.
    assert off.r == (D("0.15") * D("0.75") - D("0.85")).quantize(D("0.01"))
    # On: the stop moved to the entry after the TP1 candle -> the rest exits flat.
    assert "breakeven" in [e.kind for e in on.events]
    assert on.r == (D("0.15") * D("0.75")).quantize(D("0.01"))


def test_short_mirror() -> None:
    p = path((100, 100.1, 98.4, 98.6), (98.6, 98.7, 95.8, 96.0))
    result = simulate(
        nested(TradeDirection.SHORT),
        settings=LIVE,
        path=p,
        trigger_bars=trigger([(99.5, 100.5)] * 20, end=T0),
    )
    assert [e.kind for e in result.events][:3] == ["entry", "tp1", "tp2"]
    assert result.status == "open"  # the runner is still open at the last candle


def test_entry_through_the_stop_or_past_the_first_target_is_not_simulated() -> None:
    through = simulate(nested(), settings=LIVE, path=path((97.5, 98, 97, 97.5)), trigger_bars=[])
    assert (through.status, through.reason) == ("not_simulated", "price_through_stop_at_entry")
    single = LadderSettings(frozenset(), D("0.75"), "first_level", False)
    past = simulate(nested(), settings=single, path=path((104.5, 105, 104, 104.5)), trigger_bars=[])
    assert (past.status, past.reason) == ("not_simulated", "price_past_first_target_at_entry")
    none = simulate(
        nested(),
        settings=LIVE,
        path=path((99, 100, 98.5, 99), start=T0 - timedelta(hours=1)),
        trigger_bars=[],
    )
    assert none.reason == "no_candles_after_confirmation"


def test_ladder_comes_from_the_live_planner_with_four_x_chart_swings() -> None:
    # 15m history whose 1h (4x) candles make a confirmed swing high at 102.5.
    highs = [100, 100.5, 101, 102.5, 101, 100.5, 100.2]
    history: list[Candle] = []
    for h in highs:
        history += [(h - 1.0, h)] * 4  # type: ignore[list-item]
    bars = trigger(history, end=T0)  # type: ignore[arg-type]
    ladder = build_ladder(nested(), entry=D("100"), settings=LIVE, trigger_bars=bars)
    expected = first_level_ladder_legs(
        is_long=True,
        entry=D("100"),
        stop=D("98"),
        measured_move=D("104"),
        htf_levels=htf_swing_levels(tuple(bars), is_long=True),  # type: ignore[arg-type]
        tp1_r=D("0.75"),
    )
    assert not isinstance(ladder, str) and not isinstance(expected, str)
    assert [(leg.price, leg.fraction) for leg in ladder.legs] == [(p, f) for p, f, _ in expected[0]]
    assert [leg.price for leg in ladder.legs] == [D("101.50"), D("102.5"), D("104")]
    assert [leg.fraction for leg in ladder.legs] == [D("0.15"), D("0.5"), D("0.2")]


def test_candles_after_the_confirmation_are_never_read_for_levels() -> None:
    later = trigger([(100, 103.0)] * 12, end=T0 + timedelta(hours=3))
    with_future = build_ladder(nested(), entry=D("100"), settings=LIVE, trigger_bars=later)
    without = build_ladder(nested(), entry=D("100"), settings=LIVE, trigger_bars=[])
    assert not isinstance(with_future, str) and not isinstance(without, str)
    assert with_future.legs == without.legs


def test_family_without_stepped_exits_trades_one_target() -> None:
    sfp = PlanInput(
        family="sfp",
        direction=TradeDirection.LONG,
        confirmed_at=T0,
        stop=D("98"),
        targets=(D("103"),),
        timeframe_minutes=15,
    )
    result = simulate(sfp, settings=LIVE, path=path((100, 103.2, 99.5, 103)), trigger_bars=[])
    assert result.ladder is not None and result.ladder.rule == "single"
    assert result.r == D("1.50")
    assert result.status == "closed"


def test_dline_uses_its_recorded_fractions_and_runner() -> None:
    dline = PlanInput(
        family="d_line",
        direction=TradeDirection.LONG,
        confirmed_at=T0,
        stop=D("98"),
        targets=(D("101"), D("103"), D("105")),
        timeframe_minutes=60,
        target_fractions=(D("0.15"), D("0.5"), D("0.2")),
        runner_fraction=D("0.15"),
    )
    ladder = build_ladder(dline, entry=D("100"), settings=LIVE, trigger_bars=[])
    assert not isinstance(ladder, str)
    assert [(leg.label, leg.price, leg.fraction) for leg in ladder.legs] == [
        ("TP1", D("101"), D("0.15")),
        ("TP2", D("103"), D("0.5")),
        ("TP3", D("105"), D("0.2")),
    ]
    assert ladder.runner_fraction == D("0.15")


@pytest.mark.parametrize("minutes,count", [(15, 4), (60, 1)])
def test_aggregate_builds_utc_aligned_candles(minutes: int, count: int) -> None:
    p = path(*[(100 + i, 101 + i, 99 + i, 100.5 + i) for i in range(12)])
    out = aggregate(p, minutes)
    assert len(out) == count
    assert out[0].open == D("100") and out[0].interval_start == T0


def test_measured_move_mode_uses_the_live_1618_extension_for_tp3() -> None:
    # 15m history: anchor low 99, impulse high 101 -> span 2.
    lows_highs = [(99.5, 100.0)] * 4 + [(99.0, 100.0), (100.0, 101.0), (100.0, 100.5)]
    bars = trigger(lows_highs, end=T0)
    plan = nested(
        anchor_start=bars[4].interval_start,
        impulse_start=bars[5].interval_start,
        targets=(D("103"),),
    )
    measured = LadderSettings(frozenset({"nested"}), D("1"), "measured_move", True)
    ladder = build_ladder(plan, entry=D("100"), settings=measured, trigger_bars=bars)
    assert not isinstance(ladder, str)
    # TP1 min(1R, 60% of the way to TP2) = 101.8; TP2 103; TP3 101 + 1.618 x 2 = 104.236.
    assert [leg.price for leg in ladder.legs] == [D("101.8"), D("103"), D("104.236")]
    assert ladder.rule == "measured_move"

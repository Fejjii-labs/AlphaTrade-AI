"""Week review maths: MFE / MAE, targets reached after the exit, the wider stop, the summary."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.schemas.common import TradeDirection
from app.services.day_review_sim import Candle
from app.services.week_review_math import (
    AFTER_EXIT_CANDLES,
    TradeInput,
    analyse_trade,
    candle_window,
    merge_windows,
    summarize_week,
    week_bounds,
    week_range,
)

T0 = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
STEP = timedelta(minutes=5)
NOW = T0 + timedelta(days=5)


def bar(i: int, o: str, h: str, low: str, c: str) -> Candle:
    start = T0 + STEP * i
    return Candle(start, start + STEP, Decimal(o), Decimal(h), Decimal(low), Decimal(c))


def flat(first: int, count: int, mid: str = "101") -> list[Candle]:
    m = Decimal(mid)
    return [
        bar(i, mid, str(m + Decimal("0.5")), str(m - Decimal("0.5")), mid)
        for i in range(first, first + count)
    ]


def long_trade(**over: object) -> TradeInput:
    base: dict[str, object] = {
        "direction": TradeDirection.LONG,
        "entry_time": T0,
        "entry_price": Decimal("100"),
        "stop": Decimal("98"),
        "targets": (("TP1", Decimal("103")), ("TP2", Decimal("106"))),
        "exit_time": T0 + timedelta(minutes=42),
        "exit_price": Decimal("101"),
        "timeframe_minutes": 15,
    }
    base.update(over)
    return TradeInput(**base)  # type: ignore[arg-type]


def winner_path() -> list[Candle]:
    # 12 hours after the exit are 144 candles; the exit candle is index 8 (10:40).
    path = [
        bar(0, "100", "101", "99.5", "100.5"),
        bar(1, "100.5", "102", "100", "101.5"),
        bar(2, "101.5", "103.2", "101", "103"),  # TP1 reached here
        bar(3, "103", "104", "100.4", "101"),
        bar(4, "101", "101.5", "98.6", "100"),  # pulls back to -0.7 R after TP1: not the MAE
        *flat(5, 3),
        *flat(8, 160),
    ]
    path[8] = bar(8, "101", "101.5", "100.5", "101")
    path[20] = bar(20, "101", "106.5", "100.5", "105")  # TP2 reached after the exit
    return path


def test_winner_mfe_mae_targets_and_how_far_it_ran() -> None:
    result = analyse_trade(long_trade(), winner_path(), now=NOW)
    assert result["status"] == "ok"
    assert result["mfe_r"] == 2.0  # 104 vs entry 100, risk 2
    assert result["mae_r"] == -0.25  # worst before TP1: the 99.5 low; the later 98.6 is ignored
    tp1, tp2 = result["targets"]
    assert (tp1["label"], tp1["reached"], tp1["r"]) == ("TP1", "during", 1.5)
    assert (tp2["reached"], tp2["r"]) == ("after_exit", 3.0)
    assert tp2["reached_at"] == bar(20, "0", "0", "0", "0").interval_start.isoformat()
    assert result["after_exit"]["complete"] is True
    assert result["after_exit"]["candles"] == AFTER_EXIT_CANDLES
    # exit at 101 is +0.5 R; the best price after it, 106.5, is +3.25 R.
    assert result["ran_further_r"] == 2.75
    assert result["wider_stop"] is None


def test_the_window_after_the_exit_is_n_candles_of_the_trade_timeframe() -> None:
    # A 15m trade looks 48 x 15m = 12 hours past the exit; a candle after that is not read.
    path = winner_path()
    far = bar(8 + 144 + 2, "101", "130", "100.5", "101")
    result = analyse_trade(long_trade(), [*path, far], now=NOW)
    assert result["after_exit"]["best_r"] == 3.25
    window = candle_window(long_trade(), NOW)
    assert window == (T0, T0 + timedelta(minutes=42 + 720) - timedelta(minutes=(42 + 720) % 5))


def test_a_recent_exit_reports_how_many_candles_exist_so_far() -> None:
    now = T0 + timedelta(hours=2)
    result = analyse_trade(long_trade(), winner_path()[:24], now=now)
    after = result["after_exit"]
    assert after["complete"] is False
    assert after["candles"] < AFTER_EXIT_CANDLES


def stopped_path(*, tp1_after: bool) -> list[Candle]:
    path = [
        bar(0, "100", "100.5", "99", "99.5"),
        bar(1, "99.5", "100", "97.8", "98"),  # stop (98) touched, 1.1 R against
        bar(2, "98", "98.5", "97.2", "97.6"),
        *flat(3, 160, "99"),
    ]
    if tp1_after:
        path[30] = bar(30, "99", "103.5", "98.5", "103")  # TP1 reached later, after a -1.4 R dip
        path[10] = bar(10, "99", "99.5", "96.6", "97")  # dip of 1.7 R before TP1
    return path


def stopped(**over: object) -> TradeInput:
    return long_trade(exit_time=T0 + timedelta(minutes=7), exit_price=Decimal("98"), **over)


def test_stopped_trade_finds_the_smallest_wider_stop_that_survives_until_tp1() -> None:
    result = analyse_trade(stopped(), stopped_path(tp1_after=True), now=NOW)
    wider = result["wider_stop"]
    assert wider["status"] == "found"
    # Worst touch before TP1 is 96.6 -> 1.7 R; a stop must sit strictly beyond it: 1.71 R.
    assert wider["stop_r"] == 1.71
    assert Decimal(wider["stop_price"]) == Decimal("100") - Decimal("1.71") * 2
    assert wider["tp1_r_at_planned_stop"] == 1.5
    assert wider["tp1_r_at_wider_stop"] == 0.88  # 1.5 / 1.71
    assert result["targets"][0]["reached"] == "after_exit"
    assert result["mfe_r"] == 0.25


def test_stopped_trade_whose_first_target_never_came_has_no_wider_stop() -> None:
    result = analyse_trade(stopped(), stopped_path(tp1_after=False), now=NOW)
    assert result["wider_stop"] == {"status": "tp1_not_reached"}


def test_loser_that_already_took_tp1_is_not_a_stop_too_tight_case() -> None:
    path = [
        bar(0, "100", "103.5", "99.5", "103"),
        bar(1, "103", "103", "97.5", "98"),
        *flat(2, 160, "99"),
    ]
    trade = long_trade(exit_time=T0 + timedelta(minutes=7), exit_price=Decimal("98"))
    assert analyse_trade(trade, path, now=NOW)["wider_stop"] == {
        "status": "tp1_reached_before_exit"
    }


def test_loss_that_never_touched_the_stop_was_closed_for_another_reason() -> None:
    path = [
        bar(0, "100", "100.5", "99", "99.2"),
        bar(1, "99.2", "99.6", "98.8", "99"),
        *flat(2, 160, "99"),
    ]
    trade = long_trade(exit_time=T0 + timedelta(minutes=7), exit_price=Decimal("99"))
    assert analyse_trade(trade, path, now=NOW)["wider_stop"] == {"status": "closed_before_stop"}


def test_short_trade_mirrors_the_long_rules() -> None:
    path = [
        bar(0, "100", "100.8", "99", "99.5"),
        bar(1, "99.5", "99.8", "96.5", "97"),  # 1.75 R in favour (risk 2)
        bar(2, "97", "101.9", "96.9", "101"),
        *flat(3, 160, "100"),
    ]
    trade = TradeInput(
        TradeDirection.SHORT,
        T0,
        Decimal("100"),
        Decimal("102"),
        (("TP1", Decimal("97")),),
        T0 + timedelta(minutes=12),
        Decimal("101"),
        30,
    )
    result = analyse_trade(trade, path, now=NOW)
    assert result["mfe_r"] == 1.75
    assert result["mae_r"] == -0.4  # up to the TP1 candle only: the 100.8 high
    assert result["targets"][0]["reached"] == "during"
    assert result["wider_stop"]["status"] == "closed_before_stop"


def test_open_trade_runs_to_now_and_has_no_after_exit_numbers() -> None:
    now = T0 + timedelta(minutes=20)
    trade = long_trade(exit_time=None, exit_price=None)
    result = analyse_trade(trade, winner_path()[:4], now=now)
    assert result["status"] == "ok"
    assert result["after_exit"] is None and result["wider_stop"] is None
    assert result["mfe_r"] == 2.0


def test_unavailable_reasons_are_plain_codes() -> None:
    path = winner_path()
    assert analyse_trade(long_trade(stop=None), path, now=NOW)["reason"] == "no_stop"
    assert analyse_trade(long_trade(stop=Decimal("101")), path, now=NOW)["reason"] == (
        "stop_not_beyond_entry"
    )
    assert analyse_trade(long_trade(timeframe_minutes=1440), path, now=NOW)["reason"] == (
        "timeframe_not_supported"
    )
    assert analyse_trade(long_trade(), [], now=NOW)["reason"] == "no_candles"
    assert candle_window(long_trade(timeframe_minutes=1440), NOW) is None


def test_week_bounds_are_monday_to_sunday_utc() -> None:
    assert week_bounds(date(2026, 12, 13)) == (date(2026, 12, 7), date(2026, 12, 14))  # a Sunday
    assert week_bounds(date(2026, 12, 7))[0] == date(2026, 12, 7)
    start, end = week_range(date(2026, 12, 7))
    assert end - start == timedelta(days=7) and start.tzinfo is UTC


def test_windows_of_one_coin_are_merged_so_candles_are_read_once() -> None:
    a = (T0, T0 + timedelta(hours=2))
    b = (T0 + timedelta(hours=1), T0 + timedelta(hours=3))
    c = (T0 + timedelta(hours=9), T0 + timedelta(hours=10))
    assert merge_windows([c, b, a]) == [(T0, T0 + timedelta(hours=3)), c]


def _row(
    symbol: str, strategy: str, r: float | None, pnl: str | None, mfe: float | None
) -> dict[str, Any]:
    what_if = None if mfe is None else {"status": "ok", "mfe_r": mfe, "mae_r": -0.5}
    return {
        "symbol": symbol,
        "strategy": strategy,
        "status": "open" if r is None and pnl is None else "closed",
        "r": r,
        "net_pnl": pnl,
        "what_if": what_if,
    }


def test_summary_counts_groups_and_the_loser_split() -> None:
    trades = [
        _row("BTCUSDT", "Nested", 1.5, "30.00", 2.0),
        _row("BTCUSDT", "Nested", -1.0, "-20.00", 0.05),  # never in profit
        _row("ETHUSDT", "SFP", -1.0, "-20.00", 0.8),  # in profit, then reversed
        _row("ETHUSDT", "SFP", -0.9, "-18.00", None),  # no candle numbers
        _row("SOLUSDT", "Nested", None, None, None),  # still open
    ]
    summary = summarize_week(trades)
    assert (summary["trades"], summary["wins"], summary["losses"], summary["open"]) == (5, 1, 3, 1)
    assert summary["total_r"] == -1.4
    assert summary["net_pnl"] == "-28.00"
    assert summary["analysed"] == 3
    assert summary["avg_mfe_r"] == 0.95 and summary["avg_mae_r"] == -0.5
    assert (summary["losers_analysed"], summary["losers_never_in_profit"]) == (2, 1)
    assert summary["losers_in_profit_then_reversed"] == 1
    by_strategy = {g["name"]: g for g in summary["by_strategy"]}
    assert by_strategy["Nested"]["trades"] == 3 and by_strategy["Nested"]["wins"] == 1
    assert by_strategy["SFP"]["total_r"] == -1.9
    assert [g["name"] for g in summary["by_coin"]] == ["BTCUSDT", "ETHUSDT", "SOLUSDT"]


def test_an_empty_week_summarises_to_zeroes_and_no_averages() -> None:
    summary = summarize_week([])
    assert summary["trades"] == 0 and summary["total_r"] == 0
    assert summary["avg_mfe_r"] is None and summary["net_pnl"] is None

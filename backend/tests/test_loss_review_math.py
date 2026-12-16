"""Loss review maths on fixed candle fixtures, including the no-look-ahead guarantee."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.schemas.common import TradeDirection
from app.services import loss_review_math as m
from app.services.trade_review import Bar

D = Decimal
LONG, SHORT = TradeDirection.LONG, TradeDirection.SHORT
H1, H4 = timedelta(hours=1), timedelta(hours=4)
T0 = datetime(2026, 11, 10, 0, 0, tzinfo=UTC)
ENTRY = datetime(2026, 11, 20, 10, 30, tzinfo=UTC)  # inside the 10:00 one-hour candle


def _bar(start: datetime, high: str, low: str, close: str) -> Bar:
    return Bar(start, D(high), D(low), D(close))


def hourly(plant: dict[int, tuple[str, str]] | None = None, count: int = 251) -> list[Bar]:
    """Quiet candles under the entry price, ending at 11:00 on 20 Nov (count - 1 closed
    before the entry candle). ``plant`` maps an index to (high, low) for a swing."""

    plant = plant or {}
    bars = []
    for i in range(count):
        high, low = plant.get(i, (f"{99.4 + 0.01 * (i % 5):.2f}", f"{98.6 - 0.01 * (i % 5):.2f}"))
        bars.append(_bar(T0 + H1 * i, high, low, "99.00"))
    return bars


def four_hourly(count: int = 80, plant: dict[int, tuple[str, str]] | None = None) -> list[Bar]:
    plant = plant or {}
    bars = []
    for i in range(count):
        close = f"{80 + 0.25 * i:.2f}"  # steadily rising: the last close is above its EMA-50
        high, low = plant.get(i, (f"{float(close) + 0.4:.2f}", f"{float(close) - 0.4:.2f}"))
        bars.append(_bar(T0 + H4 * i, high, low, close))
    return bars


def index_of(start: datetime, step: timedelta, moment: datetime) -> int:
    return int((moment - start) / step)


def trade(**over: object) -> m.TradeInput:
    values: dict[str, object] = {
        "direction": LONG,
        "entry": D("100"),
        "stop": D("98"),
        "exit_price": D("98"),
        "entry_time": ENTRY,
        "exit_time": ENTRY + timedelta(hours=5),
        "timeframe": "1h",
        "tp1": D("104"),
        "mfe_price": D("101.2"),
        "exit_reason": "stop_loss",
    }
    return m.TradeInput(**{**values, **over})  # type: ignore[arg-type]


def swing_fixture() -> dict[str, list[Bar]]:
    # 1h swing high at 103 (1.5R); 4h swing high at 102 (1.0R), both well before the entry.
    return {
        "1h": hourly({150: ("103.00", "98.60")}),
        "4h": four_hourly(plant={30: ("102.00", "86.0")}),
    }


def test_stop_loss_review_best_price_swings_and_what_ifs() -> None:
    review = m.review_trade(trade(), swing_fixture())
    assert review is not None
    assert review.outcome == "loss" and review.net_r == D("-1.06")
    assert review.best_r == D("0.60") and review.best_source == "journal"
    assert review.reached_half_r is True
    # Own timeframe is 1h, so 1h is read once; the 4h swing is nearer (1.0R) and not reached.
    assert [(s.timeframe, s.price, s.distance_r, s.reached) for s in review.swings] == [
        ("1h", D("103.00"), D("1.50"), False),
        ("4h", D("102.00"), D("1.00"), False),
    ]
    assert review.nearest is not None and review.nearest.timeframe == "4h"
    # TP1 at the swing was never reached, so it would not have helped.
    assert review.what_if_swing.reached is False and review.what_if_swing.positive is False
    # 0.5R was reached: a full exit there is +0.44R after fees.
    assert review.what_if_half_r.positive is True and review.what_if_half_r.net_r == D("0.44")
    # The stop was never moved, so the break-even what-if does not apply.
    assert not review.what_if_original_stop.applicable
    assert review.trend == "with"


def test_swing_reached_makes_that_what_if_positive() -> None:
    review = m.review_trade(trade(mfe_price=D("102.4")), swing_fixture())
    assert review is not None and review.nearest is not None
    assert review.nearest.reached is True and review.what_if_swing.positive is True
    assert review.what_if_swing.net_r == D("0.94")  # 1.0R minus about 0.06R of fees


def test_best_price_never_moved_our_way() -> None:
    review = m.review_trade(trade(mfe_price=D("99.5")), swing_fixture())
    assert review is not None
    assert review.best_r == D("-0.25") and review.reached_half_r is False
    assert review.what_if_half_r.positive is False


def test_best_price_from_candles_inside_the_trade_when_no_journal_value() -> None:
    candles = swing_fixture()
    entry_bar = index_of(T0, H1, ENTRY) + 1  # first candle fully after the entry
    own = list(candles["1h"]) + [
        _bar(T0 + H1 * (251 + i), "100.30", "99.60", "100.00") for i in range(10)
    ]
    own[entry_bar] = _bar(own[entry_bar].start, "101.00", "99.80", "100.50")
    own[entry_bar + 1] = _bar(own[entry_bar + 1].start, "100.20", "99.00", "99.50")
    review = m.review_trade(trade(mfe_price=None), {**candles, "1h": own})
    assert review is not None
    assert review.best_source == "candles" and review.best_r == D("0.50")
    assert review.reached_half_r is True
    # No journal value and no candles inside the trade: unknown, and nothing is claimed.
    none = m.review_trade(trade(mfe_price=None), {**candles, "1h": hourly()[: entry_bar - 5]})
    assert none is not None and none.best_r is None and none.reached_half_r is None
    assert none.what_if_half_r.positive is None and none.best_source == "unknown"


def test_short_is_the_mirror_image() -> None:
    def flip(bar: Bar) -> Bar:
        return Bar(bar.start, 200 - bar.low, 200 - bar.high, 200 - (bar.close or D(0)))

    review = m.review_trade(
        trade(
            direction=SHORT,
            stop=D("102"),
            exit_price=D("102"),
            mfe_price=D("98.8"),
        ),
        {tf: [flip(b) for b in bars] for tf, bars in swing_fixture().items()},
    )
    assert review is not None and review.net_r == D("-1.06")
    assert review.best_r == D("0.60") and review.trend == "with"  # a falling 4h trend
    assert review.nearest is not None and review.nearest.distance_r == D("1.00")
    assert [s.price for s in review.swings] == [D("97.00"), D("98.00")]  # swing lows below


def test_trend_against_and_unclear() -> None:
    falling = [
        _bar(
            T0 + H4 * i,
            f"{120 - 0.25 * i + 0.4:.2f}",
            f"{120 - 0.25 * i - 0.4:.2f}",
            f"{120 - 0.25 * i:.2f}",
        )
        for i in range(80)
    ]
    review = m.review_trade(trade(), {**swing_fixture(), "4h": falling})
    assert review is not None and review.trend == "against"
    short_history = m.review_trade(trade(), {**swing_fixture(), "4h": four_hourly(30)})
    assert short_history is not None and short_history.trend == "unknown"


def test_no_look_ahead_in_the_entry_context() -> None:
    clean = swing_fixture()
    base = m.review_trade(trade(), clean)
    assert base is not None
    # Candles that close after the entry: a huge swing, a crash, wild volatility.
    own = list(clean["1h"]) + [
        _bar(T0 + H1 * (251 + i), "100.60", "99.90", "100.20") for i in range(5)
    ]
    future_own = [
        b if b.start + H1 <= ENTRY else _bar(b.start, "100.90", "90.00", "95.00") for b in own
    ]
    future_own[index_of(T0, H1, ENTRY) + 2] = _bar(
        T0 + H1 * (index_of(T0, H1, ENTRY) + 2), "100.95", "90.0", "91.0"
    )
    four = [
        b if b.start + H4 <= ENTRY else _bar(b.start, "101.50", "60.00", "61.00")
        for b in clean["4h"]
    ] + [_bar(T0 + H4 * (80 + i), "100.00", "50.00", "55.00") for i in range(8)]
    later = m.review_trade(trade(), {"1h": future_own, "4h": four})
    assert later is not None
    assert (later.swings, later.nearest, later.trend, later.vol_percentile) == (
        base.swings,
        base.nearest,
        base.trend,
        base.vol_percentile,
    )


def test_a_candle_open_at_entry_and_the_newest_candles_are_never_swings() -> None:
    # A peak made by the candle that was still open at entry, and one made by the last
    # closed candle (not yet confirmed by two candles after it), are not swings.
    last_closed = index_of(T0, H1, ENTRY) - 1  # the 09:00 candle closes at 10:00
    bars = hourly({index_of(T0, H1, ENTRY): ("105.00", "98.6"), last_closed: ("104.00", "98.6")})
    level = m.nearest_swing_against(trade(), bars, H1)
    assert level is None
    # With a swing candle three closed candles back, it is confirmed.
    confirmed = hourly({last_closed - 2: ("104.00", "98.6")})
    assert m.nearest_swing_against(trade(), confirmed, H1) == D("104.00")


def test_volatility_percentile() -> None:
    quiet = hourly()
    cutoff = index_of(T0, H1, ENTRY)  # candles before this index closed by the entry
    wild = [
        _bar(b.start, "103.00", "95.00", "99.00") if cutoff - 15 <= i < cutoff else b
        for i, b in enumerate(quiet)
    ]
    assert (m.volatility_percentile(wild, H1, ENTRY) or 0) >= 90
    calm_now = [
        _bar(b.start, "103.00", "95.00", "99.00") if i < cutoff - 20 else b
        for i, b in enumerate(quiet)
    ]
    assert (m.volatility_percentile(calm_now, H1, ENTRY) or 100) <= 40
    assert m.volatility_percentile(quiet[: m.ATR_PERIOD + 10], H1, ENTRY) is None


def break_even_trade(**over: object) -> m.TradeInput:
    return trade(exit_price=D("100.0"), exit_reason="breakeven_stop", mfe_price=D("101.2"), **over)


def after_exit(rows: list[tuple[str, str]]) -> dict[str, list[Bar]]:
    candles = swing_fixture()
    exit_time = ENTRY + timedelta(hours=5)
    first = index_of(T0, H1, exit_time) + 1
    own = list(candles["1h"][:first])
    own += [_bar(T0 + H1 * (first + i), h, lo, "100.00") for i, (h, lo) in enumerate(rows)]
    return {**candles, "1h": own}


@pytest.mark.parametrize(
    ("rows", "reached", "positive"),
    [
        ([("101.0", "99.5"), ("104.2", "100.0")], True, True),  # TP1 first
        ([("101.0", "99.5"), ("100.5", "97.9"), ("105.0", "100")], False, False),  # stop first
        ([("105.0", "97.0")], False, False),  # both in one candle: the stop counts first
        ([("101.0", "99.5")] * 3, None, None),  # neither within the candles
    ],
)
def test_original_stop_instead_of_break_even(
    rows: list[tuple[str, str]], reached: bool | None, positive: bool | None
) -> None:
    review = m.review_trade(break_even_trade(), after_exit(rows))
    assert review is not None and review.outcome == "breakeven"
    what_if = review.what_if_original_stop
    assert what_if.applicable and (what_if.reached, what_if.positive) == (reached, positive)
    if positive:
        assert what_if.net_r == D("1.94")  # 2R minus about 0.06R of fees


def test_break_even_by_price_needs_a_real_run_first_and_a_plan_target() -> None:
    by_price = trade(exit_price=D("100.05"), exit_reason=None)
    review = m.review_trade(by_price, after_exit([("104.5", "100")]))
    assert review is not None and review.what_if_original_stop.positive is True
    no_run = m.review_trade(
        trade(exit_price=D("100.05"), exit_reason=None, mfe_price=D("100.2")), after_exit([])
    )
    assert no_run is not None and not no_run.what_if_original_stop.applicable
    no_plan = m.review_trade(break_even_trade(tp1=None), after_exit([]))
    assert no_plan is not None and no_plan.what_if_original_stop.positive is None


def test_winners_and_unusable_trades_are_not_reviewed() -> None:
    assert m.review_trade(trade(exit_price=D("103")), swing_fixture()) is None
    assert m.review_trade(trade(stop=D("100")), swing_fixture()) is None  # no risk
    assert m.review_trade(trade(timeframe="3d"), swing_fixture()) is None
    # Flat before fees is a small loss after fees: reviewed as break-even.
    flat = m.review_trade(
        trade(exit_price=D("100"), exit_reason=None, mfe_price=D("100.2")), swing_fixture()
    )
    assert flat is not None and flat.outcome == "breakeven" and flat.net_r == D("-0.06")

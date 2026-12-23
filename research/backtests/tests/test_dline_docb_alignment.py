"""D-line one-year study aligned with docB section 2 (live checks, fees, one position per coin)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from dline_docb import (
    TAKER,
    apply_docb_costs,
    docb_live_checks,
    fee_rule_ok,
    one_position_per_coin,
    select_docb_trades,
)
from dline_retest_study import MAKER


def bar(start: datetime, o, h, lo, c):
    return SimpleNamespace(interval_start=start, interval_end=start + timedelta(hours=1),
                           open=Decimal(str(o)), high=Decimal(str(h)), low=Decimal(str(lo)),
                           close=Decimal(str(c)))


def long_signal(stop="98", targets=(("102", "0.15"), ("104", "0.5"), ("106", "0.2"))):
    from app.schemas.common import TradeDirection

    return SimpleNamespace(direction=TradeDirection.LONG, stop=Decimal(stop),
                           targets=[SimpleNamespace(price=Decimal(p), fraction=Decimal(f)) for p, f in targets])


# ---------------------------------------------------------------- fee rule (risk v2)
def test_fee_rule_threshold_is_about_0_7_percent_from_the_mid_entry():
    # review: 2 * 0.06% <= (d - 0.1%) / 5  ->  d >= 0.7%
    assert not fee_rule_ok(1, 100.0, 100.0 * (1 - 0.0065))
    assert fee_rule_ok(1, 100.0, 100.0 * (1 - 0.0075))
    assert not fee_rule_ok(-1, 100.0, 100.0 * (1 + 0.0065))
    assert fee_rule_ok(-1, 100.0, 100.0 * (1 + 0.0075))


def test_fee_rule_matches_bt3y_live_checks():
    bt3y = pytest.importorskip("bt3y_common")
    for sign, d in ((1, 0.004), (1, 0.0069), (1, 0.0071), (-1, 0.005), (-1, 0.02)):
        stop = 100.0 * (1 - sign * d)
        ladder = [(100.0 + sign * 3.0, 0.5)]
        expected = bt3y.live_checks(sign, 100.0, stop, ladder) != "fees"
        assert fee_rule_ok(sign, 100.0, stop) == expected


def test_live_checks_reject_reward_below_risk_from_the_zone_edge():
    checks = docb_live_checks(long_signal(stop="98", targets=(("101", "1.0"),)), entry=Decimal("100"))
    assert checks["reward_below_risk"] is True
    assert checks["live_ok"] is False


def test_live_checks_pass_a_clean_two_percent_stop_setup():
    checks = docb_live_checks(long_signal(), entry=Decimal("100"))
    assert checks == {"geometry": True, "reward_below_risk": False, "fees": False, "live_ok": True}


# ---------------------------------------------------------------- retest fee
def _flat_then_target_bars():
    t = datetime(2026, 1, 1, tzinfo=UTC)
    bars = [bar(t + timedelta(hours=k), 100, 100.2, 99.8, 100) for k in range(3)]
    bars.append(bar(t + timedelta(hours=3), 100, 103.5, 99.9, 103.4))
    bars += [bar(t + timedelta(hours=k), 103.4, 103.6, 103.3, 103.5) for k in range(4, 6)]
    return bars


class _NoMinutes:
    def window(self, bar):
        return None


def test_retest_entry_pays_the_taker_fee_under_docb():
    import dline_1m_study as study

    bars, sig = _flat_then_target_bars(), long_signal()
    legacy = study.simulate(bars, sig, Decimal("100"), 0, retest=True, maker_entry=True, minutes=_NoMinutes())
    docb = study.simulate(bars, sig, Decimal("100"), 0, retest=True, maker_entry=True, minutes=_NoMinutes(),
                          fee_spec="docb")
    breakout = study.simulate(bars, sig, Decimal("100"), 0, retest=False, maker_entry=False, minutes=_NoMinutes(),
                              fee_spec="docb")
    # docB: 0.06% on every entry, so a retest entry costs the same as a breakout entry
    assert docb["entry_fee_rate"] == float(TAKER)
    assert breakout["entry_fee_rate"] == float(TAKER)
    assert legacy["entry_fee_rate"] == float(MAKER)
    assert docb["net_r"] < legacy["net_r"]
    assert docb["net_r"] == pytest.approx(breakout["net_r"])


def test_legacy_default_is_unchanged():
    import dline_1m_study as study

    out = study.simulate(_flat_then_target_bars(), long_signal(), Decimal("100"), 0, retest=True,
                         maker_entry=True, minutes=_NoMinutes())
    assert out["entry_fee_rate"] == float(MAKER)
    assert "slippage_r" not in out  # legacy rows keep their shape


# ---------------------------------------------------------------- slippage + funding in the study
def test_study_costs_reduce_net_r_and_zero_costs_match_legacy():
    import dline_1m_study as study
    from execution_costs import ExecutionCosts

    bars, sig = _flat_then_target_bars(), long_signal()
    legacy = study.simulate(bars, sig, Decimal("100"), 0, retest=False, maker_entry=False, minutes=_NoMinutes())
    zero = study.simulate(bars, sig, Decimal("100"), 0, retest=False, maker_entry=False, minutes=_NoMinutes(),
                          costs=ExecutionCosts(slippage_bps=0.0, funding_rate=0.0))
    costed = study.simulate(bars, sig, Decimal("100"), 0, retest=False, maker_entry=False, minutes=_NoMinutes(),
                            costs=ExecutionCosts(slippage_bps=5.0, funding_rate=0.0001))
    assert zero["net_r"] == pytest.approx(legacy["net_r"])
    assert zero["net_after_costs_r"] == pytest.approx(legacy["net_r"])
    assert costed["slippage_r"] > 0
    assert costed["net_after_costs_r"] < legacy["net_r"]
    assert costed["net_r"] == pytest.approx(legacy["net_r"])  # fee-only net stays comparable


def test_stop_exit_pays_slippage_on_both_sides():
    import dline_1m_study as study
    from execution_costs import ExecutionCosts

    t = datetime(2026, 1, 1, tzinfo=UTC)
    bars = [bar(t, 100, 100.1, 99.9, 100), bar(t + timedelta(hours=1), 100, 100.1, 97.5, 97.8)]
    out = study.simulate(bars, long_signal(), Decimal("100"), 0, retest=False, maker_entry=False,
                         minutes=_NoMinutes(), costs=ExecutionCosts(slippage_bps=5.0))
    # risk = 2; entry slips 100 -> 100.05, stop 98 -> 97.951: (0.05 + 0.049) / 2
    assert out["slippage_r"] == pytest.approx((0.05 + 98 * 0.0005) / 2, rel=1e-9)
    assert out["funding_r"] == 0.0
    assert out["net_after_costs_r"] == pytest.approx(out["net_r"] - out["slippage_r"])


# ---------------------------------------------------------------- one position per coin
def row(symbol, tf, entry, exit_, net=1.0, live_ok=True, risk=1.5, direction="long"):
    return {"symbol": symbol, "timeframe": tf, "direction": direction,
            "breakout": {"entry_at": entry, "exit_at": exit_, "net_r": net, "risk_pct": risk},
            "docb": {"live_ok": live_ok}}


def test_one_position_per_coin_skips_overlapping_trades_across_timeframes_and_directions():
    rows = [
        row("ETHUSDT", "1h", "2026-01-01T01:00", "2026-01-01T05:00"),
        row("ETHUSDT", "30m", "2026-01-01T02:00", "2026-01-01T03:00"),  # overlaps: skipped
        row("ETHUSDT", "1h", "2026-01-01T03:00", "2026-01-01T04:00", direction="short"),  # skipped
        row("BTCUSDT", "30m", "2026-01-01T02:00", "2026-01-01T03:00"),  # other coin: taken
        row("ETHUSDT", "30m", "2026-01-01T05:00", "2026-01-01T06:00"),  # at exit: taken
    ]
    taken = one_position_per_coin(rows, "breakout")
    assert [(r["symbol"], r["timeframe"], r["breakout"]["entry_at"]) for r in taken] == [
        ("ETHUSDT", "1h", "2026-01-01T01:00"),
        ("BTCUSDT", "30m", "2026-01-01T02:00"),
        ("ETHUSDT", "30m", "2026-01-01T05:00"),
    ]


def test_select_docb_trades_applies_timeframes_live_checks_stop_rule_and_position_limit():
    rows = [
        row("ETHUSDT", "15m", "2026-01-01T01:00", "2026-01-01T02:00"),  # 15m excluded
        row("ETHUSDT", "1h", "2026-01-01T01:00", "2026-01-01T05:00"),
        row("ETHUSDT", "30m", "2026-01-01T02:00", "2026-01-01T03:00"),  # overlap
        row("BTCUSDT", "1h", "2026-01-01T01:00", "2026-01-01T02:00", live_ok=False),  # fee rule
        row("BTCUSDT", "30m", "2026-01-01T01:00", "2026-01-01T02:00", risk=0.8),  # stop < 1%
        row("TAOUSDT", "1h", "2026-01-01T01:00", "2026-01-01T02:00"),
    ]
    taken = select_docb_trades(rows, "breakout", timeframes=("30m", "1h"), min_stop_pct=1.0)
    assert sorted(r["symbol"] for r in taken) == ["ETHUSDT", "TAOUSDT"]


def test_apply_docb_costs_prefers_cost_inclusive_net():
    assert apply_docb_costs({"net_r": 0.5, "net_after_costs_r": 0.3}) == 0.3
    assert apply_docb_costs({"net_r": 0.5}) == 0.5

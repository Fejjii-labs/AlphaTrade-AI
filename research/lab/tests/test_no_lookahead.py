"""Every feature and level must use closed candles only (close time <= signal time)."""

from __future__ import annotations

import numpy as np
import schema
from conftest import HOUR, T0, TF_MS, flat_rows, make_market

import replay

N1H, N4H = 900, 200


def build_market(seed: int = 1):
    rng = np.random.default_rng(seed)
    rows = flat_rows(10)
    mk = make_market(rows, n_bars=N1H)
    mk.bars["4h"] = {k: v for k, v in make_market(rows, n_bars=N4H).bars["4h"].items()}
    for tf in ("15m", "30m", "1h", "2h", "4h"):
        b = mk.bars[tf]
        n = len(b["t"])
        c = 100 + np.cumsum(rng.normal(0, 1, n))
        b["c"][:] = c
        b["o"][:] = np.concatenate(([c[0]], c[:-1]))
        b["h"][:] = np.maximum(b["o"], b["c"]) + rng.random(n)
        b["l"][:] = np.minimum(b["o"], b["c"]) - rng.random(n)
    mk.ema4 = replay.ema(mk.bars["4h"]["c"], 50)
    mk.atr1h = replay.atr_series(mk.bars["1h"])
    return mk


def corrupt_from(mk, ms, *, inclusive_open=True):
    """Overwrite every candle that is NOT closed at ``ms`` (open + length > ms) with huge values."""
    for tf, b in mk.bars.items():
        bad = b["t"] + TF_MS[tf] > ms
        for key in ("o", "h", "l", "c"):
            b[key][bad] = 1e6 * (1 + np.arange(bad.sum()))
    mk.ema4 = replay.ema(mk.bars["4h"]["c"], 50)
    mk.atr1h = replay.atr_series(mk.bars["1h"])


SIGNAL_MS = T0 + 800 * HOUR + 17 * 60_000  # mid-candle on purpose: that candle is still open


def snapshot(mk, sign=1):
    return {
        "trend": replay.trend_4h(mk, SIGNAL_MS),
        "vol": replay.vol_percentile(mk, SIGNAL_MS),
        "levels": {tf: replay.swing_levels(mk, "1h", tf, SIGNAL_MS, sign) for tf in ("trade", "1h", "4h")},
        "closed": {tf: replay.closed_idx(b, tf, SIGNAL_MS) for tf, b in mk.bars.items()},
    }


def test_features_ignore_candles_that_are_not_closed_at_signal_time():
    a, b = build_market(), build_market()
    corrupt_from(b, SIGNAL_MS)
    assert snapshot(a) == snapshot(b)
    assert snapshot(a, -1) == snapshot(b, -1)


def test_features_do_react_to_closed_candles():  # guards the test above against being vacuous
    a, b = build_market(), build_market()
    k = replay.closed_idx(b.bars["1h"], "1h", SIGNAL_MS)
    b.bars["1h"]["c"][k] *= 1.5
    b.bars["1h"]["h"][k] *= 1.5
    b.atr1h = replay.atr_series(b.bars["1h"])
    assert snapshot(a)["vol"] != snapshot(b)["vol"]


def test_candle_open_at_signal_time_is_not_closed():
    b = build_market().bars["1h"]
    k = replay.closed_idx(b, "1h", SIGNAL_MS)
    assert b["t"][k] + HOUR <= SIGNAL_MS < b["t"][k + 1] + HOUR
    assert replay.closed_idx(b, "1h", int(b["t"][k] + HOUR)) == k  # closes exactly at ms: closed


def test_swing_pivots_need_two_closed_bars_after_them():
    mk = build_market()
    lv1 = replay.swing_levels(mk, "1h", "1h", SIGNAL_MS, 1)
    k = replay.closed_idx(mk.bars["1h"], "1h", SIGNAL_MS)
    mk.bars["1h"]["h"][k] = 1e9  # the newest closed candle: cannot be a confirmed pivot yet
    assert replay.swing_levels(mk, "1h", "1h", SIGNAL_MS, 1) == lv1


def test_candidate_ladder_and_skip_do_not_see_the_future():
    cand = schema.normalize({
        "id": "x", "hypothesis": "swing targets with filters, no look-ahead",
        "tp": {"mode": "swing", "tf": "1h", "min_r": 0.5, "max_r": 4.0},
        "filters": {"trend_4h": True, "vol_pct": {"min": 10, "max": 90},
                    "min_opposing_level_r": {"tf": "4h", "min_r": 1.0}}})
    trade = {"sign": 1, "symbol": "BTCUSDT", "tf": "1h", "signal_ms": SIGNAL_MS, "entry_ms": SIGNAL_MS,
             "entry": 100.0, "stop": 98.0, "ladder": [[101, 0.15], [102, 0.5], [103, 0.2]],
             "family": "nested", "be": False}
    a, b = build_market(), build_market()
    corrupt_from(b, SIGNAL_MS)
    assert replay.candidate_ladder(trade, cand, a) == replay.candidate_ladder(trade, cand, b)
    assert replay.skip_reason(trade, cand, a) == replay.skip_reason(trade, cand, b)


def test_hour_filter_uses_the_signal_time_only():
    cand = schema.normalize({"id": "h", "hypothesis": "only trade inside two utc hours",
                             "filters": {"hours_utc": {"allow": [(SIGNAL_MS // 3_600_000) % 24]}}})
    mk = build_market()
    ok = {"sign": 1, "symbol": "BTCUSDT", "tf": "1h", "signal_ms": SIGNAL_MS, "entry": 100.0, "stop": 98.0,
          "family": "nested"}
    assert replay.skip_reason(ok, cand, mk) is None
    assert replay.skip_reason({**ok, "signal_ms": SIGNAL_MS + HOUR}, cand, mk) == "filter_hour"

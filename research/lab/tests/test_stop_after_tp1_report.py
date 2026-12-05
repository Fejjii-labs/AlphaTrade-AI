"""stop_after_tp1_report.metrics on hand-made replay results (no data needed)."""

from __future__ import annotations

import stop_after_tp1_report as rep


def t(fam, coin, n=3):
    return {"family": fam, "symbol": coin, "ladder": [[1, 0.15]] * n}


def x(r, hits, stop_last=True, taken=True):
    return {"r": r, "hits": hits, "taken": taken, "fills": [(0, 1.0, 1.0, stop_last)] if taken else []}


def test_metrics_counts_winners_turned_losers_and_cut_winners():
    trades = [t("nested", "BTCUSDT"), t("nested", "ETHUSDT"), t("dline", "BTCUSDT"), t("dline", "ZECUSDT")]
    labels = ["p1", "p1", "p2", "p2"]
    base = [x(-1.0, 1), x(2.0, 3, False), x(-0.9, 1), x(1.5, 2)]
    var = [x(-0.4, 1), x(0.3, 1), x(-0.9, 1), x(0.0, 0, taken=False)]
    o = rep.metrics(trades, labels, {"base": base, "V1": var})
    assert o["slots"] == {"all": 4, "nested": 2, "dline": 2}
    assert o["sides"]["base"]["all"]["reached_tp1"] == 4
    assert o["sides"]["base"]["all"]["tp1_then_negative"] == 2
    assert o["sides"]["V1"]["all"]["reached_tp1"] == 3
    assert o["sides"]["V1"]["all"]["tp1_then_negative"] == 2
    v = o["vs"]["V1"]
    assert v["all"]["base_tp1_set"] == {"n": 4, "negative_base": 2, "negative_variant": 2}
    assert v["all"]["cut_winners"]["n"] == 2 and v["all"]["cut_winners"]["base_tp2_tp3"] == 2
    assert abs(v["all"]["cut_winners"]["cost_r"] - (-1.7 - 1.5)) < 1e-9
    assert v["nested"]["cut_winners"]["n"] == 1 and v["dline"]["acted"]["skipped"] == 1
    assert v["all"]["acted"]["r_changed"] == 3
    assert v["nested"]["acted"]["stopped_after_tp1_before_last"] == 2
    assert set(v["dline"]["by_coin"]) == {"BTCUSDT", "ZECUSDT"} and set(v["nested"]["by_period"]) == {"p1"}
    assert abs(v["nested"]["paired"]["diff"] - ((0.6 - 1.7) / 2)) < 1e-9
    md = rep.markdown({"set_sha12": "x", "slippage_bps": 3, **o})
    assert "| V1 | dline |" in md

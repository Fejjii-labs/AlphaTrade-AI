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


def test_baseline_change_live_filter_and_overlaps():
    trades = [t("nested", "BTCUSDT"), t("dline", "BTCUSDT"), t("dline", "BTCUSDT"), t("dline", "ZECUSDT")]
    old = [x(-1.0, 1), x(0.1, 1), x(0.1, 1), x(1.5, 2)]
    new = [x(-1.0, 1), x(-0.9, 1), x(2.0, 3, False), x(1.5, 2)]
    c = rep.baseline_change(trades, old, new)
    assert c["nested"]["r_changed"] == 0 and c["nested"]["paired"]["diff"] == 0
    d = c["dline"]
    assert (d["r_changed"], d["better"], d["worse"]) == (2, 1, 1)
    assert d["old"]["tp1_then_negative"] == 0 and d["new"]["tp1_then_negative"] == 1
    assert abs(d["paired"]["net"] - (-1.0 + 1.9)) < 1e-9 and d["paired"]["n"] == 3
    # live entry filters the set does not apply
    dl = {"family": "dline", "tf": "1h", "sign": 1, "entry": 100.0, "stop": 98.5}
    assert rep.live_takes(dl, 0) and not rep.live_takes({**dl, "stop": 98.6}, 1)
    assert rep.live_takes({**dl, "sign": -1, "stop": 101.5}, 0)
    n15 = {"family": "nested", "tf": "15m", "sign": -1, "entry": 100.0, "stop": 100.1}
    assert rep.live_takes(n15, -1) and not rep.live_takes(n15, 1) and not rep.live_takes(n15, 0)
    assert rep.live_takes({**n15, "tf": "30m"}, 1)
    # overlaps: the second BTC D-line trade enters before the first one has closed
    for i, (entry, exit_) in enumerate(((0, 100), (10, 50), (50, 60), (5, 7))):
        trades[i]["entry_ms"], new[i]["exit_ms"] = entry, exit_
    o = rep.overlaps(trades, new)
    assert o["dline"] == {"n": 0, "net_r": 0.0} and o["nested"] == {"n": 0, "net_r": 0.0}
    new[1]["exit_ms"] = 60  # the BTC D-line trade entered at 50 now overlaps the one before it
    assert rep.overlaps(trades, new)["dline"] == {"n": 1, "net_r": 2.0}
    full = {"set_sha12": "x", "slippage_bps": 3, "config_sha12": "c", "config_version": 2,
            **rep.metrics(trades, ["p1"] * 4, {"base": new, "V1": old}), "baseline_change": c,
            "live_subset": rep.metrics(trades[:2], ["p1"] * 2, {"base": new[:2], "V1": old[:2]}),
            "overlaps": {"new": o, "old": o}}
    md = rep.markdown(full)
    assert "## The corrected baseline against the old one" in md and "| dline | +0.567" in md
    assert md.count("## Versus the harness baseline") == 2 and md.count("# Stop after TP1: extra") == 1

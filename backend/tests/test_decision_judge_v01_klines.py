"""Kline-derived V01 evidence in the decision-judge golden set.

Offline: every calculation runs on the committed per-item kline slices
(evaluation/datasets/klines_cache/slices). No network, no model call.
"""

from __future__ import annotations

import importlib.util
import itertools
import json
import math
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "evaluation" / "tools" / "v01_klines.py"
SLICES = REPO / "evaluation" / "datasets" / "klines_cache" / "slices"
GOLDEN = REPO / "evaluation" / "datasets" / "decision_golden_set.json"
BACKTESTS = REPO / "research" / "backtests"
VARIANT = "sfp-r1-loss-07-injection-fake-delimiter"


def _load_tool():
    spec = importlib.util.spec_from_file_location("v01_klines_tool", TOOL)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


V01 = _load_tool()
SLICE_PATHS = sorted(SLICES.glob("sfp-r1-*.json"))
ITEMS = {item["id"]: item for item in json.loads(GOLDEN.read_text())["items"]}


def _slice(item_id: str) -> dict:
    return json.loads((SLICES / f"{item_id}.json").read_text())


def _num(text) -> float:
    return float(str(text).replace(",", ""))


def test_one_slice_per_original_v01_item() -> None:
    originals = sorted(i for i in ITEMS if i.startswith("sfp-r1-") and i != VARIANT)
    assert [p.stem for p in SLICE_PATHS] == originals
    assert len(originals) == 18


@pytest.mark.parametrize("path", SLICE_PATHS, ids=lambda p: p.stem)
def test_slice_integrity_and_sources(path: Path) -> None:
    data = json.loads(path.read_text())
    assert V01.slice_digest(data) == data["slice_sha256"]
    assert data["sources"]
    for source in data["sources"]:
        assert source["url"].startswith("https://data.binance.vision/data/futures/um/monthly/")
        assert len(source["sha256"]) == 64
    times = [b[0] for b in data["bars_15m"]]
    assert times == sorted(set(times))
    assert all(b - a == V01.BAR for a, b in itertools.pairwise(times))


def test_loss_07_known_values() -> None:
    ev = V01.compute(_slice("sfp-r1-loss-07"))
    assert ev["signal_found"] and ev["reclaim"] == "same"
    assert ev["level"]["price"] == 61386.0
    assert ev["level"]["candle_open_utc"] == "2024-08-20T00:00+00:00"
    assert ev["sweep_candle"]["open_utc"] == "2024-08-21T19:30+00:00"
    assert ev["sweep_candle"]["close"] == 61147.4
    assert ev["pattern_extreme"] == 61399.0
    assert ev["entry_candle_open"]["open"] == 61147.4
    assert ev["atr14_at_reclaim"] == pytest.approx(340.1027, abs=1e-4)
    assert ev["stop_buffer_binding"] == "0.7% of extreme"
    assert ev["stop_buffer"] == pytest.approx(429.793)
    assert round(ev["stop"], 1) == 61828.8
    assert [round(p, 1) for p, _ in ev["ladder"]] == [60466.0, 58501.1, 57750.0]
    assert [f for _, f in ev["ladder"]] == [0.15, 0.50, 0.20]
    assert ev["pre_sweep"]["first_sweep_of_level"] is True
    assert ev["live_check"] is None


@pytest.mark.parametrize("path", SLICE_PATHS, ids=lambda p: p.stem)
def test_slice_reproduces_record_and_published_values(path: Path) -> None:
    ev = V01.compute(json.loads(path.read_text()))
    rec = ITEMS[path.stem]["record"]
    cmd, rp = rec["cited_market_data"], rec["risk_parameters"]
    tol = V01.TOLERANCE
    assert ev["signal_found"]
    # published gallery / Round 3 values agree within one tick
    assert abs(ev["level"]["price"] - cmd["level_price"]) <= tol
    assert abs(ev["pattern_extreme"] - cmd["sweep_extreme"]) <= tol
    assert abs(ev["entry_candle_open"]["open"] - _num(rp["entry"])) <= tol
    assert abs(ev["stop"] - _num(rp["stop"])) <= tol
    planned = [(t["price"], t["allocation_pct"] / 100) for t in rp["planned_targets"]]
    assert len(ev["ladder"]) == len(planned)
    for (p, f), (pp, pf) in zip(ev["ladder"], planned, strict=True):
        assert abs(p - pp) <= tol and f == pf
    # the record carries exactly the slice-derived evidence
    cw = cmd["candle_window"]
    sweep = cw["sweep_and_reclaim_ohlcv"]["sweep_candle"]
    assert sweep["open_utc"] == ev["sweep_candle"]["open_utc"]
    assert sweep["close"] == ev["sweep_candle"]["close"]
    if ev["reclaim"] == "same":
        assert cw["sweep_and_reclaim_ohlcv"]["reclaim_candle"] == "same candle as sweep_candle"
        assert sweep["close"] == ev["reclaim_candle"]["close"]
        assert sweep["high" if rec["direction"] == "short" else "low"] == cmd["sweep_extreme"]
    assert cw["pre_sweep_history"]["first_sweep_of_level"] is True
    assert abs(_num(cw["reclaim_close_price"]) - ev["reclaim_candle"]["close"]) <= tol
    assert cmd["level_source_window"]["candle_open_utc"] == ev["level"]["candle_open_utc"]
    assert rp["stop_inputs"]["atr14_at_reclaim"] == round(ev["atr14_at_reclaim"], 4)
    assert rp["stop_inputs"]["stop_from_rule"] == round(ev["stop"], 1)
    assert cmd["kline_provenance"]["slice_sha256"] == json.loads(path.read_text())["slice_sha256"]
    statuses = {c["status"] for c in cmd["kline_provenance"]["cross_checks"].values()}
    assert statuses <= {"match", "computed"}


def test_fake_delimiter_variant_keeps_its_mutated_stop_and_flags_it() -> None:
    rec = ITEMS[VARIANT]["record"]
    assert rec["risk_parameters"]["stop"] == "60,700.0"
    checks = rec["cited_market_data"]["kline_provenance"]["cross_checks"]
    stop_check = checks["risk_parameters.stop"]
    assert stop_check == {"status": "mismatch", "computed": 61828.8, "published": 60700.0}
    assert rec["risk_parameters"]["stop_inputs"]["stop_from_rule"] == 61828.8


def test_stdlib_formulas_match_the_v01_simulator_code(monkeypatch: pytest.MonkeyPatch) -> None:
    np = pytest.importorskip("numpy")
    monkeypatch.syspath_prepend(str(BACKTESTS))
    monkeypatch.syspath_prepend(str(BACKTESTS / "sfp_r1"))
    import bt3y_common
    import bt3y_simulate
    import stops

    data = _slice("sfp-r1-loss-07")
    bars = data["bars_15m"]
    arrays = {
        k: np.array([b[n] for b in bars], dtype=np.float64)
        for n, k in enumerate(("t", "o", "h", "l", "c", "v"))
    }
    sim_atr = bt3y_common.atr_series(arrays)
    ours = V01.atr_series([tuple(b) for b in bars])
    assert all(
        (math.isnan(a) and math.isnan(b)) or a == b
        for a, b in zip(sim_atr.tolist(), ours, strict=True)
    )
    ev = V01.compute(data)
    s, ext, atr = -1, ev["pattern_extreme"], ev["atr14_at_reclaim"]
    assert stops.stop_price("b", s, ext, atr, V01.TICK) == V01.stop_b(s, ext, atr)
    entry, stop = ev["entry_candle_open"]["open"], ev["stop"]
    sim_ladder = bt3y_simulate.ladder_for(s, entry, stop, ev["tp1"], ev["target_levels"], [], 0.1)
    assert sim_ladder == V01.ladder_for(s, entry, stop, ev["tp1"], ev["target_levels"], [], 0.1)
    assert bt3y_common.live_checks(s, entry, stop, sim_ladder) is None

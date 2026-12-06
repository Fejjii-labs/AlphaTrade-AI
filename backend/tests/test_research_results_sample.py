"""The guest demo's sample Results run: committed copy, shape, and candles that match it."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from app.services.day_review_sample import sample_candles
from app.services.research_results_sample import (
    SAMPLE_COINS,
    SAMPLE_RUN_FILE,
    render,
    sample_run,
)

REPO = Path(__file__).resolve().parents[2]


def test_committed_sample_run_is_current() -> None:
    committed = (REPO / SAMPLE_RUN_FILE).read_text(encoding="utf-8")
    assert committed == render(), (
        "Stale sample run: python -m app.services.research_results_sample --write"
    )


def test_sample_run_is_deterministic_and_shaped_like_a_lab_run() -> None:
    first, second = sample_run(), sample_run()
    assert first == second
    assert first["version"] == 1
    assert first["set"] == "sample"
    lists = first["lists"]
    assert lists["improved"] and lists["worsened"]
    for trade in lists["improved"]:
        assert trade["base"]["r"] < 0 < trade["delta"]
    for trade in lists["worsened"]:
        assert trade["delta"] < 0 < trade["base"]["r"]
    rows = first["breakdowns"]["coin"]
    assert [row["label"] for row in rows] == list(SAMPLE_COINS)
    assert sum(row["trades"] for row in rows) == first["trades"]


def test_every_sample_trade_sits_on_the_sample_candles_the_guest_route_serves() -> None:
    """The levels are drawn on the guest's synthetic candles, so they must be on them."""

    run = sample_run()
    for trade in run["lists"]["improved"] + run["lists"]["worsened"]:
        start = datetime.fromtimestamp(trade["entryTime"], tz=UTC)
        end = datetime.fromtimestamp(trade["base"]["exitTime"] + 300, tz=UTC)
        bars = sample_candles(trade["symbol"], "5m", start, end)
        assert bars, trade["id"]
        low = min(float(bar.low) for bar in bars)
        high = max(float(bar.high) for bar in bars)
        assert float(bars[0].open) == trade["entry"]
        for side in ("base", "cand"):
            for _time, _fraction, price, _kind in trade[side]["fills"]:
                assert low * 0.999 <= price <= high * 1.001, (trade["id"], side)


def test_sample_run_names_no_real_account_data() -> None:
    text = render()
    for marker in ("blofin", "user_id", "organization", "api_key"):
        assert marker not in text.lower()
    assert json.loads(text)["fingerprint"] == "sample"

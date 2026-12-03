"""1.618 extension of the Nested impulse for every Nested trade of a set (PREREG_exit_ideas_2026-12-03).

The trade sets do not store the impulse / anchor of a Nested signal. This re-runs the bot's own
``detect_nested`` on the same 256-bar trigger-chart window that ``signals.py`` used at each Nested
trade's signal time (same live staging parameters), checks that the newest event is the same
confirmed signal (same stage and stop), and applies the live ``nested_extension_target`` formula:
long = impulse high + 1.618 x (impulse high - anchor low); short = impulse low - 1.618 x
(anchor high - impulse low); rounded to the coin's tick. Writes ``<data>/trades/nested_ext.json``
(trade id -> price string, or null when the event cannot be reproduced), merged with any existing
entries. It reads the set through the manifest check and never edits the set or the manifest.

Usage (from backend/, so that ``app`` imports):
  PYTHONPATH=src .venv/bin/python ../research/lab/nested_ext.py --data <dir> --set dev
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import store  # noqa: E402
from signals import NESTED_PARAMS, TF, TICK, WINDOW, _round, load_bars  # noqa: E402

from app.schemas.common import TradeDirection  # noqa: E402
from app.schemas.nested_continuation import (  # noqa: E402
    BrainSetupState,
    NestedContinuationSpec,
    NestedParameters,
)
from app.services.automated_paper_loop import nested_extension_target  # noqa: E402
from app.strategy_brain.detector import detect_nested  # noqa: E402

OUT = "nested_ext.json"


def extension_for(trade: dict, bars: list, index: dict) -> tuple[str | None, str]:
    """(price string or None, status) for one Nested trade."""
    end = datetime.fromtimestamp(trade["signal_ms"] / 1000, tz=UTC)
    t = index.get(end)
    if t is None or t < WINDOW - 1:
        return None, "no_window"
    window = tuple(bars[t - WINDOW + 1 : t + 1])
    long = trade["sign"] > 0
    spec = NestedContinuationSpec(
        symbol=trade["symbol"], trigger_timeframe=TF[trade["tf"]],
        direction=TradeDirection.LONG if long else TradeDirection.SHORT,
        parameters=NestedParameters(**NESTED_PARAMS),
    )
    events = detect_nested(window, spec, evaluated_at=window[-1].interval_end)
    if not events:
        return None, "no_event"
    last = events[-1]
    if last.state is not BrainSetupState.CONFIRMED or last.confirmed_index != WINDOW - 1:
        return None, "not_confirmed"
    tick = TICK[trade["symbol"]]
    if last.stop is None or float(_round(last.stop, tick, up=not long)) != float(trade["stop"]) \
            or last.stage != trade.get("stage"):
        return None, "mismatch"
    ext = nested_extension_target(window, last, is_long=long)
    if ext is None:
        return None, "no_span"
    return str((ext / tick).quantize(Decimal(1), rounding=ROUND_HALF_UP) * tick), "ok"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", required=True)
    ap.add_argument("--set", required=True, choices=["dev", "holdout"], dest="set_name")
    a = ap.parse_args()
    config, _ = store.load_config(os.path.join(HERE, "config.json"))
    trades, set_sha = store.load_trade_set(a.data, a.set_name, config)
    path = os.path.join(a.data, "trades", OUT)
    out = json.load(open(path)) if os.path.exists(path) else {}
    cache: dict = {}
    status: dict = {}
    for tr in trades:
        if tr.get("family") != "nested" or tr.get("source") != "hist":
            continue
        key = (tr["symbol"], tr["tf"])
        if key not in cache:
            bars = load_bars(os.path.join(a.data, "klines"), tr["symbol"], TF[tr["tf"]])
            cache[key] = (bars, {b.interval_end: i for i, b in enumerate(bars)})
        price, st = extension_for(tr, *cache[key])
        out[tr["id"]] = price
        status[st] = status.get(st, 0) + 1
    with open(path, "w") as handle:
        json.dump(out, handle, sort_keys=True, indent=0)
    sha = hashlib.sha256(open(path, "rb").read()).hexdigest()
    print(f"{a.set_name} (set {set_sha[:12]}): {status}; {path} sha256 {sha[:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

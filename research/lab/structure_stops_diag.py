"""Diagnostic for PREREG_structure_stops.md (dev, Nested only): how often a structure level exists
when a target fills. Usage: python -I research/lab/structure_stops_diag.py <data>. Read-only."""
import sys, os, collections
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import numpy as np, replay, schema, store, run
from bt3y_common import TF_MIN, MIN
D = sys.argv[1]
cfg, _ = store.load_config(os.path.join(HERE, "config.json"))
trades, _ = store.load_trade_set(D, "dev", cfg)
trades = [t for t in trades if t["family"] == "nested"]
log = []
orig = replay.structure_level
def wrapped(mk, tf, c, sign, entry, entry_ms, ms, close, hits, prices):
    lvl = orig(mk, tf, c, sign, entry, entry_ms, ms, close, hits, prices)
    bars_since = (ms - entry_ms) / (TF_MIN[tf] * MIN)
    be = entry * (1 + sign * 0.0012)
    log.append((c["level"], c["tf"], hits, lvl is not None, lvl is not None and (lvl - be) * sign > 0, bars_since))
    return lvl
replay.structure_level = wrapped
markets = {}
for cid in ["stop-struct-swing-trade", "stop-struct-swing-htf", "stop-struct-range", "stop-struct-step-lock"]:
    c = schema.load_candidate(os.path.join(HERE, "candidates", f"{cid}.json"))
    log.clear()
    run.replay_all(trades, c, D, [3], markets)
    by = collections.defaultdict(lambda: [0, 0, 0, []])
    for lv, tf, h, ok, above, bs in log:
        b = by[h]; b[0] += 1; b[1] += ok; b[2] += above; b[3].append(bs)
    print(cid)
    for h in sorted(by):
        n, ok, above, bs = by[h]
        print(f"  after TP{h}: fills {n}, level found {ok}, tighter than BE {above}, median trigger candles since entry {np.median(bs):.1f}")

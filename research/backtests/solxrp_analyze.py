"""SOL/XRP backtest, step 3: tables in R from the live-exit replays (research only).

Reads <data_root>/out/sim_<family>_<SYMBOL>.npz/.json written by solxrp_simulate.py and prints
markdown tables. Live filters applied to the signals (see the report for sources):
- D-line 1h:          stop at least 1.5% of the entry away;
- Nested 1h, 30m:     stage N2 and later;
- Nested 15m:         stage N2 and later AND the 4h trend agrees (long above / short below the
                      EMA-50 of the 4h closes);
- SFP 1h:             bot detector, 0.3% minimum sweep.
One position per coin per strategy and chart: a signal that starts while the previous trade of
the same series is open is skipped. Net R is after BloFin fees, funding left out.
Years are the earlier reports' blocks: Nov 2023-Oct 2024, Nov 2024-Oct 2025, Nov 2025-Nov 2026.

Usage: python -I solxrp_analyze.py <data_root> [SYMBOL,...]
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np  # noqa: E402

YEARS = [("Nov23-Oct24", 1_698_796_800_000, 1_730_419_200_000),
         ("Nov24-Oct25", 1_730_419_200_000, 1_761_955_200_000),
         ("Nov25-Nov26", 1_761_955_200_000, 1_795_651_200_000)]
LO, HI = YEARS[0][1], YEARS[-1][2]
# (label, family, timeframe, min stage index, min stop %, needs 4h trend)
CONFIGS = [("D-line 1h", "dline", "1h", 0, 1.5, False),
           ("Nested 1h", "nested", "1h", 1, 0.0, False),
           ("Nested 30m", "nested", "30m", 1, 0.0, False),
           ("Nested 15m (4h trend)", "nested", "15m", 1, 0.0, True),
           ("SFP 1h", "sfp", "1h", 0, 0.0, False)]
STAGES = ["N1", "N2", "N3", "N4_PLUS"]


def series(root, family, symbol, tf, stage_min, stop_min, trend):
    base = os.path.join(root, "out", f"sim_{family}_{symbol}")
    if not os.path.exists(base + ".npz"):
        return None
    z, j = np.load(base + ".npz"), json.load(open(base + ".json"))
    rows = []
    for i, m in enumerate(j["meta"]):
        net = z["net"][i, 0]
        if m["tf"] != tf or np.isnan(net):
            continue
        if family == "nested" and (STAGES.index(m["stage"]) if m.get("stage") else 0) < stage_min:
            continue
        if z["stop_pct"][i, 0] < stop_min:
            continue
        if trend and m["trend"] != m["sign"]:
            continue
        rows.append((int(z["entry_ms"][i, 0]), int(z["exit_ms"][i, 0]), float(net), m["sign"]))
    rows.sort()
    taken, busy = [], 0
    for e, x, r, s in rows:
        if e < busy or not (LO <= e < HI):
            continue
        taken.append((e, x, r, s))
        busy = x
    return taken


def stats(taken):
    """Trades, win rate, avg R, total R, max drawdown (R), worst losing streak (by exit time)."""
    if not taken:
        return None
    seq = [r for _, _, r, _ in sorted(taken, key=lambda t: t[1])]
    cum = np.cumsum(seq)
    peak = np.maximum.accumulate(np.concatenate(([0.0], cum)))[1:]
    streak = worst = 0
    for r in seq:
        streak = streak + 1 if r <= 0 else 0
        worst = max(worst, streak)
    return {"n": len(seq), "win": 100 * sum(r > 0 for r in seq) / len(seq), "avg": float(np.mean(seq)),
            "se": float(np.std(seq, ddof=1) / np.sqrt(len(seq))) if len(seq) > 1 else 0.0,
            "tot": float(cum[-1]), "dd": float((peak - cum).max()), "streak": worst}


def fmt(s):
    if s is None:
        return "| 0 | - | - | - | - | - |"
    return (f"| {s['n']} | {s['win']:.0f}% | {s['avg']:+.3f} (±{s['se']:.2f}) | {s['tot']:+.1f} | "
            f"-{s['dd']:.1f} | {s['streak']} |")


def main() -> None:
    root = sys.argv[1]
    coins = (sys.argv[2] if len(sys.argv) > 2 else "SOLUSDT,XRPUSDT,BTCUSDT,ETHUSDT,ZECUSDT").split(",")
    out = {}
    for label, family, tf, stage, stop, trend in CONFIGS:
        print(f"\n### {label}\n")
        print("| Coin | Trades | Win rate | Avg R (± 1 std error) | Total R | Max drawdown (R) | Worst losing streak |")
        print("|---|---|---|---|---|---|---|")
        per_coin = {}
        for c in coins:
            t = series(root, family, c, tf, stage, stop, trend)
            per_coin[c] = t
            print(f"| {c[:-4]} {fmt(stats(t))}")
            out[f"{label}|{c}"] = stats(t)
        print("\n| Coin | " + " | ".join(f"{y[0]} trades / total R / avg R" for y in YEARS) + " |")
        print("|---|" + "---|" * len(YEARS))
        for c in coins:
            t = per_coin[c]
            cells = []
            for _, lo, hi in YEARS:
                s = stats([x for x in (t or []) if lo <= x[0] < hi])
                cells.append("0 / - / -" if s is None else f"{s['n']} / {s['tot']:+.1f} / {s['avg']:+.2f}")
            print(f"| {c[:-4]} | " + " | ".join(cells) + " |")
    json.dump(out, open(os.path.join(root, "out", "solxrp_summary.json"), "w"), indent=1)


if __name__ == "__main__":
    main()

"""Nested fresh check (2020-2023), step 3: the pre-registered tables and pass rule.

Usage: python -I nfc_analyze.py <data_root>     (reads out/nfc_<SYMBOL>.npz/.json; prints markdown)

Rules fixed in docs/strategies/nested_fresh_check_2026-12-02.md:
- net R includes fees and estimated funding; trades = N2+ signals, one position per coin
  (greedy in entry order, set fixed from the 0 bps run and reused at 3 and 5 bps);
- the 4h-trend filter drops signals against the trend (or with unknown trend) BEFORE the
  one-position rule;
- pass at 3 bps: mean >= +0.10R and mean - 1.96*SE > 0, n >= 100, positive net R in >= 3 of the
  4 periods 2020, 2021, 2022, 2023 (Jan-Oct); an empty period does not count.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

import numpy as np

PRIMARY, SENS = "B|0.75|0|5|first", "B|0.75|1|5|struct"
VARIANTS = [
    ("a", "15m", True, ["ETHUSDT", "ZECUSDT"]),
    ("b", "15m", False, ["BTCUSDT", "ETHUSDT", "ZECUSDT"]),
    ("c", "30m", False, ["BTCUSDT", "ETHUSDT", "ZECUSDT"]),
    ("d", "30m", True, ["BTCUSDT", "ETHUSDT", "ZECUSDT"]),
    ("e", "1h", False, ["BTCUSDT", "ETHUSDT", "ZECUSDT"]),
]
YEARS = (2020, 2021, 2022, 2023)


def year_of(ms: int) -> int:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).year


def load(root: str, coins):
    data = {}
    for c in coins:
        z = np.load(os.path.join(root, "out", f"nfc_{c}.npz"))
        meta = json.load(open(os.path.join(root, "out", f"nfc_{c}.json")))
        data[c] = (z["net"] + z["fund"], z["exit_ms"], z["entry_ms"], meta["keys"], meta["meta"])
    return data


def select(data, tf, filt, coins, exit_key):
    """Trades taken: (coin, row, entry_ms, exit_ms at 0 bps)."""
    cands = []
    for c in coins:
        net, ex, en, keys, meta = data[c]
        k0 = keys.index(f"{exit_key}|slip0")
        for i, m in enumerate(meta):
            if m["tf"] != tf or np.isnan(net[i, k0]):
                continue
            if filt and m["trend"] != m["sign"]:
                continue
            cands.append((int(en[i, k0]), c, i, int(ex[i, k0])))
    cands.sort()
    busy, out = {}, []
    for t, c, i, x in cands:
        if t < busy.get(c, 0):
            continue
        busy[c] = x
        out.append((c, i, t, x))
    return out


def values(data, trades, exit_key, slip):
    out = []
    for c, i, t, x in trades:
        net, ex, _, keys, _ = data[c]
        k = keys.index(f"{exit_key}|slip{slip}")
        v = net[i, k]
        out.append((c, t, int(ex[i, k]) if not np.isnan(v) else x, v))
    return [o for o in out if not np.isnan(o[3])]


def stats(vals):
    r = np.array([v[3] for v in vals])
    n = len(r)
    if n == 0:
        return {"n": 0, "win": 0, "net": 0, "mean": 0, "lo": 0, "hi": 0, "dd": 0}
    mean = float(r.mean())
    se = float(r.std(ddof=1) / np.sqrt(n)) if n > 1 else float("nan")
    cum = np.cumsum([v[3] for v in sorted(vals, key=lambda v: v[2])])
    dd = float((np.maximum.accumulate(np.concatenate(([0.0], cum)))[1:] - cum).max())
    return {"n": n, "win": float((r > 0).mean()), "net": float(r.sum()), "mean": mean,
            "lo": mean - 1.96 * se, "hi": mean + 1.96 * se, "dd": dd}


def row(label, s):
    if s["n"] == 0:
        return f"| {label} | 0 | | | | | |"
    return (f"| {label} | {s['n']} | {s['win'] * 100:.0f}% | {s['net']:+.1f} | {s['mean']:+.3f} | "
            f"{s['lo']:+.3f} to {s['hi']:+.3f} | {s['dd']:.1f} |")


HEAD = "| | Trades | Win rate | Net R | R / trade | 95% interval | Max DD (R) |\n|---|---|---|---|---|---|---|"


def main() -> None:
    root = sys.argv[1]
    data = load(root, ["BTCUSDT", "ETHUSDT", "ZECUSDT"])
    verdicts = {}
    print("### Per variant, primary exits (`B|0.75|0|5|first`), at 0, 3 and 5 bps\n")
    print(HEAD)
    details = {}
    for vid, tf, filt, coins in VARIANTS:
        trades = select(data, tf, filt, coins, PRIMARY)
        details[vid] = trades
        name = f"({vid}) {tf}{' +4h trend' if filt else ''}, {'+'.join(c[:3] for c in coins)}"
        for slip in (0, 3, 5):
            s = stats(values(data, trades, PRIMARY, slip))
            print(row(f"{name} @ {slip} bps", s))
            if slip == 3:
                v3 = values(data, trades, PRIMARY, 3)
                per_year = {y: sum(v[3] for v in v3 if year_of(v[1]) == y) for y in YEARS}
                npos = sum(1 for y in YEARS if any(year_of(v[1]) == y for v in v3) and per_year[y] > 0)
                ok = (s["n"] >= 100 and s["mean"] >= 0.10 and s["lo"] > 0 and npos >= 3)
                verdicts[vid] = (ok, s, npos, per_year)
    print("\n### Pass rule at 3 bps\n")
    print("| Variant | R / trade >= +0.10 | Interval above 0 | Trades >= 100 | Positive periods (of 4) | Verdict |\n|---|---|---|---|---|---|")
    for vid, (ok, s, npos, _) in verdicts.items():
        print(f"| ({vid}) | {'yes' if s['mean'] >= 0.10 else 'no'} ({s['mean']:+.3f}) | "
              f"{'yes' if s['lo'] > 0 else 'no'} ({s['lo']:+.3f}) | {'yes' if s['n'] >= 100 else 'no'} ({s['n']}) | "
              f"{npos} | **{'PASS' if ok else 'FAIL'}** |")
    print("\n### Per calendar period at 3 bps (trades, net R, R / trade)\n")
    print("| Variant | 2020 | 2021 | 2022 | 2023 (Jan-Oct) |\n|---|---|---|---|---|")
    for vid, tf, filt, coins in VARIANTS:
        v3 = values(data, details[vid], PRIMARY, 3)
        cells = []
        for y in YEARS:
            s = stats([v for v in v3 if year_of(v[1]) == y])
            cells.append(f"{s['n']}, {s['net']:+.1f}, {s['mean']:+.3f}" if s["n"] else "0")
        print(f"| ({vid}) | " + " | ".join(cells) + " |")
    print("\n### Per coin at 3 bps\n")
    print(HEAD)
    for vid, tf, filt, coins in VARIANTS:
        v3 = values(data, details[vid], PRIMARY, 3)
        for c in coins:
            print(row(f"({vid}) {c[:3]}", stats([v for v in v3 if v[0] == c])))
    print("\n### Descriptive sensitivity: break-even on, measured-move targets (`B|0.75|1|5|struct`), 3 bps\n")
    print(HEAD)
    for vid, tf, filt, coins in VARIANTS:
        trades = select(data, tf, filt, coins, SENS)
        print(row(f"({vid}) {tf}{' +4h' if filt else ''}", stats(values(data, trades, SENS, 3))))
    print("\n### Context: signal counts (N2+, live checks passed, before one-position rule)\n")
    for c in data:
        meta = data[c][4]
        print(f"- {c}: " + ", ".join(f"{tf} {sum(1 for m in meta if m['tf'] == tf)}" for tf in ("15m", "30m", "1h")))


if __name__ == "__main__":
    main()

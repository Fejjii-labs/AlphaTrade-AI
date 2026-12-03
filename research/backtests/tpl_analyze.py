"""Take-profit level check, step 3: tables, paired bootstrap, pass rule, diagnostics (markdown).

Plan: docs/strategies/tp_levels_check_2026-12-03.md. Reads out/tpl_<cell>_<SYMBOL>.json written by
``tpl_variants.py`` and prints markdown. Headline R = net of fees and slippage (no funding).

Usage: python -I tpl_analyze.py <folder with the tpl_*.json files> > results.md
"""

from __future__ import annotations

import glob
import json
import os
import sys
from datetime import UTC, datetime

import numpy as np

CELLS = ["nested_1h", "nested_30m", "nested_15m_trend", "dline_1h"]
NAMES = {"nested_1h": "Nested 1h", "nested_30m": "Nested 30m", "nested_15m_trend": "Nested 15m + 4h trend",
         "dline_1h": "D-line 1h"}
LV = ["L1", "L2", "L3", "L4"]
ALLV = ["V0", *LV, "S1"]
FRESH_END = int(datetime(2023, 11, 1, tzinfo=UTC).timestamp() * 1000)
EDGES = {  # period -> [(label, start, end)]
    "fresh": [(str(y), datetime(y, 1, 1, tzinfo=UTC), datetime(y + 1, 1, 1, tzinfo=UTC)) for y in range(2020, 2024)],
    "seen": [("Nov23-Oct24", datetime(2023, 11, 1, tzinfo=UTC), datetime(2024, 11, 1, tzinfo=UTC)),
             ("Nov24-Oct25", datetime(2024, 11, 1, tzinfo=UTC), datetime(2025, 11, 1, tzinfo=UTC)),
             ("Nov25-Nov26", datetime(2025, 11, 1, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC))],
}
rng_seed = 1


def ms(d: datetime) -> int:
    return int(d.timestamp() * 1000)


def load(folder: str) -> dict[str, list[dict]]:
    out = {c: [] for c in CELLS}
    for path in sorted(glob.glob(os.path.join(folder, "tpl_*.json"))):
        for t in json.load(open(path))["trades"]:
            out[t["cell"]].append(t)
    return out


def split(trades: list[dict], period: str) -> list[dict]:
    return [t for t in trades if (t["entry_ms"] < FRESH_END) == (period == "fresh")]


def arr(trades, v, slip=3):
    return np.array([t["res"].get(f"{v}|{slip:g}", {}).get("net_r", np.nan) for t in trades])


def usable(trades, vs=ALLV, slip=3):
    """Trades with a V0 result at this slip level (all variants share the trade set)."""
    return [t for t in trades if all(f"{v}|{slip:g}" in t["res"] for v in vs)]


def maxdd(trades, v, slip=3):
    rows = sorted((t["res"][f"{v}|{slip:g}"]["exit_ms"], t["res"][f"{v}|{slip:g}"]["net_r"]) for t in trades)
    cum = np.cumsum([r for _, r in rows]) if rows else np.array([0.0])
    return float((np.maximum.accumulate(np.maximum(cum, 0)) - cum).max()) if len(cum) else 0.0


def ci(x):
    if len(x) < 2:
        return float("nan"), float("nan")
    se = x.std(ddof=1) / np.sqrt(len(x))
    return x.mean() - 1.96 * se, x.mean() + 1.96 * se


def boot(d, n=10_000):
    if len(d) < 2:
        return float("nan"), float("nan")
    rng = np.random.default_rng(rng_seed)
    means = d[rng.integers(0, len(d), (n, len(d)))].mean(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def f(x, p=3, sign=False):
    return "n/a" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x:+.{p}f}" if sign else f"{x:.{p}f}"


def blocks(trades, period):
    out = []
    for label, a, b in EDGES[period]:
        out.append((label, [t for t in trades if ms(a) <= t["entry_ms"] < ms(b)]))
    return out


def verdict(trades, v, period):
    """Pass rule 1.6: delta >= +0.05R, bootstrap lower bound > 0, mean delta > 0 in >= 3 of 4 blocks."""
    d = arr(trades, v) - arr(trades, "V0")
    lo, hi = boot(d)
    pos = 0
    for _, bt in blocks(trades, period):
        if len(bt) >= 10 and (arr(bt, v) - arr(bt, "V0")).mean() > 0:
            pos += 1
    ok = d.mean() >= 0.05 and lo > 0 and pos >= 3
    return ok, d.mean(), lo, hi, pos


def table_cell(title, trades, period, out):
    trades = usable(trades)
    out.append(f"\n**{title}** ({len(trades)} trades)\n")
    out.append("| Variant | R / trade | 95% interval | Win rate | TP1 hit | Max DD (R) | Δ vs V0 | 95% paired interval | Blocks Δ>0 |")
    out.append("|---|---|---|---|---|---|---|---|---|")
    for v in ALLV:
        x = arr(trades, v)
        lo, hi = ci(x)
        win = (x > 0).mean()
        hit = np.mean([t["res"][f"{v}|3"]["hits"] >= 1 for t in trades])
        if v == "V0":
            out.append(f"| V0 | {f(x.mean(), 3, True)} | {f(lo, 2, True)} to {f(hi, 2, True)} | {win:.0%} | {hit:.0%} | {maxdd(trades, v):.1f} | | | |")
            continue
        d = x - arr(trades, "V0")
        blo, bhi = boot(d)
        pos = sum(1 for _, bt in blocks(trades, period) if len(bt) >= 10 and (arr(bt, v) - arr(bt, "V0")).mean() > 0)
        out.append(f"| {v} | {f(x.mean(), 3, True)} | {f(lo, 2, True)} to {f(hi, 2, True)} | {win:.0%} | {hit:.0%} | "
                   f"{maxdd(trades, v):.1f} | {f(d.mean(), 3, True)} | {f(blo, 3, True)} to {f(bhi, 3, True)} | {pos}/{len(EDGES[period])} |")


def slips_table(trades_by_cell, period, out):
    out.append("\n| Cell | Slippage | " + " | ".join(f"{v} R/trade" for v in ALLV) + " | " + " | ".join(f"Δ{v}" for v in LV) + " |")
    out.append("|---|---|" + "---|" * (len(ALLV) + len(LV)))
    for c in CELLS:
        for s in (0, 3, 5):
            tr = usable(split(trades_by_cell[c], period), slip=s)
            if not tr:
                continue
            m = {v: arr(tr, v, s) for v in ALLV}
            out.append(f"| {NAMES[c]} ({len(tr)}) | {s} bps | " + " | ".join(f(m[v].mean(), 3, True) for v in ALLV) + " | "
                       + " | ".join(f((m[v] - m["V0"]).mean(), 3, True) for v in LV) + " |")


def coin_table(trades, out):
    out.append("\n| Cell | Coin | Trades | " + " | ".join(ALLV) + " |")
    out.append("|---|---|---|" + "---|" * len(ALLV))
    for c in CELLS:
        tr = usable(trades[c])
        for sym in sorted({t["symbol"] for t in tr}):
            st = [t for t in tr if t["symbol"] == sym]
            out.append(f"| {NAMES[c]} | {sym[:-4]} | {len(st)} | " + " | ".join(f(arr(st, v).mean(), 3, True) for v in ALLV) + " |")


def year_table(trades, period, out):
    labels = [b[0] for b in EDGES[period]]
    out.append("\n| Cell | Variant | " + " | ".join(f"{l}: n, V0 R, Δ" for l in labels) + " |")
    out.append("|---|---|" + "---|" * len(labels))
    for c in CELLS:
        tr = usable(trades[c])
        if not tr:
            continue
        for v in LV + ["S1"]:
            cells = []
            for _, bt in blocks(tr, period):
                if not bt:
                    cells.append("0")
                    continue
                cells.append(f"{len(bt)}, {f(arr(bt, 'V0').mean(), 2, True)}, {f((arr(bt, v) - arr(bt, 'V0')).mean(), 3, True)}")
            out.append(f"| {NAMES[c]} | {v} | " + " | ".join(cells) + " |")


def passrule(trades_by_cell, period, out):
    out.append("\n| Cell | Variant | Δ R/trade | 95% paired interval | Δ ≥ +0.05 | Interval > 0 | Blocks Δ>0 (of 4) | Verdict |")
    out.append("|---|---|---|---|---|---|---|---|")
    pool = [t for c in CELLS for t in usable(split(trades_by_cell[c], period))]
    sets = [(NAMES[c], usable(split(trades_by_cell[c], period))) for c in CELLS] + [("All four cells pooled", pool)]
    winners = {}
    for name, tr in sets:
        if not tr:
            continue
        for v in LV:
            ok, m, lo, hi, pos = verdict(tr, v, period)
            out.append(f"| {name} ({len(tr)}) | {v} | {f(m, 3, True)} | {f(lo, 3, True)} to {f(hi, 3, True)} | "
                       f"{'yes' if m >= 0.05 else 'no'} | {'yes' if lo > 0 else 'no'} | {pos} | **{'PASS' if ok else 'fail'}** |")
            if ok:
                winners.setdefault(name, []).append((m, v))
    return winners


def pct(x, q):
    return float(np.percentile(x, q)) if len(x) else float("nan")


def diagnostics(trades_by_cell, period, out):
    out.append("\n**MFE (R) before the V0 trade ends, distribution; and the share reaching each level first**\n")
    out.append("| Cell | Group | n | p10 | p25 | median | p75 | p90 | mean | ≥0.25R | ≥0.5R | ≥0.75R | ≥1R |")
    out.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for c in CELLS:
        tr = usable(split(trades_by_cell[c], period), ["V0"])
        for name, grp in (("all", tr), ("losers (V0 net R < 0)", [t for t in tr if t["res"]["V0|3"]["net_r"] < 0]),
                          ("winners", [t for t in tr if t["res"]["V0|3"]["net_r"] >= 0])):
            x = np.array([t["mfe_life"] for t in grp])
            if not len(x):
                continue
            out.append(f"| {NAMES[c]} | {name} | {len(x)} | " + " | ".join(f(pct(x, q), 2) for q in (10, 25, 50, 75, 90)) + f" | {x.mean():.2f} | "
                       + " | ".join(f"{(x >= th).mean():.0%}" for th in (0.25, 0.5, 0.75, 1.0)) + " |")
    out.append("\n**Nearest opposing swing level, in R from entry (all trades; nearest level at any distance)**\n")
    out.append("| Cell | Chart | n | none found | p25 | median | p75 | in 0.4R-1.5R | below 0.4R | above 1.5R |")
    out.append("|---|---|---|---|---|---|---|---|---|---|")
    for c in CELLS:
        tr = usable(split(trades_by_cell[c], period), ["V0"])
        for key, nm in (("own", "trigger chart"), ("h1", "1h"), ("h4", "4h")):
            d = [t["dist_r"][key] for t in tr]
            have = np.array([x for x in d if x is not None])
            if not d:
                continue
            out.append(f"| {NAMES[c]} | {nm} | {len(d)} | {(len(d) - len(have)) / len(d):.0%} | "
                       + " | ".join(f(pct(have, q), 2) for q in (25, 50, 75))
                       + f" | {np.mean([x is not None and 0.4 <= x <= 1.5 for x in d]):.0%}"
                       + f" | {np.mean([x is not None and x < 0.4 for x in d]):.0%}"
                       + f" | {np.mean([x is not None and x > 1.5 for x in d]):.0%} |")
    out.append("\n**Does price reach the nearest in-band level before the original stop? (trigger chart; and 1h+4h pooled) versus a 0.75R target on the same trades**\n")
    out.append("| Cell | Rule | trades with an in-band level | reached before stop | reached 0.75R before stop (same trades) | mean level distance (R) |")
    out.append("|---|---|---|---|---|---|")
    for c in CELLS:
        tr = usable(split(trades_by_cell[c], period), ["V0"])
        for name, keys in (("L1: trigger chart", ("own",)), ("L2: 1h/4h", ("h1", "h4"))):
            sel, dist = [], []
            for t in tr:
                ds = [t["dist_r"][k] for k in keys if t["dist_r"][k] is not None]
                if ds and 0.4 <= min(ds) <= 1.5:
                    sel.append(t)
                    dist.append(min(ds))
            if sel:
                out.append(f"| {NAMES[c]} | {name} | {len(sel)} ({len(sel) / len(tr):.0%}) | "
                           f"{np.mean([t['mfe_stop'] >= d for t, d in zip(sel, dist, strict=True)]):.0%} | "
                           f"{np.mean([t['mfe_stop'] >= 0.75 for t in sel]):.0%} | {np.mean(dist):.2f} |")
    out.append("\n**What each variant changes (3 bps)**\n")
    out.append("| Cell | Variant | trades with TP1 moved | trades with TP2 moved | mean TP1 (R) | mean TP2 (R) | fell back to V0 (live check) |")
    out.append("|---|---|---|---|---|---|---|")
    for c in CELLS:
        tr = usable(split(trades_by_cell[c], period), ["V0"])
        if not tr:
            continue
        for v in ["V0", *LV]:
            tp1 = np.array([t["tp_r"][v][0] for t in tr])
            tp2 = np.array([t["tp_r"][v][1] for t in tr])
            m1 = np.mean([abs(t["tp_r"][v][0] - t["tp_r"]["V0"][0]) > 1e-9 for t in tr])
            m2 = np.mean([abs(t["tp_r"][v][1] - t["tp_r"]["V0"][1]) > 1e-9 for t in tr])
            fb = sum(v in t["fell_back"] for t in tr)
            out.append(f"| {NAMES[c]} | {v} | {m1:.0%} | {m2:.0%} | {tp1.mean():.2f} | {tp2.mean():.2f} | {fb} |")


def main() -> None:
    trades = load(sys.argv[1])
    out: list[str] = []
    for period, head in (("fresh", "Fresh data, 2020-01 to 2023-10 (BTC, ETH, ZEC): the test"),
                         ("seen", "Seen data, 2023-11 to 2026-11 (BTC, ETH, ZEC, TAO, HYPE): describe only")):
        out.append(f"\n# {head}\n")
        out.append("## Per-variant tables at 3 bps\n")
        for c in CELLS:
            tr = split(trades[c], period)
            if tr:
                table_cell(NAMES[c], tr, period, out)
        out.append("\n## Slippage 0, 3 and 5 bps (R per trade; Δ = L variant minus V0)\n")
        slips_table(trades, period, out)
        out.append("\n## Per coin at 3 bps (R per trade)\n")
        coin_table({c: split(trades[c], period) for c in CELLS}, out)
        out.append("\n## Per block at 3 bps (trades, V0 R/trade, mean paired Δ)\n")
        year_table({c: split(trades[c], period) for c in CELLS}, period, out)
        out.append("\n## Pass rule (Δ ≥ +0.05R, paired interval above 0, Δ>0 in ≥3 of 4 blocks)\n")
        w = passrule(trades, period, out)
        out.append(f"\nPassing: {w if w else 'none'}" + ("" if period == "fresh" else "  (describe only: not used to accept or reject)"))
        out.append("\n## Diagnostics\n")
        diagnostics(trades, period, out)
    print("\n".join(out))


if __name__ == "__main__":
    main()

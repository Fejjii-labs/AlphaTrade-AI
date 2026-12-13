"""Full-window backtest, step 3: tables and ranking (research only).

Reads <data>/out/fw_sim_<SYMBOL>.json (fw_simulate.py). Live filters, as in solxrp_analyze.py:
- D-line (1h, and the same rule on 30m and 15m): stop at least 1.5% of the entry away;
- Nested 1h, 30m: stage N2 and later; Nested 15m: N2 and later AND the 4h trend agrees;
- SFP 1h: the bot detector with a 0.3% minimum sweep.
One position per coin per strategy and chart (a signal that starts while the previous trade of
the same series is open is skipped). R per trade = net R at 3 bps slippage per side plus the
funding estimate, after BloFin taker fees. Entries from 1 Jan 2020 (or the coin's first data)
to the end of the data.

Verdicts (the 7 Dec rule, years adapted to calendar years): keep = at least +0.10R per trade,
at least 40 trades, positive in at least half of its calendar years with trades; weak = below
+0.02R per trade; watch = the rest. Luck check as coins_rank.py: zero-mean resampling of each
row's own trades (year labels kept), 2000 times.

``--verify``: reads fw_sim_<SYMBOL>_legacy.json, uses net R at 0 bps without funding and the
7/8 Dec window and yearly blocks, and prints the ranking rows to compare with that report.

Usage: python -I fw_analyze.py <data> <SYM,...> [--csv out.csv] [--verify]
"""

from __future__ import annotations

import csv
import json
import math
import os
import sys
from datetime import UTC, datetime

import numpy as np

CONFIGS = [("D-line 1h", "dline", "1h", 0, 1.5, False),
           ("D-line 30m", "dline", "30m", 0, 1.5, False),
           ("D-line 15m", "dline", "15m", 0, 1.5, False),
           ("Nested 1h", "nested", "1h", 1, 0.0, False),
           ("Nested 30m", "nested", "30m", 1, 0.0, False),
           ("Nested 15m (4h trend)", "nested", "15m", 1, 0.0, True),
           ("SFP 1h", "sfp", "1h", 0, 0.0, False)]
STAGES = ["N1", "N2", "N3", "N4_PLUS"]


def ms(y, m=1, d=1):
    return int(datetime(y, m, d, tzinfo=UTC).timestamp() * 1000)


YEARS = [(str(y), ms(y), ms(y + 1)) for y in range(2020, 2027)]
VERIFY_YEARS = [("Nov23-Oct24", 1_698_796_800_000, 1_730_419_200_000),
                ("Nov24-Oct25", 1_730_419_200_000, 1_761_955_200_000),
                ("Nov25-Nov26", 1_761_955_200_000, 1_795_651_200_000)]
REPS = 2000


def series(recs, family, tf, stage_min, stop_min, trend, verify):
    rows = []
    for r in recs:
        if r["family"] != family or r["tf"] != tf:
            continue
        if family == "nested" and (STAGES.index(r["stage"]) if r.get("stage") else 0) < stage_min:
            continue
        if r["stop_pct"] < stop_min or (trend and r["trend"] != r["sign"]):
            continue
        rows.append(r)
    rows.sort(key=lambda r: r["entry_ms"])
    lo, hi = (VERIFY_YEARS[0][1], VERIFY_YEARS[-1][2]) if verify else (YEARS[0][1], YEARS[-1][2])
    taken, busy = [], 0
    for r in rows:
        x = r["exit0"] if verify else r["exit3"]
        if r["entry_ms"] < busy or not lo <= r["entry_ms"] < hi:
            continue
        r = dict(r, R=r["net0"] if verify else r["net3"] + r["fund"], X=x,
                 M=(r["m_net3"] + r["m_fund"]) if "m_net3" in r else None)
        taken.append(r)
        busy = x
    return taken


def stats(t, years):
    if not t:
        return None
    seq = [r["R"] for r in sorted(t, key=lambda r: r["X"])]
    cum = np.cumsum(seq)
    peak = np.maximum.accumulate(np.concatenate(([0.0], cum)))[1:]
    rr = np.array([r["R"] for r in t])
    yr = [sum(r["R"] for r in t if lo <= r["entry_ms"] < hi) for _, lo, hi in years]
    ny = [sum(1 for r in t if lo <= r["entry_ms"] < hi) for _, lo, hi in years]
    return {"n": len(t), "win": float((rr > 0).mean() * 100), "avg": float(rr.mean()),
            "se": float(rr.std(ddof=1) / math.sqrt(len(t))) if len(t) > 1 else 0.0,
            "tot": float(rr.sum()), "dd": float((peak - cum).max()), "years": yr, "ny": ny,
            "long": float(sum(r["R"] for r in t if r["sign"] > 0)),
            "short": float(sum(r["R"] for r in t if r["sign"] < 0)),
            "gross": float(sum(r["gross0"] for r in t)),
            "fees": float(sum(r["gross0"] - r["net0"] for r in t)),
            "pos_years": sum(1 for y, k in zip(yr, ny) if k and y > 0), "years_traded": sum(1 for k in ny if k)}


def verdict(avg, n, pos, traded):
    if avg >= 0.10 and n >= 40 and pos >= math.ceil(traded / 2):
        return "keep"
    return "weak" if avg < 0.02 else "watch"


def load(data, coin, verify):
    path = os.path.join(data, "out", f"fw_sim_{coin}{'_legacy' if verify else ''}.json")
    return json.load(open(path)) if os.path.exists(path) else None


def ci(diff):
    d = np.array(diff)
    if len(d) < 2:
        return float(d.mean()) if len(d) else 0.0, 0.0
    return float(d.mean()), float(1.96 * d.std(ddof=1) / math.sqrt(len(d)))


def main() -> None:
    data, coins = sys.argv[1], sys.argv[2].split(",")
    verify = "--verify" in sys.argv
    csv_path = sys.argv[sys.argv.index("--csv") + 1] if "--csv" in sys.argv else None
    years = VERIFY_YEARS if verify else YEARS
    rng = np.random.default_rng(20261213)
    rows, trades_all = [], []
    for coin in coins:
        recs = load(data, coin, verify)
        if recs is None:
            print(f"(no replay for {coin})")
            continue
        for label, family, tf, stage, stop, trend in CONFIGS:
            t = series(recs, family, tf, stage, stop, trend, verify)
            if not t:
                continue
            s = stats(t, years)
            r = np.array([x["R"] for x in t])
            yi = np.array([next(i for i, (_, lo, hi) in enumerate(years) if lo <= x["entry_ms"] < hi) for x in t])
            z, keep_null = r - r.mean(), 0
            for _ in range(REPS):
                k = rng.integers(0, len(z), len(z))
                zz, yy = z[k], yi[k]
                p = sum(1 for i in range(len(years)) if (yy == i).any() and zz[yy == i].sum() > 0)
                keep_null += verdict(zz.mean(), len(zz), p, len(set(yy.tolist()))) == "keep"
            m = [x["M"] for x in t if x["M"] is not None]
            rows.append({"coin": coin[:-4], "label": label, "family": family, "tf": tf, **s,
                         "v": verdict(s["avg"], s["n"], s["pos_years"], s["years_traded"]),
                         "p_keep_null": keep_null / REPS,
                         "m_tot": float(sum(m)), "m_win": float(np.mean([v > 0 for v in m]) * 100) if m else 0.0,
                         "m_diff": ci([x["R"] - x["M"] for x in t if x["M"] is not None])})
            for x in t:
                trades_all.append({**x, "coin": coin[:-4], "label": label})
    rows.sort(key=lambda x: -x["tot"])
    ycols = [y[0] for y in years]

    def table(sel, title, rank=True):
        print(f"\n### {title}\n")
        print(("| Rank " if rank else "") + "| Coin | Strategy | Trades | Win | Net R | R/trade (±1 SE) | "
              + " | ".join(ycols) + " | Long | Short | Gross R | Max DD | Verdict |")
        print(("|---" if rank else "") + "|---|---|---|---|---|---|" + "---|" * len(ycols) + "---|---|---|---|---|")
        for i, x in sel:
            cells = [f"{v:+.1f}" if k else "-" for v, k in zip(x["years"], x["ny"])]
            print((f"| {i} " if rank else "") + f"| {x['coin']} | {x['label']} | {x['n']} | {x['win']:.0f}% | "
                  f"{x['tot']:+.1f} | {x['avg']:+.3f} (±{x['se']:.2f}) | " + " | ".join(cells)
                  + f" | {x['long']:+.1f} | {x['short']:+.1f} | {x['gross']:+.1f} | -{x['dd']:.1f} | {x['v']} |")

    ranked = list(enumerate(rows, 1))
    table([p for p in ranked if p[1]["coin"] in ("BTC", "ETH")], "BTC and ETH (rank in the full table)")
    table(ranked, "Full ranking, best to worst")
    n = len(rows)
    zs = np.array([x["avg"] / x["se"] if x["se"] > 0 else 0.0 for x in rows])
    print(f"\nRows: {n}. Positive: {sum(x['tot'] > 0 for x in rows)} (luck alone: about {n * 0.5:.0f}). "
          f"At least 1 SE above zero: {(zs >= 1).sum()} (luck alone: about {n * 0.159:.0f}). "
          f"At least 2 SE above zero: {(zs >= 2).sum()} (luck alone: about {n * 0.023:.1f}). "
          f"'keep': {sum(x['v'] == 'keep' for x in rows)} (luck alone, measured: about "
          f"{sum(x['p_keep_null'] for x in rows):.1f}).")
    print(f"Net R over all rows: {sum(x['tot'] for x in rows):+.1f} on {sum(x['n'] for x in rows)} trades; "
          f"gross before fees and slippage {sum(x['gross'] for x in rows):+.1f}; fees {sum(x['fees'] for x in rows):.1f}.")
    if verify:
        return
    print(f"Costs over all taken trades: fees {sum(x['gross0'] - x['net0'] for x in trades_all):.1f}R, "
          f"3 bps slippage {sum(x['net0'] - x['net3'] for x in trades_all):.1f}R, "
          f"funding {-sum(x['fund'] for x in trades_all):+.1f}R (a cost when positive).")

    def group(title, key, order=None):
        g = {}
        for x in trades_all:
            g.setdefault(key(x), []).append(x)
        print(f"\n### {title}\n")
        print("| Group | Trades | Win | Net R | R/trade | Gross R | Fees R | Long R | Short R |")
        print("|---|---|---|---|---|---|---|---|---|")
        for k in (order or sorted(g, key=lambda k: sum(x['R'] for x in g[k]))):
            v = g.get(k, [])
            if not v:
                continue
            rr = np.array([x["R"] for x in v])
            print(f"| {k} | {len(v)} | {(rr > 0).mean() * 100:.0f}% | {rr.sum():+.1f} | {rr.mean():+.3f} | "
                  f"{sum(x['gross0'] for x in v):+.1f} | {sum(x['gross0'] - x['net0'] for x in v):.1f} | "
                  f"{sum(x['R'] for x in v if x['sign'] > 0):+.1f} | {sum(x['R'] for x in v if x['sign'] < 0):+.1f} |")

    group("Per strategy and chart", lambda x: x["label"], [c[0] for c in CONFIGS])
    group("Per coin", lambda x: x["coin"])
    group("Per calendar year", lambda x: next(y for y, lo, hi in YEARS if lo <= x["entry_ms"] < hi), ycols)
    group("Per year and strategy", lambda x: (next(y for y, lo, hi in YEARS if lo <= x["entry_ms"] < hi), x["label"]),
          [(y, c[0]) for y in ycols for c in CONFIGS])
    group("Long and short", lambda x: "long" if x["sign"] > 0 else "short", ["long", "short"])
    group("BTC and ETH per year", lambda x: (x["coin"], next(y for y, lo, hi in YEARS if lo <= x["entry_ms"] < hi)),
          [(c, y) for c in ("BTC", "ETH") for y in ycols])

    print("\n### Mirror check: same moment, opposite direction, same stop and target distances (3 bps, funding)\n")
    print("| Strategy | Trades | Real net R | Real win | Mirror net R | Mirror win | Real minus mirror per trade [95%] |")
    print("|---|---|---|---|---|---|---|")
    for c in [c[0] for c in CONFIGS] + ["All"]:
        v = [x for x in trades_all if (c == "All" or x["label"] == c) and x["M"] is not None]
        if not v:
            continue
        d, h = ci([x["R"] - x["M"] for x in v])
        print(f"| {c} | {len(v)} | {sum(x['R'] for x in v):+.1f} | {np.mean([x['R'] > 0 for x in v]) * 100:.0f}% | "
              f"{sum(x['M'] for x in v):+.1f} | {np.mean([x['M'] > 0 for x in v]) * 100:.0f}% | {d:+.3f} [{d - h:+.3f}, {d + h:+.3f}] |")

    print("\n### Where the R goes: stop distance\n")
    print("| Stop distance | Trades | Win | Gross R/trade | Fees R/trade | Net R/trade | Net R |")
    print("|---|---|---|---|---|---|---|")
    for name, lo, hi in (("under 1%", 0, 1), ("1% to 1.5%", 1, 1.5), ("1.5% to 3%", 1.5, 3), ("3% or more", 3, 1e9)):
        v = [x for x in trades_all if lo <= x["stop_pct"] < hi]
        if v:
            print(f"| {name} | {len(v)} | {np.mean([x['R'] > 0 for x in v]) * 100:.0f}% | "
                  f"{np.mean([x['gross0'] for x in v]):+.3f} | {np.mean([x['gross0'] - x['net0'] for x in v]):.3f} | "
                  f"{np.mean([x['R'] for x in v]):+.3f} | {sum(x['R'] for x in v):+.1f} |")

    print("\n### Where the R goes: how trades end, losers' best move, winners' worst dip (3 bps replay)\n")
    print("| Strategy | Stopped before TP1 | Their R | Losers' median MFE | MFE >= 0.5R | Winners' median dip before TP1 | Dip >= 0.5R |")
    print("|---|---|---|---|---|---|---|")
    for c in [c[0] for c in CONFIGS] + ["All"]:
        v = [x for x in trades_all if c == "All" or x["label"] == c]
        if not v:
            continue
        sb = [x for x in v if x["outcome"] == "stop_before_tp1"]
        w = [x["mae_before_tp1"] for x in v if x["R"] > 0 and x.get("mae_before_tp1") is not None]
        mfe = [x["mfe"] for x in sb]
        print(f"| {c} | {len(sb) / len(v) * 100:.0f}% | {sum(x['R'] for x in sb):+.1f} | "
              f"{np.median(mfe) if mfe else 0:.2f} | {np.mean([m >= 0.5 for m in mfe]) * 100 if mfe else 0:.0f}% | "
              f"{np.median(w) if w else 0:.2f} | {np.mean([m >= 0.5 for m in w]) * 100 if w else 0:.0f}% |")

    if csv_path:
        with open(csv_path, "w", newline="") as handle:
            wr = csv.writer(handle)
            wr.writerow(["rank", "coin", "strategy", "trades", "win_pct", "net_r", "r_per_trade", "se",
                         *[f"r_{y}" for y in ycols], "long_r", "short_r", "gross_r", "fees_r", "max_dd",
                         "verdict", "mirror_net_r", "mirror_win_pct"])
            for i, x in ranked:
                wr.writerow([i, x["coin"], x["label"], x["n"], round(x["win"], 1), round(x["tot"], 2),
                             round(x["avg"], 4), round(x["se"], 4),
                             *[round(v, 2) if k else "" for v, k in zip(x["years"], x["ny"])],
                             round(x["long"], 2), round(x["short"], 2), round(x["gross"], 2), round(x["fees"], 2),
                             round(x["dd"], 2), x["v"], round(x["m_tot"], 2), round(x["m_win"], 1)])
        print(f"\nwrote {csv_path}")


if __name__ == "__main__":
    main()

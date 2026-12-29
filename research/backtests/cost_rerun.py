"""Cost re-run (29 Dec 2026): Nested 1h N2+, D-line (docB mode) and SFP V05 with slippage and
funding, plus a bootstrap of drawdowns. Research only: reads files, places no orders.

Costs are positive when paid: net = gross - fees - slippage - funding.
Slippage and funding come from `execution_costs.py` (5 bps per side on market entries, stop
exits and end-of-data exits; limit entries and target exits fill at their price; funding from
the Binance funding history).

Inputs under <data_root>: klines/ klines1m/ funding/, signals/nested_*.json (written by
`../lab/signals.py`) and out/out1m_*.json (written by `cost_rerun_dline.py`).
Optional <sfp_old_root> with 2020-2023 candles for the SFP fresh period.

Usage: python -I cost_rerun.py <data_root> <out.json> [<sfp_old_root>]
"""

from __future__ import annotations

import glob
import json
import math
import os
import sys
from dataclasses import asdict
from datetime import UTC, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402
from blind_test_gate import evaluate_blind_gate  # noqa: E402
from dline_docb import one_position_per_coin, select_docb_trades  # noqa: E402
from execution_costs import ExecutionCosts, funding_cost_r, net_trade_r, slipped_price  # noqa: E402

COSTS = ExecutionCosts(slippage_bps=5.0)
PARTS = ("gross_r", "fees_r", "slippage_r", "funding_r", "net_r")
COINS = ["BTCUSDT", "ETHUSDT", "ZECUSDT", "TAOUSDT", "HYPEUSDT"]


def ms(iso: str) -> int:
    d = datetime.fromisoformat(iso)
    return int((d if d.tzinfo else d.replace(tzinfo=UTC)).timestamp() * 1000)


START, SPLIT, END = ms("2023-11-01"), ms("2025-11-01"), ms("2026-12-01")
MID = (START + END) // 2
OLD = (ms("2020-01-01"), START)


def iso(t: int) -> str:
    return datetime.fromtimestamp(t / 1000, UTC).isoformat()


def trade(symbol, entry_ms, exit_ms, gross, fees, slip, fund, **extra) -> dict:
    return {"symbol": symbol, "entry_ms": int(entry_ms), "exit_ms": int(exit_ms),
            "exit_at": iso(exit_ms), "gross_r": float(gross), "fees_r": float(fees),
            "slippage_r": float(slip), "funding_r": float(fund),
            "net_r": float(net_trade_r(gross_r=gross, fees_r=fees, slippage_r=slip, funding_r=fund)),
            **extra}


def cost_fills(sign, entry, stop, entry_ms, res, ladder, funding, *, limit_entry=False,
               end_ms=None, costs=COSTS):
    """(gross, fees, slippage, funding) in R for a `bt3y_common.simulate` result run at 0 bps."""
    risk = (entry - stop) * sign
    slip = 0.0 if limit_entry else abs(slipped_price(entry, sign, "entry", costs.slippage_bps) - entry)
    fills = res["fills"]
    for k, (t, frac, px, is_stop) in enumerate(fills):
        px = float(px)
        kind = "stop" if is_stop else "target"
        if (not is_stop and k == len(fills) - 1 and t == end_ms
                and (res["hits"] < len(ladder) or sum(f for _, f in ladder) < 1 - 1e-9)):
            kind = "market_exit"
        slip += frac * abs(slipped_price(px, sign, kind, costs.slippage_bps,
                                         stop_multiplier=costs.stop_multiplier) - px)
    fund = funding_cost_r(sign, entry, risk, entry_ms, [(int(f[0]), float(f[1])) for f in fills],
                          series=funding)
    return res["gross_r"], res["gross_r"] - res["net_r"], slip / risk, fund


def one_per_coin(rows: list[dict]) -> list[dict]:
    busy, out = {}, []
    for r in sorted(rows, key=lambda r: r["entry_ms"]):
        if r["entry_ms"] < busy.get(r["symbol"], 0):
            continue
        busy[r["symbol"]] = r["exit_ms"]
        out.append(r)
    return out


def max_dd(vals) -> float:
    eq = peak = dd = 0.0
    for v in vals:
        eq += v
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return dd


def losing_streak(vals) -> int:
    cur = best = 0
    for v in vals:
        cur = cur + 1 if v < 0 else 0
        best = max(best, cur)
    return best


def ordered(rows):
    return sorted(rows, key=lambda r: (r["exit_ms"], r["entry_ms"]))


def summary(rows: list[dict]) -> dict:
    rows = ordered(rows)
    n = len(rows)
    if not n:
        return {"trades": 0}
    v = np.array([r["net_r"] for r in rows])
    out = {"trades": n, "win_rate": float((v > 0).mean()), **{k: float(sum(r[k] for r in rows)) for k in PARTS}}
    sd = float(v.std(ddof=1)) if n > 1 else 0.0
    out.update(expectancy_r=float(v.mean()), sd_r=sd, se_r=sd / math.sqrt(n),
               t_stat=float(v.mean() / (sd / math.sqrt(n))) if sd else None,
               max_dd_r=max_dd(v.tolist()), losing_streak=losing_streak(v.tolist()))
    coins = {}
    for r in rows:
        c = coins.setdefault(r["symbol"], {"trades": 0, "net_r": 0.0})
        c["trades"] += 1
        c["net_r"] += r["net_r"]
    for c in coins.values():
        c["share"] = c["net_r"] / out["net_r"] if out["net_r"] > 0 else None
    out["coins"] = dict(sorted(coins.items()))
    return out


def at_slippage(rows, bps):
    k = bps / COSTS.slippage_bps
    return [{**r, "slippage_r": r["slippage_r"] * k,
             "net_r": r["net_r"] + r["slippage_r"] * (1 - k)} for r in rows]


def bootstrap_dd(vals, n, *, shift_to=None, block=5, sims=10000, seed=20261229, pass_at=None):
    """Max-drawdown percentiles of `sims` circular block-bootstrap paths of `n` trades.

    `shift_to` moves the mean to that value; `pass_at` keeps only paths whose mean reaches it.
    """
    v = np.asarray(vals, dtype=float)
    if shift_to is not None:
        v = v - v.mean() + shift_to
    rng = np.random.default_rng(seed)
    nb = math.ceil(n / block)
    starts = rng.integers(0, len(v), size=(sims, nb))
    idx = ((starts[:, :, None] + np.arange(block)) % len(v)).reshape(sims, -1)[:, :n]
    paths = v[idx]
    means = paths.mean(axis=1)
    if pass_at is not None:
        paths = paths[means >= pass_at]
        if not len(paths):
            return {"kept": 0.0}
    eq = np.concatenate([np.zeros((len(paths), 1)), paths.cumsum(axis=1)], axis=1)
    dd = (np.maximum.accumulate(eq, axis=1) - eq).max(axis=1)
    return {"kept": len(paths) / sims, "p50": float(np.percentile(dd, 50)),
            "p90": float(np.percentile(dd, 90)), "p95": float(np.percentile(dd, 95)),
            "p99": float(np.percentile(dd, 99)), "dd": dd}


def report(rows, old=None) -> dict:
    cut = lambda lo, hi: [r for r in rows if lo <= r["entry_ms"] < hi]  # noqa: E731
    oos = cut(SPLIT, END)
    out = {"all": summary(rows), "in_sample": summary(cut(START, SPLIT)), "oos": summary(oos),
           "half1": summary(cut(START, MID)), "half2": summary(cut(MID, END)),
           "years": {y: summary(cut(ms(a), ms(b))) for y, a, b in (
               ("2023-11..2024-10", "2023-11-01", "2024-11-01"),
               ("2024-11..2025-10", "2024-11-01", "2025-11-01"),
               ("2025-11..2026-11", "2025-11-01", "2026-12-01"))},
           "gate_oos": asdict(evaluate_blind_gate(oos)), "gate_all": asdict(evaluate_blind_gate(rows)),
           "slippage_sensitivity": {str(b): {"all": summary(at_slippage(rows, b))["expectancy_r"],
                                             "oos": summary(at_slippage(oos, b))["expectancy_r"]}
                                    for b in (0, 2, 3, 5, 10)}}
    if old is not None:
        out["old"] = summary(old)
        out["gate_old"] = asdict(evaluate_blind_gate(old))
    return out


def bootstrap_table(rows) -> dict:
    v = [r["net_r"] for r in ordered(rows)]
    table = {}
    for n in (50, 100, 150, 200):
        for name, kw in (("observed", {}), ("edge015", {"shift_to": 0.15}),
                         ("edge015_passing", {"shift_to": 0.15, "pass_at": 0.15}),
                         ("edge015_iid", {"shift_to": 0.15, "block": 1}),
                         ("zero_passing", {"shift_to": 0.0, "pass_at": 0.15})):
            res = bootstrap_dd(v, n, **kw)
            dd = res.pop("dd", np.array([]))
            res["share_over"] = {str(c): float((dd > c).mean()) for c in (10, 12, 15, 18, 20, 25, 30)} if len(dd) else {}
            table[f"{n}|{name}"] = res
    return table


# ---------------------------------------------------------------- strategies
def dline_leg(r, leg, w=1.0):
    p = r[leg]
    return trade(r["symbol"], ms(p["entry_at"]), ms(p["exit_at"]), w * p["gross_r"],
                 w * (p["gross_r"] - p["net_r"]), w * p["slippage_r"], w * p["funding_r"],
                 tf=r["timeframe"])


def dline_split(rows, timeframes, min_stop):
    """Half at the breakout, half on the retest (0 when the retest did not fill or failed checks)."""
    merged = []
    for r in select_docb_trades_unchecked(rows, timeframes, min_stop):
        a = dline_leg(r, "breakout", 0.5)
        t = r.get("retest")
        if t and t.get("docb", {}).get("live_ok"):
            b = dline_leg(r, "retest", 0.5)
            a = trade(r["symbol"], a["entry_ms"], max(a["exit_ms"], b["exit_ms"]),
                      *(a[k] + b[k] for k in PARTS[:4]), tf=r["timeframe"])
        merged.append({**r, "split": {"entry_at": iso(a["entry_ms"]), "exit_at": a["exit_at"], "t": a}})
    return [r["split"]["t"] for r in one_position_per_coin(merged, "split")]


def select_docb_trades_unchecked(rows, timeframes, min_stop):
    return [r for r in rows if r.get("breakout") and r["timeframe"] in timeframes
            and r["breakout"]["risk_pct"] >= min_stop and r["docb"]["live_ok"]]


def load_json(pattern):
    rows = []
    for path in sorted(glob.glob(pattern)):
        with open(path) as h:
            rows += json.load(h)
    return rows


def main() -> None:
    root, out_path = sys.argv[1:3]
    old_root = sys.argv[3] if len(sys.argv) > 3 else None
    sys.path.insert(0, os.path.join(HERE, "..", "lab"))
    import build_trades as lab
    from bt3y_common import simulate
    with open(os.path.join(HERE, "..", "lab", "config.json")) as h:
        rules = json.load(h)["trade_set_rules"]

    drows = load_json(os.path.join(root, "out", "out1m_*.json"))
    nrows = load_json(os.path.join(root, "signals", "nested_*.json"))
    nrows.sort(key=lambda r: (r["detected_at"], r["direction"]))
    nested, live_dline, nested_v1, coverage = [], [], [], {}
    for c in COINS:
        mk = lab.Market.load(root, c)
        end = mk.M.t0 + mk.M.n * 60000
        coverage[c] = {"from": iso(mk.M.t0), "to": iso(end), "missing_1m": mk.M.missing,
                       "funding_points": len(mk.funding[0]), "funding_to": iso(mk.funding[0][-1])}
        for src, fam, dst, rl in ((nrows, "nested", nested, rules), (drows, "dline", live_dline, rules),
                                  (nrows, "nested", nested_v1, None)):
            for r in src:
                if r["symbol"] != c:
                    continue
                t = lab.build_one({**r, "family": fam}, mk, rl)
                if t is None:
                    continue
                lad = [tuple(x) for x in t["ladder"]]
                res = simulate(mk.M, mk.bars[t["tf"]], t["tf"], t["sign"], t["entry_ms"], t["entry"],
                               t["stop"], lad, be=False, trail=5)
                dst.append(trade(c, t["entry_ms"], res["exit_ms"], *cost_fills(
                    t["sign"], t["entry"], t["stop"], t["entry_ms"], res, lad, mk.funding, end_ms=end)))
        print("replayed", c, flush=True)

    def dl(leg, tfs, stop):
        return [dline_leg(r, leg) for r in select_docb_trades(drows, leg, timeframes=tfs, min_stop_pct=stop)]

    # SFP V05: round 1's frozen primary variant, unchanged
    sys.path.insert(0, os.path.join(HERE, "sfp_r1"))
    import data as sfp_data
    import engine
    with open(os.path.join(HERE, "sfp_r1", "frozen_variants.json")) as h:
        v05 = next(v["settings"] for v in json.load(h)["variants"] if v["id"] == "V05")
    engine.SLIP_BPS = 0.0

    def sfp(path, coins, period):
        out = []
        engine._cache.clear()
        for c in coins:
            d = sfp_data.Data(path, c)
            end = d.M.t0 + d.M.n * 60000
            for t in engine.run(d, v05, period)["trades"]:
                out.append(trade(c, t["entry_ms"], t["exit_ms"], *cost_fills(
                    t["sign"], t["entry"], t["stop"], t["entry_ms"], t, t["ladder"], d.funding,
                    limit_entry=t["maker"], end_ms=end)))
        return out

    sfp_rows = sfp(root, COINS, (START, END))
    sfp_old = sfp(old_root, COINS[:3], OLD) if old_root else None
    docb, every = ("30m", "1h"), ("15m", "30m", "1h")
    sets = {
        "nested": one_per_coin(nested),
        "dline": dl("breakout", docb, 1.0),
        "sfp": sfp_rows,
        "dline_retest": dl("retest", docb, 1.0),
        "dline_split_docb": dline_split(drows, docb, 1.0),
        "dline_playbook": dline_split(drows, every, 0.0),
        "dline_1h_15_be": dl("breakout", ("1h",), 1.5),
        "dline_live": one_per_coin(live_dline),
        "nested_v1_swings": one_per_coin(nested_v1),
    }
    result = {"coverage": coverage, "mid": iso(MID), "dline_signals": len(drows),
              "nested_signals": len(nrows),
              "sets": {k: report(v, sfp_old if k == "sfp" else None) for k, v in sets.items()},
              "bootstrap": {k: bootstrap_table(sets[k]) for k in ("nested", "dline", "sfp", "dline_live")}}
    with open(out_path, "w") as h:
        json.dump(result, h, indent=1)
    with open(out_path.replace(".json", "_trades.json"), "w") as h:
        json.dump({**sets, "sfp_old": sfp_old}, h)


if __name__ == "__main__":
    main()

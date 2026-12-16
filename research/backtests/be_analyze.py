"""Break-even check, step 3: statistics and markdown tables from ``be_variants.py`` output.

Plan and pass rule: docs/strategies/breakeven_check_2026-12-02.md (section 5). Needs only numpy.

Usage: python -I be_analyze.py <trades.json> <fresh|seen> [out.md]
  fresh  yearly blocks = calendar years of the entry (2020, 2021, 2022, 2023 Jan-Oct); the pass rule applies
  seen   yearly blocks = Nov-Oct years from 2023-11; described only, the pass rule is not applied
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime

import numpy as np

VARS = ["V0", "V1", "V2", "V3"]
PRIMARY = "3"
MIN_BLOCK_TRADES = 10
MIN_GAIN = 0.05
DD_CUT = 0.25
EQUAL_R = 0.02
BOOT = 10_000
SEED = 20261202


def block_of(ms: int, mode: str) -> str:
    d = datetime.fromtimestamp(ms / 1000, tz=UTC)
    if mode == "fresh":
        return str(d.year)
    y = d.year if d.month >= 11 else d.year - 1
    return f"Nov{y % 100:02d}-Oct{(y + 1) % 100:02d}"


def max_dd(net: np.ndarray, exit_ms: np.ndarray) -> float:
    if len(net) == 0:
        return 0.0
    cum = np.cumsum(net[np.argsort(exit_ms, kind="stable")])
    peak = np.maximum.accumulate(np.concatenate(([0.0], cum)))[1:]
    return float((peak - cum).max())


def boot_ci(diff: np.ndarray) -> tuple[float, float]:
    if len(diff) < 2:
        return (float("nan"), float("nan"))
    rng = np.random.default_rng(SEED)
    idx = rng.integers(0, len(diff), size=(BOOT, len(diff)))
    means = diff[idx].mean(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def arrays(trades: list[dict], v: str, slip: str):
    key = f"{v}|{slip}"
    net = np.array([t["res"][key]["net_r"] for t in trades])
    ex = np.array([t["res"][key]["exit_ms"] for t in trades])
    return net, ex


def summary(trades: list[dict], v: str, slip: str, base_net: np.ndarray):
    net, ex = arrays(trades, v, slip)
    diff = net - base_net
    lo, hi = boot_ci(diff) if v != "V0" else (0.0, 0.0)
    return {"n": len(net), "total": float(net.sum()), "mean": float(net.mean()) if len(net) else 0.0,
            "dmean": float(diff.mean()) if len(net) else 0.0, "lo": lo, "hi": hi,
            "dd": max_dd(net, ex), "win": float((net > 0).mean()) if len(net) else 0.0}


def blocks(trades: list[dict], mode: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for t in trades:
        out.setdefault(block_of(t["entry_ms"], mode), []).append(t)
    return dict(sorted(out.items()))


def verdict(trades: list[dict], v: str, mode: str) -> dict:
    """The section-5 pass rule for variant ``v`` against V0 at 3 bps."""
    base, _ = arrays(trades, "V0", PRIMARY)
    s = summary(trades, v, PRIMARY, base)
    s0 = summary(trades, "V0", PRIMARY, base)
    route_a = s["dmean"] >= MIN_GAIN and s["lo"] > 0
    route_b = s["mean"] - s0["mean"] >= -EQUAL_R and s0["dd"] > 0 and s["dd"] <= (1 - DD_CUT) * s0["dd"]
    ok_a = ok_b = 0
    detail = []
    for name, ts in blocks(trades, mode).items():
        b0, e0 = arrays(ts, "V0", PRIMARY)
        bv, ev = arrays(ts, v, PRIMARY)
        good = len(ts) >= MIN_BLOCK_TRADES
        a = good and float((bv - b0).mean()) > 0
        b = good and max_dd(bv, ev) < max_dd(b0, e0)
        ok_a += a
        ok_b += b
        detail.append((name, len(ts), float((bv - b0).mean()), max_dd(b0, e0), max_dd(bv, ev)))
    n_blocks = 4 if mode == "fresh" else 3
    need = 3 if mode == "fresh" else 2
    pass_a = route_a and ok_a >= need
    pass_b = route_b and ok_b >= need
    return {"route_a": route_a, "route_b": route_b, "years_a": ok_a, "years_b": ok_b,
            "pass": pass_a or pass_b, "pass_a": pass_a, "pass_b": pass_b, "detail": detail,
            "need": need, "n_blocks": n_blocks, "s": s, "s0": s0}


def fmt(x: float, d: int = 3) -> str:
    return "n/a" if x != x else f"{x:+.{d}f}"


def cell_tables(cell: str, trades: list[dict], mode: str) -> list[str]:
    out = [f"### {cell}", ""]
    if not trades:
        return out + ["No trades.", ""]
    base, _ = arrays(trades, "V0", PRIMARY)
    coins = {}
    for t in trades:
        coins[t["symbol"]] = coins.get(t["symbol"], 0) + 1
    out.append(f"{len(trades)} trades ({', '.join(f'{k[:3]} {v}' for k, v in sorted(coins.items()))}). "
               "R = net of fees and 3 bps slippage per side on entry and stops; max DD is peak to trough "
               "of cumulative net R, by exit time.")
    out += ["", "| Variant | Trades | Net R | R/trade | Δ vs V0 | 95% interval of Δ | Max DD | Win rate |",
            "|---|---|---|---|---|---|---|---|"]
    for v in VARS:
        s = summary(trades, v, PRIMARY, base)
        ci = "-" if v == "V0" else f"{fmt(s['lo'])} to {fmt(s['hi'])}"
        d = "-" if v == "V0" else fmt(s["dmean"])
        out.append(f"| {v} | {s['n']} | {s['total']:+.1f} | {fmt(s['mean'])} | {d} | {ci} | "
                   f"{s['dd']:.1f}R | {s['win'] * 100:.0f}% |")
    out += ["", "Slippage sensitivity (R/trade, and Δ vs V0 in brackets, same trade set):", "",
            "| Variant | 0 bps | 3 bps | 5 bps |", "|---|---|---|---|"]
    for v in VARS:
        cols = []
        for slip in ("0", "3", "5"):
            b0, _ = arrays(trades, "V0", slip)
            nv, _ = arrays(trades, v, slip)
            cols.append(f"{fmt(nv.mean())}" + ("" if v == "V0" else f" ({fmt((nv - b0).mean())})"))
        out.append(f"| {v} | " + " | ".join(cols) + " |")
    out += ["", "Per block (Δ R/trade vs V0 at 3 bps; trades in brackets; max DD V0 → variant):", ""]
    names = list(blocks(trades, mode))
    out += ["| Variant | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    out.append("| V0 R/trade | " + " | ".join(
        f"{fmt(arrays(ts, 'V0', PRIMARY)[0].mean())} ({len(ts)})" for ts in blocks(trades, mode).values()) + " |")
    for v in VARS[1:]:
        r = verdict(trades, v, mode)
        out.append(f"| {v} Δ | " + " | ".join(f"{fmt(d[2])} (DD {d[3]:.1f}→{d[4]:.1f})" for d in r["detail"]) + " |")
    out += ["", "Diagnostics (V0 trades; Δ at 3 bps):", ""]
    v0 = base
    hits = np.array([t["res"][f"V0|{PRIMARY}"]["hits"] for t in trades])
    reason = np.array([t["res"][f"V0|{PRIMARY}"]["reason"] for t in trades])
    tp1 = hits >= 1
    tp1_orig = tp1 & (reason == "stop_orig")
    out.append(f"- {tp1.sum()} of {len(trades)} V0 trades ({tp1.mean() * 100:.0f}%) filled TP1. "
               f"{tp1_orig.sum()} ({tp1_orig.mean() * 100:.0f}% of all trades, "
               f"{(tp1_orig.sum() / max(tp1.sum(), 1)) * 100:.0f}% of the TP1 trades) filled TP1 and then hit "
               f"the original stop; their mean V0 R is {fmt(v0[tp1_orig].mean()) if tp1_orig.any() else 'n/a'}.")
    out += ["", "| Variant | V0 winners cut short | of which now ≤ 0 | mean R given up | trades improved | mean R saved | "
            "net effect (R) | exits: orig stop / moved stop / runner trail |", "|---|---|---|---|---|---|---|---|"]
    for v in VARS[1:]:
        nv, _ = arrays(trades, v, PRIMARY)
        d = nv - v0
        cut = (v0 > 0) & (d < -1e-9)
        cut_zero = cut & (nv <= 0)
        better = d > 1e-9
        rs = np.array([t["res"][f"{v}|{PRIMARY}"]["reason"] for t in trades])
        mix = " / ".join(str(int((rs == k).sum())) for k in ("stop_orig", "stop_moved"))
        out.append(f"| {v} | {cut.sum()} of {int((v0 > 0).sum())} | {cut_zero.sum()} | "
                   f"{fmt(-d[cut].mean()) if cut.any() else 'n/a'} | {better.sum()} | "
                   f"{fmt(d[better].mean()) if better.any() else 'n/a'} | {d.sum():+.1f} | {mix} / "
                   f"{int((rs == 'runner_trail').sum())} |")
    fund = np.array([t["res"][f"V0|{PRIMARY}"]["fund_r"] for t in trades])
    out += ["", f"Funding estimate (V0, not in the R above): {fmt(fund.mean())} R/trade ({fund.sum():+.1f}R total).", ""]
    return out


def main() -> None:
    path, mode = sys.argv[1], sys.argv[2]
    data = json.load(open(path))
    cells: dict[str, list[dict]] = {}
    for t in data["trades"]:
        cells.setdefault(t["cell"], []).append(t)
    for ts in cells.values():
        ts.sort(key=lambda t: t["entry_ms"])
    gating = ["nested_1h", "nested_30m", "nested_15m_trend", "dline_1h"]
    out = [f"## Results ({mode})", ""]
    if mode == "fresh":
        out += ["### Pass-rule scoreboard (3 bps, per cell; plan section 5)", "",
                "| Cell | Variant | Trades | R/trade V0 | Δ | 95% interval | Route A (≥+0.05R, interval>0) | "
                "Years Δ>0 (need 3 of 4) | Route B (DD −25%, R within 0.02) | Years DD lower | Beats V0? |",
                "|---|---|---|---|---|---|---|---|---|---|---|"]
        for cell in [c for c in gating if c in cells]:
            for v in VARS[1:]:
                r = verdict(cells[cell], v, mode)
                s = r["s"]
                out.append(f"| {cell} | {v} | {s['n']} | {fmt(r['s0']['mean'])} | {fmt(s['dmean'])} | "
                           f"{fmt(s['lo'])} to {fmt(s['hi'])} | {'yes' if r['route_a'] else 'no'} | "
                           f"{r['years_a']}/{r['n_blocks']} | {'yes' if r['route_b'] else 'no'} | "
                           f"{r['years_b']}/{r['n_blocks']} | **{'PASS' if r['pass'] else 'no'}** |")
        pooled = [t for c in gating if c in cells for t in cells[c]]
        if pooled:
            out += ["", "Pooled over the four cells (not a gate; shown for context):", "",
                    "| Variant | Trades | R/trade V0 | Δ | 95% interval | Max DD V0 → variant |", "|---|---|---|---|---|---|"]
            base, _ = arrays(pooled, "V0", PRIMARY)
            for v in VARS[1:]:
                s = summary(pooled, v, PRIMARY, base)
                out.append(f"| {v} | {s['n']} | {fmt(base.mean())} | {fmt(s['dmean'])} | "
                           f"{fmt(s['lo'])} to {fmt(s['hi'])} | {max_dd(base, arrays(pooled, 'V0', PRIMARY)[1]):.1f} → {s['dd']:.1f} |")
        out.append("")
    for cell in [*[c for c in gating if c in cells], *[c for c in cells if c not in gating]]:
        out += cell_tables(cell, cells[cell], mode)
    text = "\n".join(out)
    if len(sys.argv) > 3:
        open(sys.argv[3], "w").write(text + "\n")
    print(text)


if __name__ == "__main__":
    main()

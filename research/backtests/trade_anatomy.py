"""Trade anatomy (research only): where the R of the live-exit replays goes.

Diagnosis, not tuning: no setting is chosen here. Two steps.

1. ``collect``, one coin per run (backend venv, ``python -I``)::

       python -I trade_anatomy.py collect <data_root> <SYMBOL>

   Re-runs the live-exit replay of ``solxrp_simulate.py`` (so ``bt3y_simulate.main`` and
   ``bt3y_common.simulate``, unchanged) and keeps, for every simulated trade, what the
   simulator already knows (targets hit, fills, gross and net R) plus excursions read from the
   1-minute bars between the entry minute and the exit minute. The replay's arrays are compared
   with the existing ``out/sim_<family>_<SYMBOL>.npz`` (they must be identical) and are not
   rewritten. Output: ``out/anat_<family>_<SYMBOL>.json``.

2. ``report``: tables over the trades the live filters take (the same selection as
   ``solxrp_analyze.py``: D-line stop >= 1.5%, Nested N2+, Nested 15m with the 4h trend, one
   position per coin per strategy and chart, entries 1 Nov 2023 to 25 Nov 2026)::

       python -I trade_anatomy.py report <data_root>:<SYM,SYM,...> [<data_root>:<SYM,...> ...]

Definitions (R = the initial risk, entry to initial stop):
- outcome: ``stop_before_tp1`` (initial stop hit, no target filled); ``tp1_then_stop`` /
  ``tp2_then_stop`` (that many targets filled, the rest stopped at the initial stop, which never
  moves with these exits); ``tp3`` (a three-target ladder filled all three; the last 15% then
  trailed out); ``runner_after_tp2`` (a two-target ladder, no third level existed: both filled,
  the last 15% trailed out); ``open_at_end`` (still open on 25 Nov 2026, marked at the last close).
- MFE / MAE: the furthest the price went for / against the trade, in R. For a trade stopped
  before TP1 the MFE is taken over the minutes before the stop minute (inside the stop minute
  the simulator assumes the stop came first). MAE runs from the entry minute to the exit minute.
"""

from __future__ import annotations

import json
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np  # noqa: E402

MIN = 60_000


def _anatomy(M, sign, entry_ms, entry, stop, ladder, res) -> dict:
    risk = (entry - stop) * sign
    fills = res["fills"]  # (ms after the fill minute, fraction, raw price, is_stop)
    j0 = M.index(entry_ms)
    jx = int((fills[-1][0] - M.t0) // MIN) - 1  # exit minute
    hits, ntar = res["hits"], len(ladder)
    last_stop = bool(fills[-1][3])
    at_end = fills[-1][0] == M.t0 + M.n * MIN
    if not last_stop and (hits < ntar or at_end):
        outcome = "open_at_end"
    elif hits == 0:
        outcome = "stop_before_tp1"
    elif hits < ntar:
        outcome = f"tp{hits}_then_stop"
    elif ntar >= 3:
        outcome = "tp3"
    elif ntar == 2:
        outcome = "runner_after_tp2"
    else:
        outcome = "single_target"
    h, lo = M.h[j0:jx + 1], M.l[j0:jx + 1]
    fav = ((h - entry) if sign > 0 else (entry - lo)) / risk
    adv = ((entry - lo) if sign > 0 else (h - entry)) / risk
    pre = fav[:-1] if outcome == "stop_before_tp1" else fav
    if len(pre) and not np.all(np.isnan(pre)):
        k = int(np.nanargmax(pre))
        mfe, mfe_min = max(0.0, float(pre[k])), k
    else:
        mfe, mfe_min = 0.0, 0
    first_tp = next((f[0] for f in fills if not f[3]), None)
    if first_tp is not None:
        jt = int((first_tp - M.t0) // MIN) - 1
        mae_pre = float(np.nanmax(adv[: jt - j0 + 1])) if jt >= j0 else 0.0
    else:
        mae_pre = None
    return {
        "outcome": outcome, "hits": hits, "ntar": ntar,
        "tp1_r": (ladder[0][0] - entry) * sign / risk,
        "gross_r": float(res["gross_r"]), "net_r": float(res["net_r"]),
        "mfe": mfe, "mfe_min": mfe_min,
        "mae": max(0.0, float(np.nanmax(adv))) if len(adv) else 0.0,
        "mae_before_tp1": None if mae_pre is None else max(0.0, mae_pre),
        "hold_min": int((fills[-1][0] - entry_ms) // MIN),
        # the slice of the trade that the last 15% (the runner) earned, in R
        "runner_r": sum(f[1] * (f[2] - entry) * sign for f in fills[ntar:]) / risk
        if hits == ntar and ntar < len(fills) else 0.0,
    }


def collect(root: str, symbol: str) -> None:
    import solxrp_simulate  # noqa: F401  (ticks and the live scenarios)
    import bt3y_simulate as S

    original = S.simulate
    records: list = []

    def simulate(M, bars, tf, sign, t_in, entry, stop, ladder, **kw):
        res = original(M, bars, tf, sign, t_in, entry, stop, ladder, **kw)
        if res is not None:
            records.append(_anatomy(M, sign, t_in, entry, stop, ladder, res))
        return res

    def savez(path, **arrays):
        base = path if path.endswith(".npz") else path + ".npz"
        old = np.load(base)
        for key, value in arrays.items():
            same = np.array_equal(old[key], value, equal_nan=value.dtype.kind == "f")
            assert same, f"{base}: {key} differs from the saved replay"
        family = os.path.basename(base)[4:].rsplit("_", 1)[0]
        meta = json.load(open(base[:-4] + ".json"))["meta"]
        rows = np.where(~np.isnan(arrays["net"][:, 0]))[0]
        assert len(rows) == len(records), (len(rows), len(records))
        out = []
        for n, rec in zip(rows, records):
            assert abs(rec["net_r"] - arrays["net"][n, 0]) < 1e-9
            out.append({"n": int(n), "tf": meta[n]["tf"], "sign": meta[n]["sign"],
                        "entry_ms": int(arrays["entry_ms"][n, 0]), **rec})
        with open(os.path.join(root, "out", f"anat_{family}_{symbol}.json"), "w") as handle:
            json.dump(out, handle)
        print(f"anat {family} {symbol}: {len(out)} trades, replay identical", flush=True)
        records.clear()

    S.simulate = simulate
    S.np = types.SimpleNamespace(**{k: getattr(np, k) for k in dir(np) if not k.startswith("__")})
    S.np.savez_compressed = savez
    S.json = types.SimpleNamespace(load=json.load, dump=lambda *a, **k: None)
    # bt3y_simulate opens sim_<family>_<SYMBOL>.json for writing; send that to /dev/null so the
    # saved replay is never truncated (reads still go to the real files).
    S.open = lambda path, mode="r", *a, **k: open(os.devnull if "w" in mode else path, mode, *a, **k)
    sys.argv = ["bt3y_simulate.py", root, symbol]
    S.main()


# ---------------------------------------------------------------- report

OUTCOMES = [("stop_before_tp1", "Stopped before TP1"), ("tp1_then_stop", "TP1 hit, then stopped"),
            ("tp2_then_stop", "TP2 hit, then stopped"), ("tp3", "TP3 hit (runner then trailed)"),
            ("runner_after_tp2", "Runner trail exit (two-target ladder, after TP2)"),
            ("open_at_end", "Still open at the end of the data")]


def taken_trades(specs):
    """{config label: [record + coin + year]} for the trades the live filters take."""
    import solxrp_analyze as A

    by_label = {c[0]: [] for c in A.CONFIGS}
    for spec in specs:
        root, coins = spec.rsplit(":", 1)
        for coin in coins.split(","):
            for label, family, tf, stage, stop, trend in A.CONFIGS:
                taken = A.series(root, family, coin, tf, stage, stop, trend) or []
                path = os.path.join(root, "out", f"anat_{family}_{coin}.json")
                index = {}
                for r in json.load(open(path)):
                    index.setdefault((r["tf"], r["entry_ms"], r["sign"]), []).append(r)
                for e, _x, net, s in taken:
                    match = [r for r in index.get((tf, e, s), []) if abs(r["net_r"] - net) < 1e-9]
                    assert match, (coin, label, e)
                    year = next(y for y, lo, hi in A.YEARS if lo <= e < hi)
                    by_label[label].append({**match[0], "coin": coin[:-4], "year": year})
    return by_label


def _pct(part, whole):
    return f"{100 * part / whole:.0f}%" if whole else "-"


def report(specs) -> None:
    import solxrp_analyze as A

    data = taken_trades(specs)
    labels = [c[0] for c in A.CONFIGS]
    print("### 1. Outcome buckets (share of trades, total R, average R)\n")
    print("| Outcome | " + " | ".join(labels) + " | All |")
    print("|---|" + "---|" * (len(labels) + 1))
    for key, name in OUTCOMES:
        cells = []
        for t in [*(data[x] for x in labels), [r for x in labels for r in data[x]]]:
            sel = [r["net_r"] for r in t if r["outcome"] == key]
            cells.append(f"{_pct(len(sel), len(t))}, {sum(sel):+.1f}R, {np.mean(sel) if sel else 0:+.2f}"
                         if sel else "0")
        print(f"| {name} | " + " | ".join(cells) + " |")
    totals = [data[x] for x in labels] + [[r for x in labels for r in data[x]]]
    print("| **All trades** | " + " | ".join(
        f"{len(t)}, {sum(r['net_r'] for r in t):+.1f}R" for t in totals) + " |")

    print("\n### 2. Winners, losers, fees\n")
    print("| Strategy | Trades | Win rate | Avg winner | Avg loser | Break-even win rate | Net R/trade "
          "| Fees R/trade | Gross R/trade | Median TP1 distance (R) | Runner R total |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for x, t in zip([*labels, "All"], totals):
        net = np.array([r["net_r"] for r in t])
        w, lo = net[net > 0], net[net <= 0]
        be = abs(lo.mean()) / (w.mean() + abs(lo.mean()))
        fee = np.mean([r["gross_r"] - r["net_r"] for r in t])
        print(f"| {x} | {len(t)} | {100 * len(w) / len(t):.0f}% | {w.mean():+.2f} | {lo.mean():+.2f} | "
              f"{100 * be:.0f}% | {net.mean():+.3f} | -{fee:.3f} | {net.mean() + fee:+.3f} | "
              f"{np.median([r['tp1_r'] for r in t]):.2f} | {sum(r['runner_r'] for r in t):+.1f} |")

    print("\n### 2b. By fee cost per trade (a closer stop pays more fees per R)\n")
    print("| Fees per trade | Roughly a stop this far away | Trades | Gross R/trade | Fees R/trade "
          "| Net R/trade | Net R |")
    print("|---|---|---|---|---|---|---|")
    every = totals[-1]
    for lo, hi, away in ((0, 0.04, "3% or more"), (0.04, 0.08, "1.5% to 3%"),
                         (0.08, 0.12, "1% to 1.5%"), (0.12, 9, "under 1%")):
        s = [r for r in every if lo <= r["gross_r"] - r["net_r"] < hi]
        if s:
            g = np.mean([r["gross_r"] for r in s])
            n = np.mean([r["net_r"] for r in s])
            print(f"| {lo:.2f} to {hi:.2f}R | {away} | {len(s)} | {g:+.3f} | -{g - n:.3f} | {n:+.3f} | "
                  f"{sum(r['net_r'] for r in s):+.1f} |" if hi < 9 else
                  f"| {lo:.2f}R or more | {away} | {len(s)} | {g:+.3f} | -{g - n:.3f} | {n:+.3f} | "
                  f"{sum(r['net_r'] for r in s):+.1f} |")

    print("\n### 3. Trades stopped before TP1: how far they first went our way (MFE)\n")
    print("| Strategy | Stopped before TP1 | Total R | MFE >= 0.25R | >= 0.5R | >= 0.75R | >= 1R "
          "| Median MFE | Median TP1 distance (R) | Reached half of TP1 |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for x, t in zip([*labels, "All"], totals):
        s = [r for r in t if r["outcome"] == "stop_before_tp1"]
        m = np.array([r["mfe"] for r in s])
        half = sum(r["mfe"] >= r["tp1_r"] / 2 for r in s)
        print(f"| {x} | {len(s)} ({_pct(len(s), len(t))}) | {sum(r['net_r'] for r in s):+.1f} | "
              + " | ".join(_pct((m >= q).sum(), len(m)) for q in (0.25, 0.5, 0.75, 1.0))
              + f" | {np.median(m):.2f} | {np.median([r['tp1_r'] for r in s]):.2f} | {_pct(half, len(s))} |")

    print("\n### 4. Winning trades: how far they went against us before TP1 (MAE)\n")
    print("| Strategy | Winners | Median MAE | 75th pct | 90th pct | MAE >= 0.25R | >= 0.5R | >= 0.75R "
          "| Median MAE, whole trade |")
    print("|---|---|---|---|---|---|---|---|---|")
    for x, t in zip([*labels, "All"], totals):
        wn = [r for r in t if r["net_r"] > 0]
        m = np.array([r["mae_before_tp1"] for r in wn if r["mae_before_tp1"] is not None])
        print(f"| {x} | {len(wn)} | {np.median(m):.2f} | {np.percentile(m, 75):.2f} | "
              f"{np.percentile(m, 90):.2f} | "
              + " | ".join(_pct((m >= q).sum(), len(m)) for q in (0.25, 0.5, 0.75))
              + f" | {np.median([r['mae'] for r in wn]):.2f} |")

    print("\n### 5. Trades stopped before TP1: timing (hours from entry)\n")
    print("| Strategy | Median time to stop | Median time to MFE | Stopped within 1 candle "
          "| Stopped within 4 candles |")
    print("|---|---|---|---|---|")
    tfm = {"D-line 1h": 60, "Nested 1h": 60, "Nested 30m": 30, "Nested 15m (4h trend)": 15, "SFP 1h": 60}
    for x in labels:
        s = [r for r in data[x] if r["outcome"] == "stop_before_tp1"]
        hold = np.array([r["hold_min"] for r in s])
        print(f"| {x} | {np.median(hold) / 60:.1f} | {np.median([r['mfe_min'] for r in s]) / 60:.1f} | "
              f"{_pct((hold <= tfm[x]).sum(), len(s))} | {_pct((hold <= 4 * tfm[x]).sum(), len(s))} |")

    for title, key, values in (("6a. Long and short", "sign", [(1, "Long"), (-1, "Short")]),
                               ("6b. By year", "year", [(y[0], y[0]) for y in A.YEARS])):
        print(f"\n### {title} (trades, win rate, net R, R/trade, stopped before TP1)\n")
        print("| Strategy | " + " | ".join(v[1] for v in values) + " |")
        print("|---|" + "---|" * len(values))
        for x, t in zip([*labels, "All"], totals):
            cells = []
            for v, _ in values:
                s = [r for r in t if r[key] == v]
                net = np.array([r["net_r"] for r in s])
                sb = sum(r["outcome"] == "stop_before_tp1" for r in s)
                cells.append(f"{len(s)}, {_pct((net > 0).sum(), len(s))}, {net.sum():+.1f}R, "
                             f"{net.mean():+.3f}, {_pct(sb, len(s))}" if len(s) else "0")
            print(f"| {x} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    if sys.argv[1] == "collect":
        collect(sys.argv[2], sys.argv[3])
    else:
        report(sys.argv[2:])

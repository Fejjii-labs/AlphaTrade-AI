"""Full-window backtest, step 1c: rerun chunks whose candles have a hole (research only).

The Binance archive has two holes for some coins (ZEC, SOL, XRP, LTC, NEAR: 26 Feb to 1 Mar 2022
and 1 to 3 Apr 2022). Over a hole the D-line and SFP scans return no signal for the whole chunk
(Nested, which reads a rolling 256-candle window, is not affected). This step finds every D-line
and SFP chunk whose trigger candles have a hole, cuts the chunk into gap-free segments (the rows of
each segment copied into its own folder, files of every interval cut at the same times), runs
solxrp_signals.py on each segment and writes the merged rows to the chunk's output file. Which
signals are kept is still decided by the chunk's owner period (fw_simulate.py).

Only chunks that were run (their output file exists) are redone.

Usage (from backend/, backend venv): python ../research/backtests/fw_gapfix.py <data> [SYMBOL] [--dry-run]
"""

from __future__ import annotations

import csv
import glob
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
STEP = {"15m": 900_000, "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000, "1m": 60_000}


def read(path):
    rows = []
    with open(path) as handle:
        for r in csv.reader(handle):
            if r and r[0].isdigit():
                ms = int(r[0])
                rows.append((ms // 1000 if ms > 10**14 else ms, r))
    return rows


def main() -> None:
    data, dry = sys.argv[1], "--dry-run" in sys.argv
    only = next((a for a in sys.argv[2:] if not a.startswith("--")), None)
    manifest = json.load(open(os.path.join(data, "fw_manifest.json")))
    for name, m in sorted(manifest.items()):
        if m["mode"] == "nested" or (only and m["symbol"] != only):
            continue
        if not os.path.exists(os.path.join(data, "out", name)):
            continue  # never run (phase 2 has no D-line 30m / 15m)
        cdir = os.path.join(data, "chunks", m["symbol"], f"{m['mode']}_{m['tf']}_{m['own_from'][:7]}")
        trig = sorted({ms for p in glob.glob(os.path.join(cdir, f"{m['symbol']}-{m['tf']}-*.csv")) for ms, _ in read(p)})
        cuts = [b for a, b in zip(trig, trig[1:]) if b - a != STEP[m["tf"]]]
        if not cuts:
            continue
        bounds = [trig[0], *cuts, trig[-1] + 1]
        print(f"{name}: {len(cuts)} hole(s), {len(bounds) - 1} segments", flush=True)
        if dry:
            continue
        merged = []
        for k, (lo, hi) in enumerate(zip(bounds, bounds[1:])):
            sdir = f"{cdir}_seg{k}"
            os.makedirs(sdir, exist_ok=True)
            for path in glob.glob(os.path.join(cdir, "*.csv")):
                keep = [r for ms, r in read(path) if lo <= ms < hi]
                if keep:
                    with open(os.path.join(sdir, os.path.basename(path)), "w", newline="") as handle:
                        csv.writer(handle).writerows(keep)
            out = os.path.join(sdir, "out.json")
            env = dict(os.environ, PYTHONPATH="src")
            py = os.environ.get("PY", ".venv/bin/python")
            if m["mode"] == "dline":
                cmd = [py, os.path.join(HERE, "solxrp_signals.py"), "dline", sdir, out, m["symbol"], m["tf"]]
            else:
                env["SFP_MIN_SWEEP"] = "0.003"
                cmd = [py, os.path.join(HERE, "solxrp_signals.py"), "sfp", sdir, sdir, out, m["symbol"], m["tf"]]
            subprocess.run(cmd, check=True, env=env, stdout=subprocess.DEVNULL)
            merged += json.load(open(out))
        json.dump(merged, open(os.path.join(data, "out", name), "w"))
        print(f"  wrote {name}: {len(merged)} rows", flush=True)


if __name__ == "__main__":
    main()

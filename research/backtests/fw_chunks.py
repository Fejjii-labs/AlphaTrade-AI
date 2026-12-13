"""Full-window backtest, step 1a: plan the signal runs in time chunks (research only).

The 7/8 Dec coin screens ran the detectors over one three-year folder (D-line over three yearly
folders). Over 2020 to Dec 2026 one folder per coin is too slow and too large in memory, so the
window is cut into chunks. Each chunk folder holds links to the candle files of its own months
plus two months before (warm-up: Nested reads 256 trigger candles, SFP 300, D-line its lookback)
and one month after (so a signal on the last candle of the period still has a next candle).
A signal is kept only from the chunk whose period contains its detection time (the "owner"),
so overlapping chunks never count a signal twice.

Chunk periods: Nested and SFP one calendar year; D-line 1h one year, 30m half a year, 15m a
quarter (D-line scans its whole folder; shorter chunks keep the lower charts' run time bounded
and stay closer to the 256 candles the live scan reads).

Writes <data>/chunks/<SYMBOL>/<job>/ (links only), <data>/fw_manifest.json (job -> owner period)
and prints one job line per chunk for fw_run_signals.sh:
    <mode> <chunk_dir> <out.json> <SYMBOL> <tf>

Usage: python -I fw_chunks.py <data> <SYM,SYM,...> <last day YYYY-MM-DD>
"""

from __future__ import annotations

import glob
import json
import os
import sys
from datetime import date

HTF = {"15m": "1h", "30m": "2h", "1h": "4h"}
# (mode, tf, months per chunk)
KINDS = [("nested", "1h", 12), ("nested", "30m", 12), ("nested", "15m", 12), ("sfp", "1h", 12),
         ("dline", "1h", 12), ("dline", "30m", 6), ("dline", "15m", 3)]
FIRST = date(2020, 1, 1)


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    return date(d.year + y, m + 1, 1)


def month_files(src: str, symbol: str, interval: str, lo: date, hi: date) -> list[str]:
    """Monthly files for months in [lo, hi) and daily files dated in [lo, hi)."""
    out = []
    for path in glob.glob(os.path.join(src, f"{symbol}-{interval}-*.csv")):
        stamp = os.path.basename(path)[len(f"{symbol}-{interval}-"):-4]
        if len(stamp) == 7:
            d = date(int(stamp[:4]), int(stamp[5:7]), 1)
        else:
            d = date.fromisoformat(stamp)
        if lo <= d < hi:
            out.append(path)
    return out


def main() -> None:
    data, symbols, last = sys.argv[1], sys.argv[2].split(","), date.fromisoformat(sys.argv[3])
    end = add_months(date(last.year, last.month, 1), 1)
    manifest_path = os.path.join(data, "fw_manifest.json")
    manifest = json.load(open(manifest_path)) if os.path.exists(manifest_path) else {}
    for symbol in symbols:
        for mode, tf, size in KINDS:
            lo = FIRST
            while lo < end:
                hi = min(add_months(lo, size), end)
                own = month_files(os.path.join(data, "klines"), symbol, tf, lo, hi)
                if own:
                    job = f"{mode}_{tf}_{lo.isoformat()[:7]}"
                    cdir = os.path.join(data, "chunks", symbol, job)
                    os.makedirs(cdir, exist_ok=True)
                    a, b = add_months(lo, -2), add_months(hi, 1)
                    links = month_files(os.path.join(data, "klines"), symbol, tf, a, b)
                    if mode == "dline":
                        links += month_files(os.path.join(data, "klines"), symbol, HTF[tf], a, b)
                    else:
                        links += month_files(os.path.join(data, "klines1m"), symbol, "1m", a, b)
                    for path in links:
                        target = os.path.join(cdir, os.path.basename(path))
                        if not os.path.exists(target):
                            os.symlink(path, target)
                    out = os.path.join(data, "out", f"fw_{mode}_{symbol}_{tf}_{lo.isoformat()[:7]}.json")
                    manifest[os.path.basename(out)] = {"symbol": symbol, "mode": mode, "tf": tf,
                                                       "own_from": lo.isoformat(), "own_to": hi.isoformat()}
                    if not os.path.exists(out):
                        print(mode, cdir, out, symbol, tf)
                lo = hi
    json.dump(manifest, open(manifest_path, "w"), indent=0, sort_keys=True)


if __name__ == "__main__":
    main()

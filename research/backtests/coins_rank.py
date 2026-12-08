"""Combined ranking of every coin x strategy row run through the solxrp_* scripts (research only).

Same selection and statistics as ``solxrp_analyze.py`` and the 7 Dec verdict rule:
keep = avg R/trade >= +0.10, positive in >= 2 of the 3 yearly blocks, >= 40 trades;
weak = avg R/trade < +0.02; watch = the rest.

It also says how many rows luck alone would put on top. Under "no edge", a row's average is
about as likely to land above zero as below, about 16% land more than one standard error above
zero and about 2% more than two. For "keep" the script measures it: each row's trades are shifted
so their average is exactly zero, resampled with replacement (same count, year labels kept),
and the keep rule is applied to each resample.

Usage: python -I coins_rank.py <data_root>:<SYM,SYM,...> [<data_root>:<SYM,...> ...]
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np  # noqa: E402
import solxrp_analyze as A  # noqa: E402

REPS = 2000


def verdict(avg, n, pos_years):
    if avg >= 0.10 and pos_years >= 2 and n >= 40:
        return "keep"
    return "weak" if avg < 0.02 else "watch"


def main() -> None:
    rows, rng = [], np.random.default_rng(20261208)
    for spec in sys.argv[1:]:
        root, coins = spec.rsplit(":", 1)
        for coin in coins.split(","):
            for label, family, tf, stage, stop, trend in A.CONFIGS:
                t = A.series(root, family, coin, tf, stage, stop, trend) or []
                if not t:
                    continue
                r = np.array([x[2] for x in t])
                yr = np.array([next(i for i, (_, lo, hi) in enumerate(A.YEARS) if lo <= x[0] < hi)
                               for x in t])
                s = A.stats(t)
                pos = sum(r[yr == i].sum() > 0 for i in range(3))
                z = r - r.mean()
                keep_null = 0
                for _ in range(REPS):
                    k = rng.integers(0, len(z), len(z))
                    zz, yy = z[k], yr[k]
                    p = sum(zz[yy == i].sum() > 0 for i in range(3))
                    keep_null += verdict(zz.mean(), len(zz), p) == "keep"
                rows.append({"coin": coin[:-4], "label": label, **s, "pos": pos,
                             "years": [r[yr == i].sum() for i in range(3)],
                             "v": verdict(s["avg"], s["n"], pos), "p_keep_null": keep_null / REPS})
    rows.sort(key=lambda x: -x["tot"])
    print("| Rank | Coin | Strategy | Trades | Net R | R/trade (±1 SE) | "
          + " | ".join(y[0] for y in A.YEARS) + " | Verdict |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for i, x in enumerate(rows, 1):
        print(f"| {i} | {x['coin']} | {x['label']} | {x['n']} | {x['tot']:+.1f} | "
              f"{x['avg']:+.3f} (±{x['se']:.2f}) | " + " | ".join(f"{v:+.1f}" for v in x["years"])
              + f" | {x['v']} |")
    n = len(rows)
    z = np.array([x["avg"] / x["se"] if x["se"] > 0 else 0.0 for x in rows])
    print(f"\nRows: {n}. Positive: {sum(x['tot'] > 0 for x in rows)} "
          f"(luck alone: about {n * 0.5:.0f}). "
          f"At least 1 standard error above zero: {(z >= 1).sum()} (luck alone: about {n * 0.159:.0f}). "
          f"At least 2 standard errors above zero: {(z >= 2).sum()} (luck alone: about {n * 0.023:.1f}). "
          f"'keep': {sum(x['v'] == 'keep' for x in rows)} "
          f"(luck alone, measured: about {sum(x['p_keep_null'] for x in rows):.1f}).")
    print(f"Net R over all rows: {sum(x['tot'] for x in rows):+.1f} on {sum(x['n'] for x in rows)} trades.")


if __name__ == "__main__":
    main()

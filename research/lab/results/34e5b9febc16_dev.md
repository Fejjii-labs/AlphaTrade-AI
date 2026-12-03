# stop-struct-range on dev: FAIL the dev bar

Hypothesis: Trailing the stop to structure formed during the trade gives back less of the move on trades that reach TP2/TP3 and then reverse, while staying far enough from price not to cut many winners short.

Candidate hash `34e5b9febc16`; set `ef7c37ad19a1`; 1128 trades in the set; judged at 3 bps.

Failed because: diff -0.0230R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | -0.003 | -0.021 | -0.018 | -0.053 to +0.016 | -3.2 | -24.0 | 36.3 | 47.7 | 39.9% | 52.5% | 1128->1128 |
| 3 | -0.034 | -0.057 | -0.023 | -0.058 to +0.012 | -38.3 | -64.2 | 56.1 | 86.2 | 39.9% | 52.5% | 1128->1128 |
| 5 | -0.055 | -0.076 | -0.022 | -0.057 to +0.014 | -61.6 | -85.9 | 78.4 | 107.0 | 39.9% | 52.5% | 1128->1128 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 143 of 678 baseline losers, +132.1R; flipped to no loss: 142; made worse: 0 (+0.0R)
- winners broken: 118 of 450 baseline winners, -169.4R; improved: 30 (+11.2R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 482 | -0.032 | -0.050 | -0.018 | -8.9 | +0 |
| 2024-11..2025-10 | 646 | -0.036 | -0.062 | -0.026 | -17.1 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 177 | +0.015 | -0.091 | -0.106 | -18.8 | +0 |
| ETHUSDT | 264 | +0.119 | +0.080 | -0.038 | -10.2 | +0 |
| HYPEUSDT | 70 | -0.272 | -0.225 | +0.048 | +3.3 | +0 |
| TAOUSDT | 313 | -0.063 | -0.083 | -0.020 | -6.2 | +0 |
| ZECUSDT | 304 | -0.110 | -0.091 | +0.019 | +5.8 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 379 | -0.008 | -0.008 | +0.000 | +0.0 | +0 |
| nested | 749 | -0.047 | -0.082 | -0.035 | -26.0 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 416 | -0.055 | -0.100 | -0.045 | -18.8 | +0 |
| 1h | 500 | -0.008 | -0.027 | -0.019 | -9.3 | +0 |
| 30m | 212 | -0.054 | -0.044 | +0.010 | +2.1 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 10 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

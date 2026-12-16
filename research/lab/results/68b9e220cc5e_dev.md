# stop-be-at-1r on dev: FAIL the dev bar

Hypothesis: Many losers first run at least +1R; moving the stop to break-even once price trades +1R should save them without waiting for TP1.

Candidate hash `68b9e220cc5e`; set `ef7c37ad19a1`; 1128 trades in the set; judged at 3 bps.

Failed because: diff -0.0410R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | -0.003 | -0.040 | -0.037 | -0.082 to +0.007 | -3.2 | -45.5 | 36.3 | 67.5 | 39.9% | 48.9% | 1128->1128 |
| 3 | -0.034 | -0.075 | -0.041 | -0.086 to +0.004 | -38.3 | -84.5 | 56.1 | 104.8 | 39.9% | 45.7% | 1128->1128 |
| 5 | -0.055 | -0.097 | -0.042 | -0.088 to +0.003 | -61.6 | -109.3 | 78.4 | 127.0 | 39.9% | 45.2% | 1128->1128 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 139 of 678 baseline losers, +137.8R; flipped to no loss: 93; made worse: 0 (+0.0R)
- winners broken: 114 of 450 baseline winners, -196.4R; improved: 33 (+12.4R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 482 | -0.032 | -0.088 | -0.056 | -27.1 | +0 |
| 2024-11..2025-10 | 646 | -0.036 | -0.065 | -0.030 | -19.2 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 177 | +0.015 | -0.152 | -0.167 | -29.5 | +0 |
| ETHUSDT | 264 | +0.119 | +0.033 | -0.086 | -22.6 | +0 |
| HYPEUSDT | 70 | -0.272 | -0.204 | +0.069 | +4.8 | +0 |
| TAOUSDT | 313 | -0.063 | -0.089 | -0.025 | -8.0 | +0 |
| ZECUSDT | 304 | -0.110 | -0.080 | +0.030 | +9.1 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 379 | -0.008 | -0.052 | -0.043 | -16.4 | +0 |
| nested | 749 | -0.047 | -0.087 | -0.040 | -29.9 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 416 | -0.055 | -0.105 | -0.050 | -21.0 | +0 |
| 1h | 500 | -0.008 | -0.051 | -0.043 | -21.3 | +0 |
| 30m | 212 | -0.054 | -0.073 | -0.019 | -4.0 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 5 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

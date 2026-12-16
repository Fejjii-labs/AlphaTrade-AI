# stop-struct-no-be-swing-from-tp2 on dev: FAIL the dev bar

Hypothesis: The break-even after TP1 costs more Nested winners than it saves losers, so no break-even and a structure stop from TP2 on should beat both the live trial and S1.

Candidate hash `fc7429c4bd1e`; set `ef7c37ad19a1`; 1128 trades in the set; judged at 3 bps.

Failed because: diff +0.0006R < 0.05R per trade; better in 1 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | -0.003 | -0.002 | +0.001 | -0.004 to +0.005 | -3.2 | -2.5 | 36.3 | 35.5 | 39.9% | 39.9% | 1128->1128 |
| 3 | -0.034 | -0.033 | +0.001 | -0.004 to +0.005 | -38.3 | -37.5 | 56.1 | 55.8 | 39.9% | 39.9% | 1128->1128 |
| 5 | -0.055 | -0.054 | +0.001 | -0.004 to +0.005 | -61.6 | -60.9 | 78.4 | 78.0 | 39.9% | 39.9% | 1128->1128 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 0 of 678 baseline losers, +0.0R; flipped to no loss: 0; made worse: 0 (+0.0R)
- winners broken: 7 of 450 baseline winners, -4.8R; improved: 12 (+5.5R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 482 | -0.032 | -0.034 | -0.002 | -1.0 | +0 |
| 2024-11..2025-10 | 646 | -0.036 | -0.033 | +0.003 | +1.7 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 177 | +0.015 | +0.016 | +0.001 | +0.1 | +0 |
| ETHUSDT | 264 | +0.119 | +0.121 | +0.002 | +0.4 | +0 |
| HYPEUSDT | 70 | -0.272 | -0.261 | +0.011 | +0.8 | +0 |
| TAOUSDT | 313 | -0.063 | -0.067 | -0.004 | -1.3 | +0 |
| ZECUSDT | 304 | -0.110 | -0.108 | +0.002 | +0.7 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 379 | -0.008 | -0.008 | +0.000 | +0.0 | +0 |
| nested | 749 | -0.047 | -0.046 | +0.001 | +0.7 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 416 | -0.055 | -0.051 | +0.003 | +1.3 | +0 |
| 1h | 500 | -0.008 | -0.008 | -0.000 | -0.2 | +0 |
| 30m | 212 | -0.054 | -0.057 | -0.002 | -0.4 | +0 |

Better in 1 of 2 scored periods. Multiple testing: 11 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

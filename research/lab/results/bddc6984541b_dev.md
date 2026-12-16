# legs-front-loaded on dev: FAIL the dev bar

Hypothesis: Selling more early (30% at TP1, 40% at TP2, 20% at TP3) banks more of the move before reversals, lowering the loss on trades that fail later.

Candidate hash `bddc6984541b`; set `ef7c37ad19a1`; 1128 trades in the set; judged at 3 bps.

Failed because: diff -0.0087R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | -0.003 | -0.013 | -0.011 | -0.027 to +0.006 | -3.2 | -15.1 | 36.3 | 42.3 | 39.9% | 39.4% | 1128->1080 |
| 3 | -0.034 | -0.043 | -0.009 | -0.025 to +0.008 | -38.3 | -48.0 | 56.1 | 67.0 | 39.9% | 39.4% | 1128->1080 |
| 5 | -0.055 | -0.062 | -0.007 | -0.024 to +0.009 | -61.6 | -69.9 | 78.4 | 87.9 | 39.9% | 39.4% | 1128->1080 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 160 of 678 baseline losers, +60.3R; flipped to no loss: 23; made worse: 0 (+0.0R)
- winners broken: 348 of 450 baseline winners, -88.4R; improved: 102 (+18.3R)
- skipped: 23 losers (+23.9R), 25 winners (-29.3R); reasons: {'live_checks': 48}
- trade count change: -48

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 482 | -0.032 | -0.042 | -0.010 | -5.0 | -18 |
| 2024-11..2025-10 | 646 | -0.036 | -0.043 | -0.007 | -4.7 | -30 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 177 | +0.015 | -0.004 | -0.020 | -3.5 | -12 |
| ETHUSDT | 264 | +0.119 | +0.080 | -0.039 | -10.3 | -7 |
| HYPEUSDT | 70 | -0.272 | -0.239 | +0.033 | +2.3 | -1 |
| TAOUSDT | 313 | -0.063 | -0.083 | -0.019 | -6.1 | -16 |
| ZECUSDT | 304 | -0.110 | -0.085 | +0.025 | +7.7 | -12 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 379 | -0.008 | -0.011 | -0.003 | -1.1 | +0 |
| nested | 749 | -0.047 | -0.058 | -0.012 | -8.7 | -48 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 416 | -0.055 | -0.081 | -0.027 | -11.1 | -24 |
| 1h | 500 | -0.008 | -0.008 | +0.000 | +0.0 | -7 |
| 30m | 212 | -0.054 | -0.049 | +0.006 | +1.2 | -17 |

Better in 0 of 2 scored periods. Multiple testing: 3 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

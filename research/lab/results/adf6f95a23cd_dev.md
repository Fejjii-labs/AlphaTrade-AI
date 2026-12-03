# runner-atr-trail on dev: FAIL the dev bar

Hypothesis: B (PREREG_exit_ideas_2026-12-03): after the last target the Nested runner trails 3 x ATR(14) of the trigger chart from the best price since entry, so it stays in trends instead of a noise-sized 5-candle trail.

Candidate hash `adf6f95a23cd`; set `ef7c37ad19a1`; 1128 trades in the set; judged at 3 bps.

Failed because: diff +0.0022R < 0.05R per trade

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | -0.003 | -0.001 | +0.002 | -0.002 to +0.006 | -3.2 | -0.8 | 36.3 | 37.3 | 39.9% | 39.9% | 1128->1128 |
| 3 | -0.034 | -0.032 | +0.002 | -0.002 to +0.006 | -38.3 | -35.8 | 56.1 | 54.4 | 39.9% | 39.9% | 1128->1128 |
| 5 | -0.055 | -0.052 | +0.002 | -0.002 to +0.006 | -61.6 | -59.2 | 78.4 | 76.7 | 39.9% | 39.9% | 1128->1128 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 0 of 678 baseline losers, +0.0R; flipped to no loss: 0; made worse: 0 (+0.0R)
- winners broken: 150 of 450 baseline winners, -9.8R; improved: 101 (+12.2R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 482 | -0.032 | -0.030 | +0.002 | +1.0 | +0 |
| 2024-11..2025-10 | 646 | -0.036 | -0.033 | +0.002 | +1.5 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 177 | +0.015 | +0.011 | -0.005 | -0.8 | +0 |
| ETHUSDT | 264 | +0.119 | +0.126 | +0.007 | +1.9 | +0 |
| HYPEUSDT | 70 | -0.272 | -0.273 | -0.000 | -0.0 | +0 |
| TAOUSDT | 313 | -0.063 | -0.064 | -0.000 | -0.2 | +0 |
| ZECUSDT | 304 | -0.110 | -0.105 | +0.005 | +1.5 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 379 | -0.008 | -0.008 | +0.000 | +0.0 | +0 |
| nested | 749 | -0.047 | -0.044 | +0.003 | +2.4 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 416 | -0.055 | -0.052 | +0.002 | +1.0 | +0 |
| 1h | 500 | -0.008 | -0.006 | +0.002 | +0.9 | +0 |
| 30m | 212 | -0.054 | -0.052 | +0.003 | +0.6 | +0 |

Better in 2 of 2 scored periods. Multiple testing: 19 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

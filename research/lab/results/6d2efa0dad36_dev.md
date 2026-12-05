# stop-struct-step-lock on dev: FAIL the dev bar

Hypothesis: Trailing the stop to structure formed during the trade gives back less of the move on trades that reach TP2/TP3 and then reverse, while staying far enough from price not to cut many winners short.

Candidate hash `f1b81ea48562`; set `deda70d865ee`; 795 trades in the set; judged at 3 bps.

Failed because: diff -0.0486R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.038 | -0.004 | -0.042 | -0.089 to +0.006 | +30.2 | -3.0 | 27.5 | 46.9 | 37.4% | 52.7% | 795->795 |
| 3 | +0.010 | -0.038 | -0.049 | -0.097 to +0.000 | +8.3 | -30.3 | 34.6 | 60.5 | 37.4% | 52.7% | 795->795 |
| 5 | -0.008 | -0.056 | -0.048 | -0.097 to +0.001 | -6.3 | -44.6 | 42.6 | 68.7 | 37.4% | 52.6% | 795->795 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 122 of 498 baseline losers, +112.5R; flipped to no loss: 122; made worse: 0 (+0.0R)
- winners broken: 124 of 297 baseline winners, -162.1R; improved: 36 (+11.0R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 330 | -0.053 | -0.110 | -0.057 | -18.7 | +0 |
| 2024-11..2025-10 | 465 | +0.056 | +0.013 | -0.043 | -19.9 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | -0.062 | -0.156 | -20.3 | +0 |
| ETHUSDT | 169 | +0.029 | +0.009 | -0.019 | -3.3 | +0 |
| HYPEUSDT | 58 | -0.301 | -0.186 | +0.114 | +6.6 | +0 |
| TAOUSDT | 220 | +0.096 | +0.017 | -0.079 | -17.4 | +0 |
| ZECUSDT | 218 | -0.057 | -0.077 | -0.020 | -4.3 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.139 | +0.000 | +0.0 | +0 |
| nested | 651 | -0.018 | -0.077 | -0.059 | -38.6 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 268 | +0.013 | -0.046 | -0.060 | -16.0 | +0 |
| 1h | 285 | +0.080 | +0.026 | -0.054 | -15.4 | +0 |
| 30m | 242 | -0.075 | -0.105 | -0.030 | -7.3 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 26 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

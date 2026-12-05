# stop-struct-swing-htf on dev: FAIL the dev bar

Hypothesis: Trailing the stop to structure formed during the trade gives back less of the move on trades that reach TP2/TP3 and then reverse, while staying far enough from price not to cut many winners short.

Candidate hash `5e80be129058`; set `deda70d865ee`; 795 trades in the set; judged at 3 bps.

Failed because: diff -0.0421R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.038 | +0.002 | -0.036 | -0.082 to +0.011 | +30.2 | +1.9 | 27.5 | 43.0 | 37.4% | 52.7% | 795->795 |
| 3 | +0.010 | -0.032 | -0.042 | -0.090 to +0.005 | +8.3 | -25.2 | 34.6 | 56.6 | 37.4% | 52.7% | 795->795 |
| 5 | -0.008 | -0.050 | -0.042 | -0.089 to +0.006 | -6.3 | -39.5 | 42.6 | 64.9 | 37.4% | 52.6% | 795->795 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 122 of 498 baseline losers, +112.5R; flipped to no loss: 122; made worse: 0 (+0.0R)
- winners broken: 100 of 297 baseline winners, -152.2R; improved: 18 (+6.3R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 330 | -0.053 | -0.100 | -0.047 | -15.5 | +0 |
| 2024-11..2025-10 | 465 | +0.056 | +0.017 | -0.039 | -17.9 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | -0.065 | -0.159 | -20.6 | +0 |
| ETHUSDT | 169 | +0.029 | +0.006 | -0.022 | -3.8 | +0 |
| HYPEUSDT | 58 | -0.301 | -0.185 | +0.116 | +6.7 | +0 |
| TAOUSDT | 220 | +0.096 | +0.039 | -0.057 | -12.5 | +0 |
| ZECUSDT | 218 | -0.057 | -0.072 | -0.015 | -3.3 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.139 | +0.000 | +0.0 | +0 |
| nested | 651 | -0.018 | -0.069 | -0.051 | -33.4 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 268 | +0.013 | -0.036 | -0.049 | -13.2 | +0 |
| 1h | 285 | +0.080 | +0.028 | -0.052 | -14.9 | +0 |
| 30m | 242 | -0.075 | -0.097 | -0.022 | -5.3 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 26 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

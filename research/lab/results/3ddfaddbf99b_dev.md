# stop-struct-range on dev: FAIL the dev bar

Hypothesis: Trailing the stop to structure formed during the trade gives back less of the move on trades that reach TP2/TP3 and then reverse, while staying far enough from price not to cut many winners short.

Candidate hash `34e5b9febc16`; set `deda70d865ee`; 795 trades in the set; judged at 3 bps.

Failed because: diff -0.0405R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.038 | +0.004 | -0.034 | -0.080 to +0.012 | +30.2 | +3.4 | 27.5 | 42.5 | 37.4% | 52.7% | 795->795 |
| 3 | +0.010 | -0.030 | -0.040 | -0.088 to +0.007 | +8.3 | -23.9 | 34.6 | 56.1 | 37.4% | 52.7% | 795->795 |
| 5 | -0.008 | -0.048 | -0.040 | -0.088 to +0.007 | -6.3 | -38.3 | 42.6 | 64.5 | 37.4% | 52.6% | 795->795 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 122 of 498 baseline losers, +112.7R; flipped to no loss: 122; made worse: 0 (+0.0R)
- winners broken: 100 of 297 baseline winners, -151.7R; improved: 19 (+6.8R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 330 | -0.053 | -0.099 | -0.046 | -15.1 | +0 |
| 2024-11..2025-10 | 465 | +0.056 | +0.019 | -0.037 | -17.1 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | -0.063 | -0.157 | -20.5 | +0 |
| ETHUSDT | 169 | +0.029 | +0.009 | -0.020 | -3.3 | +0 |
| HYPEUSDT | 58 | -0.301 | -0.182 | +0.119 | +6.9 | +0 |
| TAOUSDT | 220 | +0.096 | +0.040 | -0.056 | -12.3 | +0 |
| ZECUSDT | 218 | -0.057 | -0.071 | -0.014 | -3.0 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.139 | +0.000 | +0.0 | +0 |
| nested | 651 | -0.018 | -0.068 | -0.049 | -32.2 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 268 | +0.013 | -0.035 | -0.049 | -13.0 | +0 |
| 1h | 285 | +0.080 | +0.030 | -0.051 | -14.4 | +0 |
| 30m | 242 | -0.075 | -0.095 | -0.020 | -4.7 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 26 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

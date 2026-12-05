# tp1-30-minus-half on dev: FAIL the dev bar

Hypothesis: V4 (PREREG_stop_after_tp1_2026-12-04): banking 30% at TP1 (TP2 leg 15 points smaller) plus a -0.5R stop after TP1 makes a trade that reached TP1 close to break-even in the worst case, at the cost of less exposure to TP2.

Candidate hash `de16af02ff50`; set `ef7c37ad19a1`; 1128 trades in the set; judged at 3 bps.

Failed because: diff +0.0235R < 0.05R per trade

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | -0.003 | +0.017 | +0.020 | -0.021 to +0.060 | -3.2 | +18.8 | 36.3 | 29.7 | 39.9% | 34.5% | 1128->952 |
| 3 | -0.034 | -0.010 | +0.023 | -0.017 to +0.064 | -38.3 | -11.8 | 56.1 | 41.3 | 39.9% | 33.7% | 1128->952 |
| 5 | -0.055 | -0.029 | +0.026 | -0.014 to +0.067 | -61.6 | -32.2 | 78.4 | 53.7 | 39.9% | 33.4% | 1128->952 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 218 of 678 baseline losers, +178.5R; flipped to no loss: 108; made worse: 0 (+0.0R)
- winners broken: 394 of 450 baseline winners, -200.8R; improved: 56 (+48.7R)
- skipped: 108 losers (+110.8R), 68 winners (-83.3R); reasons: {'live_checks': 176}
- trade count change: -176

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 482 | -0.032 | -0.001 | +0.030 | +14.6 | -74 |
| 2024-11..2025-10 | 646 | -0.036 | -0.017 | +0.018 | +11.9 | -102 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 177 | +0.015 | +0.018 | +0.002 | +0.4 | -34 |
| ETHUSDT | 264 | +0.119 | +0.115 | -0.003 | -0.9 | -34 |
| HYPEUSDT | 70 | -0.272 | -0.206 | +0.066 | +4.6 | -11 |
| TAOUSDT | 313 | -0.063 | -0.049 | +0.014 | +4.3 | -49 |
| ZECUSDT | 304 | -0.110 | -0.051 | +0.059 | +18.0 | -48 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 379 | -0.008 | +0.028 | +0.037 | +13.9 | +0 |
| nested | 749 | -0.047 | -0.030 | +0.017 | +12.6 | -176 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 416 | -0.055 | -0.064 | -0.009 | -3.9 | -96 |
| 1h | 500 | -0.008 | +0.026 | +0.034 | +16.9 | -23 |
| 30m | 212 | -0.054 | +0.009 | +0.063 | +13.4 | -57 |

Better in 2 of 2 scored periods. Multiple testing: 25 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

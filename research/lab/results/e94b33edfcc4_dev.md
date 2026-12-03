# filter-opposing-level-1r on dev: FAIL the dev bar

Hypothesis: A trade whose first target is blocked by a 4h swing level closer than 1R rarely reaches TP1, so skipping those trades removes losers.

Candidate hash `e94b33edfcc4`; set `ef7c37ad19a1`; 1128 trades in the set; judged at 3 bps.

Failed because: diff +0.0226R < 0.05R per trade

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | -0.003 | +0.004 | +0.007 | -0.051 to +0.066 | -3.2 | +5.0 | 36.3 | 26.3 | 39.9% | 40.4% | 1128->565 |
| 3 | -0.034 | -0.011 | +0.023 | -0.036 to +0.081 | -38.3 | -12.8 | 56.1 | 35.3 | 39.9% | 40.4% | 1128->565 |
| 5 | -0.055 | -0.022 | +0.033 | -0.026 to +0.092 | -61.6 | -24.6 | 78.4 | 43.9 | 39.9% | 40.4% | 1128->565 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 341 of 678 baseline losers, +363.2R; flipped to no loss: 341; made worse: 0 (+0.0R)
- winners broken: 222 of 450 baseline winners, -337.7R; improved: 0 (+0.0R)
- skipped: 341 losers (+363.2R), 222 winners (-337.7R); reasons: {'filter_opposing_level': 563}
- trade count change: -563

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 482 | -0.032 | -0.017 | +0.015 | +7.3 | -246 |
| 2024-11..2025-10 | 646 | -0.036 | -0.007 | +0.028 | +18.2 | -317 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 177 | +0.015 | +0.025 | +0.010 | +1.8 | -83 |
| ETHUSDT | 264 | +0.119 | +0.058 | -0.060 | -16.0 | -142 |
| HYPEUSDT | 70 | -0.272 | -0.135 | +0.138 | +9.6 | -31 |
| TAOUSDT | 313 | -0.063 | -0.045 | +0.018 | +5.7 | -161 |
| ZECUSDT | 304 | -0.110 | -0.030 | +0.080 | +24.3 | -146 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 379 | -0.008 | +0.038 | +0.047 | +17.7 | -200 |
| nested | 749 | -0.047 | -0.036 | +0.010 | +7.8 | -363 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 416 | -0.055 | -0.058 | -0.004 | -1.6 | -195 |
| 1h | 500 | -0.008 | +0.028 | +0.036 | +18.2 | -260 |
| 30m | 212 | -0.054 | -0.013 | +0.042 | +8.9 | -108 |

Better in 2 of 2 scored periods. Multiple testing: 1 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

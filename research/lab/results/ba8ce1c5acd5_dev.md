# legs-15-40-20-25 on dev: FAIL the dev bar

Hypothesis: Owner exit study (c2), 8 Dec 2026: legs 15/40/20 with a 25% runner (10 points moved from TP2 to the runner); on dev v2 the median winner went 5.3R before the stop against a median TP3 of 2.6R and 53% of winners reached 5R, so more of a winner's move lies beyond TP3 than the 15% runner keeps.

Candidate hash `ace11bb74c3f`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff +0.0477R < 0.05R per trade

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | +0.075 | +0.042 | +0.003 to +0.080 | +26.1 | +59.1 | 30.4 | 28.3 | 37.2% | 37.3% | 791->611 |
| 3 | +0.005 | +0.053 | +0.048 | +0.009 to +0.086 | +4.2 | +42.0 | 37.5 | 30.5 | 37.2% | 37.0% | 791->611 |
| 5 | -0.013 | +0.039 | +0.052 | +0.013 to +0.090 | -10.3 | +30.6 | 45.5 | 31.9 | 37.2% | 36.8% | 791->611 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 116 of 497 baseline losers, +118.8R; flipped to no loss: 116; made worse: 0 (+0.0R)
- winners broken: 201 of 294 baseline winners, -97.4R; improved: 93 (+16.3R)
- skipped: 116 losers (+118.8R), 64 winners (-82.4R); reasons: {'live_checks': 180}
- trade count change: -180

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.021 | +0.042 | +13.6 | -76 |
| 2024-11..2025-10 | 463 | +0.053 | +0.105 | +0.052 | +24.1 | -104 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.136 | +0.042 | +5.5 | -39 |
| ETHUSDT | 169 | +0.029 | +0.068 | +0.039 | +6.6 | -36 |
| HYPEUSDT | 56 | -0.332 | -0.290 | +0.042 | +2.3 | -10 |
| TAOUSDT | 218 | +0.084 | +0.115 | +0.031 | +6.7 | -47 |
| ZECUSDT | 218 | -0.057 | +0.019 | +0.076 | +16.5 | -48 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.128 | -0.012 | -1.7 | +0 |
| nested | 647 | -0.024 | +0.036 | +0.061 | +39.4 | -180 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | +0.060 | +0.058 | +15.2 | -71 |
| 1h | 285 | +0.080 | +0.090 | +0.010 | +2.9 | -37 |
| 30m | 243 | -0.079 | +0.001 | +0.081 | +19.6 | -72 |

Better in 2 of 2 scored periods. Multiple testing: 54 dev trials so far (38 distinct candidates; one re-run on another trade set counts again; 28 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

# skip-coins-zec-hype on dev: FAIL the dev bar

Hypothesis: ZEC and HYPE lost money on both trade-set versions (v1 -0.110 and -0.302 R per trade, v2 -0.057 and -0.332), so skipping every trade on these two coins should remove a losing pocket without touching the coins that make money.

Candidate hash `7609d57d2ac9`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff +0.0393R < 0.05R per trade

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | +0.063 | +0.030 | -0.027 to +0.087 | +26.1 | +50.1 | 30.4 | 20.2 | 37.2% | 39.7% | 791->517 |
| 3 | +0.005 | +0.045 | +0.039 | -0.018 to +0.096 | +4.2 | +35.3 | 37.5 | 24.3 | 37.2% | 39.7% | 791->517 |
| 5 | -0.013 | +0.032 | +0.045 | -0.012 to +0.103 | -10.3 | +25.5 | 45.5 | 27.4 | 37.2% | 39.7% | 791->517 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 185 of 497 baseline losers, +187.7R; flipped to no loss: 185; made worse: 0 (+0.0R)
- winners broken: 89 of 294 baseline winners, -156.6R; improved: 0 (+0.0R)
- skipped: 185 losers (+187.7R), 89 winners (-156.6R); reasons: {'skip_symbols': 274}
- trade count change: -274

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.014 | +0.048 | +15.8 | -89 |
| 2024-11..2025-10 | 463 | +0.053 | +0.086 | +0.033 | +15.2 | -185 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.094 | +0.000 | +0.0 | +0 |
| ETHUSDT | 169 | +0.029 | +0.029 | +0.000 | +0.0 | +0 |
| HYPEUSDT | 56 | -0.332 | +0.000 | +0.332 | +18.6 | -56 |
| TAOUSDT | 218 | +0.084 | +0.084 | +0.000 | +0.0 | +0 |
| ZECUSDT | 218 | -0.057 | +0.000 | +0.057 | +12.5 | -218 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.155 | +0.015 | +2.2 | -54 |
| nested | 647 | -0.024 | +0.020 | +0.045 | +28.9 | -220 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | +0.004 | +0.001 | +0.4 | -84 |
| 1h | 285 | +0.080 | +0.080 | -0.000 | -0.0 | -93 |
| 30m | 243 | -0.079 | +0.047 | +0.126 | +30.7 | -97 |

Better in 2 of 2 scored periods. Multiple testing: 51 dev trials so far (35 distinct candidates; one re-run on another trade set counts again; 25 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

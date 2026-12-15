# limit-skip-30m-n1h-trend on holdout: PASS the holdout bar

Hypothesis: Nested enters with the resting limit at the signal close, Nested 30m setups are not taken (the only Nested timeframe that lost on dev in both years) and Nested 1h is taken only with the 4h trend, the rule Nested 15m already follows live; the limit keeps its fee saving on the trades that remain.

Candidate hash `9e8ac66d6751`; set `481647ac3bc4`; 980 trades in the set; judged at 3 bps.

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | -0.150 | -0.102 | +0.048 | +0.002 to +0.094 | -147.3 | -100.3 | 148.5 | 108.5 | 32.1% | 30.1% | 980->637 |
| 3 | -0.177 | -0.112 | +0.064 | +0.018 to +0.111 | -173.4 | -110.2 | 174.2 | 118.0 | 32.1% | 30.1% | 980->637 |
| 5 | -0.195 | -0.119 | +0.075 | +0.029 to +0.122 | -190.8 | -116.9 | 191.3 | 124.3 | 32.1% | 30.1% | 980->637 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 501 of 665 baseline losers, +237.6R; flipped to no loss: 220; made worse: 0 (+0.0R)
- winners broken: 124 of 315 baseline winners, -180.4R; improved: 142 (+6.0R)
- skipped: 220 losers (+226.3R), 123 winners (-180.4R); reasons: {'skip_timeframes': 285, 'filter_trend_4h': 54, 'live_checks': 3, 'limit_not_filled': 1}
- trade count change: -343

Entry extension: entry detail `86271704a271`.

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2020 | 257 | -0.186 | -0.102 | +0.084 | +21.6 | -88 |
| 2021 | 341 | -0.153 | -0.102 | +0.051 | +17.3 | -107 |
| 2022 | 276 | -0.145 | -0.087 | +0.058 | +16.0 | -115 |
| 2023-01..2023-10 | 106 | -0.317 | -0.238 | +0.079 | +8.3 | -33 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 263 | -0.236 | -0.125 | +0.111 | +29.1 | -100 |
| ETHUSDT | 381 | -0.180 | -0.098 | +0.082 | +31.1 | -124 |
| ZECUSDT | 336 | -0.128 | -0.119 | +0.009 | +2.9 | -119 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 213 | -0.236 | -0.236 | +0.000 | +0.0 | +0 |
| nested | 767 | -0.161 | -0.078 | +0.082 | +63.2 | -343 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 306 | -0.189 | -0.148 | +0.041 | +12.4 | -4 |
| 1h | 389 | -0.193 | -0.167 | +0.026 | +10.2 | -54 |
| 30m | 285 | -0.142 | +0.000 | +0.142 | +40.5 | -285 |

Better in 4 of 4 scored periods. Multiple testing: 71 dev trials so far (55 distinct candidates; one re-run on another trade set counts again; 0 on this set) and 4 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.10 false holdout passes by now.

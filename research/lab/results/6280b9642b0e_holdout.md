# limit-skip-zec-hype on holdout: PASS the holdout bar

Hypothesis: Nested enters with the resting limit at the signal close (8 Dec, +17.4R from lower fees, better on every coin) and no trade is taken on ZEC or HYPE (7 Dec, +31.1R, the only coins negative on both set versions); the two act on different trades and different costs, so together they should clear the bar where each alone did not.

Candidate hash `b752ab954d01`; set `481647ac3bc4`; 980 trades in the set; judged at 3 bps.

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | -0.150 | -0.106 | +0.044 | -0.005 to +0.093 | -147.3 | -104.2 | 148.5 | 110.4 | 32.1% | 31.5% | 980->638 |
| 3 | -0.177 | -0.116 | +0.061 | +0.012 to +0.110 | -173.4 | -113.5 | 174.2 | 119.0 | 32.1% | 31.5% | 980->638 |
| 5 | -0.195 | -0.122 | +0.073 | +0.023 to +0.122 | -190.8 | -119.6 | 191.3 | 124.7 | 32.1% | 31.5% | 980->638 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 567 of 665 baseline losers, +243.2R; flipped to no loss: 228; made worse: 0 (+0.0R)
- winners broken: 115 of 315 baseline winners, -190.4R; improved: 173 (+7.2R)
- skipped: 228 losers (+229.2R), 114 winners (-190.4R); reasons: {'live_checks': 3, 'skip_symbols': 336, 'limit_not_filled': 3}
- trade count change: -342

Entry extension: entry detail `86271704a271`.

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2020 | 257 | -0.186 | -0.045 | +0.141 | +36.1 | -105 |
| 2021 | 341 | -0.153 | -0.151 | +0.002 | +0.6 | -110 |
| 2022 | 276 | -0.145 | -0.133 | +0.012 | +3.2 | -84 |
| 2023-01..2023-10 | 106 | -0.317 | -0.128 | +0.189 | +20.0 | -43 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 263 | -0.236 | -0.206 | +0.030 | +7.9 | -1 |
| ETHUSDT | 381 | -0.180 | -0.156 | +0.024 | +9.0 | -5 |
| ZECUSDT | 336 | -0.128 | +0.000 | +0.128 | +42.9 | -336 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 213 | -0.236 | -0.165 | +0.070 | +15.0 | -88 |
| nested | 767 | -0.161 | -0.102 | +0.059 | +45.0 | -254 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 306 | -0.189 | -0.072 | +0.117 | +35.9 | -101 |
| 1h | 389 | -0.193 | -0.140 | +0.054 | +20.8 | -134 |
| 30m | 285 | -0.142 | -0.131 | +0.011 | +3.2 | -107 |

Better in 4 of 4 scored periods. Multiple testing: 68 dev trials so far (52 distinct candidates; one re-run on another trade set counts again; 0 on this set) and 1 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.03 false holdout passes by now.

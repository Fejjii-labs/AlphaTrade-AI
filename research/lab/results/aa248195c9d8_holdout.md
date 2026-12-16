# limit-skip-n3-vol-top-quartile on holdout: PASS the holdout bar

Hypothesis: Nested enters with the resting limit at the signal close, Nested N3 setups are not taken (the only stage that lost on dev in both years, while N4 and later made money) and no trade is taken when the last 1h volatility is in the top quarter of its past month or unknown, the band that lost on dev overall (it lost in year 1 and made money in year 2); the limit keeps its fee saving on the trades that remain.

Candidate hash `010769fc052b`; set `481647ac3bc4`; 980 trades in the set; judged at 3 bps.

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | -0.150 | -0.103 | +0.047 | -0.004 to +0.099 | -147.3 | -101.0 | 148.5 | 114.8 | 32.1% | 30.6% | 980->592 |
| 3 | -0.177 | -0.112 | +0.065 | +0.013 to +0.116 | -173.4 | -110.1 | 174.2 | 123.7 | 32.1% | 30.6% | 980->592 |
| 5 | -0.195 | -0.119 | +0.076 | +0.024 to +0.128 | -190.8 | -116.2 | 191.3 | 129.7 | 32.1% | 30.6% | 980->592 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 559 of 665 baseline losers, +268.0R; flipped to no loss: 254; made worse: 0 (+0.0R)
- winners broken: 135 of 315 baseline winners, -211.5R; improved: 151 (+6.8R)
- skipped: 254 losers (+255.0R), 134 winners (-211.5R); reasons: {'filter_vol_pct': 299, 'skip_stages': 82, 'limit_not_filled': 3, 'live_checks': 4}
- trade count change: -388

Entry extension: entry detail `86271704a271`.

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2020 | 257 | -0.186 | -0.158 | +0.028 | +7.1 | -119 |
| 2021 | 341 | -0.153 | -0.091 | +0.062 | +21.1 | -123 |
| 2022 | 276 | -0.145 | -0.058 | +0.087 | +24.0 | -109 |
| 2023-01..2023-10 | 106 | -0.317 | -0.212 | +0.105 | +11.1 | -37 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 263 | -0.236 | -0.149 | +0.087 | +22.9 | -113 |
| ETHUSDT | 381 | -0.180 | -0.129 | +0.051 | +19.4 | -141 |
| ZECUSDT | 336 | -0.128 | -0.065 | +0.062 | +21.0 | -134 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 213 | -0.236 | -0.188 | +0.048 | +10.3 | -78 |
| nested | 767 | -0.161 | -0.091 | +0.069 | +53.1 | -310 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 306 | -0.189 | -0.095 | +0.094 | +28.7 | -137 |
| 1h | 389 | -0.193 | -0.138 | +0.055 | +21.4 | -146 |
| 30m | 285 | -0.142 | -0.096 | +0.046 | +13.1 | -105 |

Better in 4 of 4 scored periods. Multiple testing: 71 dev trials so far (55 distinct candidates; one re-run on another trade set counts again; 0 on this set) and 2 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.05 false holdout passes by now.

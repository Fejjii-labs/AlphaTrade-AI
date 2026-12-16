# limit-skip-n3-stop-over-4pct on holdout: FAIL the holdout bar

Hypothesis: Nested enters with the resting limit at the signal close, Nested N3 setups are not taken (the only stage that lost on dev in both years) and no trade is taken whose stop is more than 4% from the entry, the far-stop setups that lost on dev while the 3 to 4% band made money; the limit keeps its fee saving on the trades that remain.

Candidate hash `36851d8da85e`; set `481647ac3bc4`; 980 trades in the set; judged at 3 bps.

Failed because: diff +0.0345R < 0.05R per trade; paired 95% interval low -0.0046 is not above zero; better in 2 of 4 periods; needs 3

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | -0.150 | -0.130 | +0.020 | -0.019 to +0.059 | -147.3 | -127.6 | 148.5 | 129.7 | 32.1% | 30.8% | 980->757 |
| 3 | -0.177 | -0.142 | +0.035 | -0.005 to +0.074 | -173.4 | -139.6 | 174.2 | 141.3 | 32.1% | 30.8% | 980->757 |
| 5 | -0.195 | -0.151 | +0.044 | +0.005 to +0.083 | -190.8 | -147.6 | 191.3 | 149.1 | 32.1% | 30.8% | 980->757 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 518 of 665 baseline losers, +156.0R; flipped to no loss: 141; made worse: 0 (+0.0R)
- winners broken: 83 of 315 baseline winners, -130.9R; improved: 194 (+8.7R)
- skipped: 141 losers (+139.5R), 82 winners (-130.9R); reasons: {'filter_max_stop_pct': 133, 'live_checks': 5, 'skip_stages': 82, 'limit_not_filled': 3}
- trade count change: -223

Entry extension: entry detail `86271704a271`.

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2020 | 257 | -0.186 | -0.214 | -0.029 | -7.4 | -58 |
| 2021 | 341 | -0.153 | -0.092 | +0.061 | +20.9 | -91 |
| 2022 | 276 | -0.145 | -0.071 | +0.074 | +20.5 | -63 |
| 2023-01..2023-10 | 106 | -0.317 | -0.318 | -0.001 | -0.1 | -11 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 263 | -0.236 | -0.143 | +0.092 | +24.3 | -56 |
| ETHUSDT | 381 | -0.180 | -0.162 | +0.018 | +6.8 | -88 |
| ZECUSDT | 336 | -0.128 | -0.120 | +0.008 | +2.7 | -79 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 213 | -0.236 | -0.276 | -0.040 | -8.5 | -28 |
| nested | 767 | -0.161 | -0.105 | +0.055 | +42.3 | -195 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 306 | -0.189 | -0.097 | +0.092 | +28.1 | -66 |
| 1h | 389 | -0.193 | -0.194 | -0.001 | -0.5 | -98 |
| 30m | 285 | -0.142 | -0.120 | +0.022 | +6.2 | -59 |

Better in 2 of 4 scored periods. Multiple testing: 71 dev trials so far (55 distinct candidates; one re-run on another trade set counts again; 0 on this set) and 3 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.08 false holdout passes by now.

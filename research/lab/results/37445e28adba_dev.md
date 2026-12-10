# tp2-second-level on dev: FAIL the dev bar

Hypothesis: Owner P3 (9 Dec): every family, TP2 at the second qualifying level beyond TP1 (skip the nearest) and TP3 at the level after; with fewer than two levels the live ladder stands; TP1, legs and stop unchanged; new ladder through the live 1:1 check (refused signals it lifts to 1R are taken). Winners run far past the first level, losers never reach TP2.

Candidate hash `ad4d61a23d39`; set `ceb1939b66e6`; 1154 trades in the set; judged at 3 bps.

Failed because: diff -0.0126R < 0.05R per trade; better in 1 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.023 | +0.014 | -0.008 | -0.050 to +0.034 | +26.1 | +16.6 | 30.4 | 42.5 | 37.2% | 33.8% | 791->924 |
| 3 | +0.004 | -0.009 | -0.013 | -0.055 to +0.029 | +4.2 | -10.3 | 37.5 | 49.0 | 37.2% | 33.8% | 791->924 |
| 5 | -0.009 | -0.024 | -0.015 | -0.058 to +0.027 | -10.3 | -28.2 | 45.5 | 53.2 | 37.2% | 33.8% | 791->924 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 41 of 497 baseline losers, +41.6R; flipped to no loss: 41; made worse: 0 (+0.0R)
- winners broken: 63 of 294 baseline winners, -86.7R; improved: 94 (+64.3R)
- skipped: 41 losers (+41.6R), 27 winners (-45.3R); reasons: {'position_open_admitted_trade': 68, 'position_open_on_coin': 162}
- trade count change: +133

Entry extension: entry detail `0482c9fc6b34`.
Refused by the live planned-reward check: 1251 signals (companion set `6f09cac1c2ff`). The candidate admits 363; 201 are taken, 162 find a position already open on the coin, and 68 trades of the set are not taken because an admitted trade is open. The slots are the 791 trades of the set plus the 363 admitted ones (the baseline takes none of them: 0 R).

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 473 | -0.043 | -0.038 | +0.006 | +2.7 | +54 |
| 2024-11..2025-10 | 681 | +0.036 | +0.011 | -0.025 | -17.2 | +79 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 189 | +0.065 | +0.046 | -0.019 | -3.6 | +26 |
| ETHUSDT | 267 | +0.018 | -0.037 | -0.055 | -14.6 | +44 |
| HYPEUSDT | 71 | -0.261 | -0.239 | +0.023 | +1.6 | +6 |
| TAOUSDT | 328 | +0.056 | +0.082 | +0.026 | +8.6 | +23 |
| ZECUSDT | 299 | -0.042 | -0.064 | -0.022 | -6.6 | +34 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.199 | +0.059 | +8.5 | -13 |
| nested | 1010 | -0.016 | -0.039 | -0.023 | -23.1 | +146 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 382 | +0.002 | -0.002 | -0.003 | -1.3 | +41 |
| 1h | 380 | +0.060 | +0.057 | -0.003 | -1.3 | +30 |
| 30m | 392 | -0.049 | -0.080 | -0.031 | -12.0 | +62 |

| Slot | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| admitted | 363 | +0.000 | -0.093 | -0.093 | -33.8 | +201 |
| set | 791 | +0.005 | +0.030 | +0.024 | +19.3 | -68 |

Better in 1 of 2 scored periods. Multiple testing: 65 dev trials so far (49 distinct candidates; one re-run on another trade set counts again; 39 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

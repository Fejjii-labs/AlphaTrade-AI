# planned-reward-floor-125 on dev: FAIL the dev bar

Hypothesis: Owner F1 (9 Dec): refuse a trade whose allocation-weighted planned reward (runner counted as zero, exactly as the live 1:1 check) is under 1.25R instead of 1.0R, all families. The 8 Dec leg splits showed the trades the 1:1 check refused were losers on balance.

Candidate hash `0d02cce897d1`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff +0.0360R < 0.05R per trade

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | +0.058 | +0.025 | -0.026 to +0.076 | +26.1 | +46.1 | 30.4 | 22.6 | 37.2% | 36.1% | 791->488 |
| 3 | +0.005 | +0.041 | +0.036 | -0.015 to +0.087 | +4.2 | +32.7 | 37.5 | 25.6 | 37.2% | 36.1% | 791->488 |
| 5 | -0.013 | +0.030 | +0.043 | -0.008 to +0.095 | -10.3 | +23.8 | 45.5 | 27.6 | 37.2% | 36.1% | 791->488 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 185 of 497 baseline losers, +189.0R; flipped to no loss: 185; made worse: 0 (+0.0R)
- winners broken: 118 of 294 baseline winners, -160.5R; improved: 0 (+0.0R)
- skipped: 185 losers (+189.0R), 118 winners (-160.5R); reasons: {'planned_reward_floor': 303}
- trade count change: -303

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.024 | +0.038 | +12.5 | -129 |
| 2024-11..2025-10 | 463 | +0.053 | +0.088 | +0.035 | +16.0 | -174 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.086 | -0.008 | -1.0 | -67 |
| ETHUSDT | 169 | +0.029 | +0.063 | +0.034 | +5.8 | -66 |
| HYPEUSDT | 56 | -0.332 | -0.199 | +0.133 | +7.4 | -19 |
| TAOUSDT | 218 | +0.084 | +0.079 | -0.004 | -1.0 | -79 |
| ZECUSDT | 218 | -0.057 | +0.022 | +0.079 | +17.2 | -72 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.139 | +0.000 | +0.0 | +0 |
| nested | 647 | -0.024 | +0.020 | +0.044 | +28.5 | -303 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | +0.060 | +0.058 | +15.2 | -129 |
| 1h | 285 | +0.080 | +0.084 | +0.003 | +1.0 | -63 |
| 30m | 243 | -0.079 | -0.029 | +0.051 | +12.4 | -111 |

Better in 2 of 2 scored periods. Multiple testing: 61 dev trials so far (45 distinct candidates; one re-run on another trade set counts again; 35 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

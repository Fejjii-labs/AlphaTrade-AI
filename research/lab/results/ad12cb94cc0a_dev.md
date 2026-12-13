# planned-reward-floor-150 on dev: FAIL the dev bar

Hypothesis: Owner F2 (9 Dec): the same planned-reward floor at 1.5R instead of 1.0R (runner counted as zero, as the live 1:1 check), all families.

Candidate hash `75d9659d6168`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff +0.0285R < 0.05R per trade; better in 1 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | +0.044 | +0.011 | -0.056 to +0.079 | +26.1 | +35.1 | 30.4 | 21.9 | 37.2% | 33.0% | 791->300 |
| 3 | +0.005 | +0.034 | +0.029 | -0.040 to +0.097 | +4.2 | +26.8 | 37.5 | 22.9 | 37.2% | 33.0% | 791->300 |
| 5 | -0.013 | +0.027 | +0.040 | -0.028 to +0.108 | -10.3 | +21.3 | 45.5 | 23.6 | 37.2% | 33.0% | 791->300 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 296 of 497 baseline losers, +303.2R; flipped to no loss: 296; made worse: 0 (+0.0R)
- winners broken: 195 of 294 baseline winners, -280.6R; improved: 0 (+0.0R)
- skipped: 296 losers (+303.2R), 195 winners (-280.6R); reasons: {'planned_reward_floor': 491}
- trade count change: -491

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | +0.016 | +0.078 | +25.7 | -199 |
| 2024-11..2025-10 | 463 | +0.053 | +0.046 | -0.007 | -3.2 | -292 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.101 | +0.007 | +0.9 | -89 |
| ETHUSDT | 169 | +0.029 | +0.000 | -0.028 | -4.8 | -109 |
| HYPEUSDT | 56 | -0.332 | -0.119 | +0.212 | +11.9 | -33 |
| TAOUSDT | 218 | +0.084 | +0.072 | -0.012 | -2.6 | -129 |
| ZECUSDT | 218 | -0.057 | +0.022 | +0.079 | +17.2 | -131 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.129 | -0.010 | -1.5 | -1 |
| nested | 647 | -0.024 | +0.013 | +0.037 | +24.0 | -490 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | +0.022 | +0.019 | +5.1 | -205 |
| 1h | 285 | +0.080 | +0.062 | -0.018 | -5.1 | -106 |
| 30m | 243 | -0.079 | +0.013 | +0.093 | +22.6 | -180 |

Better in 1 of 2 scored periods. Multiple testing: 62 dev trials so far (46 distinct candidates; one re-run on another trade set counts again; 36 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

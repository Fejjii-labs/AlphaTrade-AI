# limit-skip-30m-n1h-trend on dev: PASS the dev bar

Hypothesis: Nested enters with the resting limit at the signal close, Nested 30m setups are not taken (the only Nested timeframe that lost on dev in both years) and Nested 1h is taken only with the 4h trend, the rule Nested 15m already follows live; the limit keeps its fee saving on the trades that remain.

Candidate hash `9e8ac66d6751`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | +0.065 | +0.032 | -0.023 to +0.088 | +26.1 | +51.5 | 30.4 | 20.2 | 37.2% | 37.8% | 791->503 |
| 3 | +0.005 | +0.056 | +0.050 | -0.005 to +0.106 | +4.2 | +44.1 | 37.5 | 22.3 | 37.2% | 37.8% | 791->503 |
| 5 | -0.013 | +0.050 | +0.063 | +0.007 to +0.118 | -10.3 | +39.2 | 45.5 | 23.7 | 37.2% | 37.8% | 791->503 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 399 of 497 baseline losers, +197.4R; flipped to no loss: 184; made worse: 1 (-0.2R)
- winners broken: 104 of 294 baseline winners, -163.7R; improved: 143 (+6.4R)
- skipped: 184 losers (+187.7R), 104 winners (-163.7R); reasons: {'skip_timeframes': 243, 'filter_trend_4h': 39, 'live_checks': 3, 'limit_not_filled': 3}
- trade count change: -288

Entry extension: entry detail `0482c9fc6b34`.

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.009 | +0.053 | +17.4 | -116 |
| 2024-11..2025-10 | 463 | +0.053 | +0.102 | +0.049 | +22.5 | -172 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.070 | -0.024 | -3.2 | -51 |
| ETHUSDT | 169 | +0.029 | +0.034 | +0.006 | +0.9 | -58 |
| HYPEUSDT | 56 | -0.332 | -0.115 | +0.216 | +12.1 | -23 |
| TAOUSDT | 218 | +0.084 | +0.127 | +0.043 | +9.5 | -72 |
| ZECUSDT | 218 | -0.057 | +0.037 | +0.094 | +20.5 | -84 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.139 | +0.000 | +0.0 | +0 |
| nested | 647 | -0.024 | +0.037 | +0.062 | +39.8 | -288 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | +0.027 | +0.024 | +6.4 | -4 |
| 1h | 285 | +0.080 | +0.130 | +0.050 | +14.1 | -41 |
| 30m | 243 | -0.079 | +0.000 | +0.079 | +19.3 | -243 |

Better in 2 of 2 scored periods. Multiple testing: 71 dev trials so far (55 distinct candidates; one re-run on another trade set counts again; 45 on this set) and 1 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.03 false holdout passes by now.

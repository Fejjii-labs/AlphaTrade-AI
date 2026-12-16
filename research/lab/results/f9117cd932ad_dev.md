# stop-struct-swing-htf on dev: FAIL the dev bar

Hypothesis: Trailing the stop to structure formed during the trade gives back less of the move on trades that reach TP2/TP3 and then reverse, while staying far enough from price not to cut many winners short.

Candidate hash `5e80be129058`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff -0.0417R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | -0.002 | -0.035 | -0.081 to +0.011 | +26.1 | -1.7 | 30.4 | 44.6 | 37.2% | 52.5% | 791->791 |
| 3 | +0.005 | -0.036 | -0.042 | -0.089 to +0.006 | +4.2 | -28.7 | 37.5 | 58.1 | 37.2% | 52.5% | 791->791 |
| 5 | -0.013 | -0.054 | -0.041 | -0.089 to +0.006 | -10.3 | -43.0 | 45.5 | 66.5 | 37.2% | 52.3% | 791->791 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 121 of 497 baseline losers, +111.6R; flipped to no loss: 121; made worse: 0 (+0.0R)
- winners broken: 99 of 294 baseline winners, -150.9R; improved: 18 (+6.3R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.105 | -0.043 | -14.1 | +0 |
| 2024-11..2025-10 | 463 | +0.053 | +0.013 | -0.041 | -18.8 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | -0.065 | -0.159 | -20.6 | +0 |
| ETHUSDT | 169 | +0.029 | +0.006 | -0.022 | -3.8 | +0 |
| HYPEUSDT | 56 | -0.332 | -0.228 | +0.104 | +5.8 | +0 |
| TAOUSDT | 218 | +0.084 | +0.033 | -0.051 | -11.1 | +0 |
| ZECUSDT | 218 | -0.057 | -0.072 | -0.015 | -3.3 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.139 | +0.000 | +0.0 | +0 |
| nested | 647 | -0.024 | -0.075 | -0.051 | -33.0 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | -0.046 | -0.048 | -12.7 | +0 |
| 1h | 285 | +0.080 | +0.028 | -0.052 | -14.9 | +0 |
| 30m | 243 | -0.079 | -0.101 | -0.022 | -5.3 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 37 dev trials so far (26 distinct candidates; one re-run on another trade set counts again; 11 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

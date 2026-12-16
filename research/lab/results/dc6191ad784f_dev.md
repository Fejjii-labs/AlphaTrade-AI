# stop-struct-range on dev: FAIL the dev bar

Hypothesis: Trailing the stop to structure formed during the trade gives back less of the move on trades that reach TP2/TP3 and then reverse, while staying far enough from price not to cut many winners short.

Candidate hash `34e5b9febc16`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff -0.0401R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | -0.000 | -0.033 | -0.080 to +0.013 | +26.1 | -0.2 | 30.4 | 44.1 | 37.2% | 52.5% | 791->791 |
| 3 | +0.005 | -0.035 | -0.040 | -0.088 to +0.007 | +4.2 | -27.5 | 37.5 | 57.7 | 37.2% | 52.5% | 791->791 |
| 5 | -0.013 | -0.053 | -0.040 | -0.088 to +0.008 | -10.3 | -41.9 | 45.5 | 66.0 | 37.2% | 52.3% | 791->791 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 121 of 497 baseline losers, +111.8R; flipped to no loss: 121; made worse: 0 (+0.0R)
- winners broken: 99 of 294 baseline winners, -150.3R; improved: 19 (+6.8R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.104 | -0.042 | -13.7 | +0 |
| 2024-11..2025-10 | 463 | +0.053 | +0.015 | -0.039 | -18.0 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | -0.063 | -0.157 | -20.5 | +0 |
| ETHUSDT | 169 | +0.029 | +0.009 | -0.020 | -3.3 | +0 |
| HYPEUSDT | 56 | -0.332 | -0.225 | +0.107 | +6.0 | +0 |
| TAOUSDT | 218 | +0.084 | +0.033 | -0.050 | -10.9 | +0 |
| ZECUSDT | 218 | -0.057 | -0.071 | -0.014 | -3.0 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.139 | +0.000 | +0.0 | +0 |
| nested | 647 | -0.024 | -0.073 | -0.049 | -31.7 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | -0.045 | -0.048 | -12.5 | +0 |
| 1h | 285 | +0.080 | +0.030 | -0.051 | -14.4 | +0 |
| 30m | 243 | -0.079 | -0.099 | -0.020 | -4.7 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 39 dev trials so far (26 distinct candidates; one re-run on another trade set counts again; 13 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

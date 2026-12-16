# tp-fixed-075-15-3 on dev: FAIL the dev bar

Hypothesis: The first-level ladder often puts TP2 only a little beyond TP1 (and the 1:1 planned reward check then decides on that level), so a fixed ladder of TP1 0.75R, TP2 1.5R, TP3 3R with the baseline fractions 15/50/20 should bank more on trades that reach 1.5R and fade, while winners that run past 3R keep the 15% runner.

Candidate hash `cedda95ecee3`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff -0.0361R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | -0.003 | -0.036 | -0.076 to +0.003 | +26.1 | -2.7 | 30.4 | 36.9 | 37.2% | 41.7% | 791->791 |
| 3 | +0.005 | -0.031 | -0.036 | -0.076 to +0.003 | +4.2 | -24.3 | 37.5 | 49.0 | 37.2% | 41.7% | 791->791 |
| 5 | -0.013 | -0.049 | -0.036 | -0.075 to +0.004 | -10.3 | -38.8 | 45.5 | 57.2 | 37.2% | 41.7% | 791->791 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 109 of 497 baseline losers, +55.2R; flipped to no loss: 39; made worse: 50 (-0.2R)
- winners broken: 161 of 294 baseline winners, -124.7R; improved: 133 (+41.1R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.103 | -0.041 | -13.4 | +0 |
| 2024-11..2025-10 | 463 | +0.053 | +0.021 | -0.033 | -15.1 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.002 | -0.092 | -12.0 | +0 |
| ETHUSDT | 169 | +0.029 | +0.058 | +0.030 | +5.0 | +0 |
| HYPEUSDT | 56 | -0.332 | -0.323 | +0.008 | +0.5 | +0 |
| TAOUSDT | 218 | +0.084 | +0.029 | -0.055 | -12.0 | +0 |
| ZECUSDT | 218 | -0.057 | -0.104 | -0.046 | -10.1 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.026 | -0.114 | -16.4 | +0 |
| nested | 647 | -0.024 | -0.043 | -0.019 | -12.2 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | -0.043 | -0.046 | -12.0 | +0 |
| 1h | 285 | +0.080 | +0.036 | -0.045 | -12.7 | +0 |
| 30m | 243 | -0.079 | -0.095 | -0.016 | -3.8 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 43 dev trials so far (27 distinct candidates; one re-run on another trade set counts again; 17 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

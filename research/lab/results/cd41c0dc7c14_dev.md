# stop-struct-no-be-swing-from-tp2 on dev: FAIL the dev bar

Hypothesis: The break-even after TP1 costs more Nested winners than it saves losers, so no break-even and a structure stop from TP2 on should beat both the live trial and S1.

Candidate hash `fc7429c4bd1e`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff -0.0012R < 0.05R per trade; better in 1 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | +0.032 | -0.001 | -0.006 to +0.004 | +26.1 | +25.2 | 30.4 | 32.2 | 37.2% | 37.2% | 791->791 |
| 3 | +0.005 | +0.004 | -0.001 | -0.006 to +0.004 | +4.2 | +3.3 | 37.5 | 39.3 | 37.2% | 37.2% | 791->791 |
| 5 | -0.013 | -0.014 | -0.001 | -0.006 to +0.004 | -10.3 | -11.3 | 45.5 | 47.4 | 37.2% | 37.2% | 791->791 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 0 of 497 baseline losers, +0.0R; flipped to no loss: 0; made worse: 0 (+0.0R)
- winners broken: 6 of 294 baseline winners, -3.8R; improved: 6 (+2.8R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.067 | -0.004 | -1.4 | +0 |
| 2024-11..2025-10 | 463 | +0.053 | +0.054 | +0.001 | +0.4 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.094 | -0.000 | -0.1 | +0 |
| ETHUSDT | 169 | +0.029 | +0.031 | +0.002 | +0.4 | +0 |
| HYPEUSDT | 56 | -0.332 | -0.322 | +0.009 | +0.5 | +0 |
| TAOUSDT | 218 | +0.084 | +0.081 | -0.003 | -0.6 | +0 |
| ZECUSDT | 218 | -0.057 | -0.063 | -0.006 | -1.3 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.139 | +0.000 | +0.0 | +0 |
| nested | 647 | -0.024 | -0.026 | -0.002 | -1.0 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | +0.000 | -0.002 | -0.6 | +0 |
| 1h | 285 | +0.080 | +0.076 | -0.004 | -1.1 | +0 |
| 30m | 243 | -0.079 | -0.076 | +0.003 | +0.8 | +0 |

Better in 1 of 2 scored periods. Multiple testing: 40 dev trials so far (26 distinct candidates; one re-run on another trade set counts again; 14 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

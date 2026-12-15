# runner-giveback-lock on dev: FAIL the dev bar

Hypothesis: R3 (PREREG_runner_rules.md): Nested trades that run to +2R or more and then reverse are the costliest give-backs, so a stop that keeps 50% of the best open profit once it reached +2R removes them while leaving room to breathe; no break-even after TP1 (harness baseline).

Candidate hash `6944c2bac534`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff -0.0248R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | +0.009 | -0.024 | -0.048 to -0.001 | +26.1 | +6.8 | 30.4 | 35.1 | 37.2% | 38.1% | 791->791 |
| 3 | +0.005 | -0.019 | -0.025 | -0.049 to -0.001 | +4.2 | -15.4 | 37.5 | 43.1 | 37.2% | 38.1% | 791->791 |
| 5 | -0.013 | -0.038 | -0.025 | -0.049 to -0.001 | -10.3 | -30.2 | 45.5 | 51.2 | 37.2% | 38.1% | 791->791 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 7 of 497 baseline losers, +12.5R; flipped to no loss: 7; made worse: 0 (+0.0R)
- winners broken: 55 of 294 baseline winners, -44.6R; improved: 50 (+12.5R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.070 | -0.008 | -2.5 | +0 |
| 2024-11..2025-10 | 463 | +0.053 | +0.016 | -0.037 | -17.2 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.068 | -0.026 | -3.4 | +0 |
| ETHUSDT | 169 | +0.029 | +0.000 | -0.028 | -4.8 | +0 |
| HYPEUSDT | 56 | -0.332 | -0.322 | +0.010 | +0.6 | +0 |
| TAOUSDT | 218 | +0.084 | +0.030 | -0.053 | -11.6 | +0 |
| ZECUSDT | 218 | -0.057 | -0.059 | -0.002 | -0.4 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.139 | +0.000 | +0.0 | +0 |
| nested | 647 | -0.024 | -0.055 | -0.030 | -19.6 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | -0.032 | -0.034 | -9.1 | +0 |
| 1h | 285 | +0.080 | +0.082 | +0.002 | +0.6 | +0 |
| 30m | 243 | -0.079 | -0.125 | -0.046 | -11.2 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 35 dev trials so far (26 distinct candidates; one re-run on another trade set counts again; 9 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

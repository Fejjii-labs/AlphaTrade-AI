# runner-swing-x4 on dev: FAIL the dev bar

Hypothesis: R1 (PREREG_runner_rules.md): The 5-candle trail on the trigger chart is too tight for a runner, so trailing the last confirmed swing on the chart 4x up (0.1 ATR buffer) lets Nested runners reach bigger moves more often than it gives back; no break-even after TP1 (harness baseline).

Candidate hash `84acc7d4b98e`; set `ef7c37ad19a1`; 1128 trades in the set; judged at 3 bps.

Failed because: diff -0.0011R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | -0.003 | -0.004 | -0.001 | -0.010 to +0.008 | -3.2 | -4.5 | 36.3 | 36.8 | 39.9% | 39.9% | 1128->1128 |
| 3 | -0.034 | -0.035 | -0.001 | -0.010 to +0.008 | -38.3 | -39.5 | 56.1 | 56.2 | 39.9% | 39.9% | 1128->1128 |
| 5 | -0.055 | -0.056 | -0.001 | -0.010 to +0.008 | -61.6 | -62.8 | 78.4 | 78.5 | 39.9% | 39.9% | 1128->1128 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 0 of 678 baseline losers, +0.0R; flipped to no loss: 0; made worse: 0 (+0.0R)
- winners broken: 162 of 450 baseline winners, -28.5R; improved: 89 (+27.3R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 482 | -0.032 | -0.033 | -0.002 | -0.8 | +0 |
| 2024-11..2025-10 | 646 | -0.036 | -0.036 | -0.001 | -0.5 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 177 | +0.015 | +0.018 | +0.002 | +0.4 | +0 |
| ETHUSDT | 264 | +0.119 | +0.121 | +0.002 | +0.5 | +0 |
| HYPEUSDT | 70 | -0.272 | -0.287 | -0.014 | -1.0 | +0 |
| TAOUSDT | 313 | -0.063 | -0.067 | -0.004 | -1.3 | +0 |
| ZECUSDT | 304 | -0.110 | -0.110 | +0.000 | +0.1 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 379 | -0.008 | -0.008 | +0.000 | +0.0 | +0 |
| nested | 749 | -0.047 | -0.049 | -0.002 | -1.3 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 416 | -0.055 | -0.064 | -0.009 | -3.8 | +0 |
| 1h | 500 | -0.008 | +0.002 | +0.010 | +4.9 | +0 |
| 30m | 212 | -0.054 | -0.065 | -0.011 | -2.3 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 12 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

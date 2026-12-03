# runner-swing-x4-be on dev: FAIL the dev bar

Hypothesis: R1-BE (PREREG_runner_rules.md): The 5-candle trail on the trigger chart is too tight for a runner, so trailing the last confirmed swing on the chart 4x up (0.1 ATR buffer) lets Nested runners reach bigger moves more often than it gives back; with break-even plus costs after TP1 as in the live trial.

Candidate hash `17d131f9ddee`; set `ef7c37ad19a1`; 1128 trades in the set; judged at 3 bps.

Failed because: diff -0.0248R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | -0.003 | -0.022 | -0.019 | -0.054 to +0.016 | -3.2 | -25.1 | 36.3 | 47.7 | 39.9% | 52.5% | 1128->1128 |
| 3 | -0.034 | -0.059 | -0.025 | -0.061 to +0.011 | -38.3 | -66.2 | 56.1 | 87.4 | 39.9% | 52.5% | 1128->1128 |
| 5 | -0.055 | -0.078 | -0.023 | -0.059 to +0.013 | -61.6 | -87.7 | 78.4 | 108.1 | 39.9% | 52.5% | 1128->1128 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 143 of 678 baseline losers, +132.0R; flipped to no loss: 142; made worse: 0 (+0.0R)
- winners broken: 217 of 450 baseline winners, -183.6R; improved: 74 (+23.7R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 482 | -0.032 | -0.050 | -0.019 | -9.0 | +0 |
| 2024-11..2025-10 | 646 | -0.036 | -0.065 | -0.029 | -18.9 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 177 | +0.015 | -0.085 | -0.101 | -17.8 | +0 |
| ETHUSDT | 264 | +0.119 | +0.084 | -0.035 | -9.3 | +0 |
| HYPEUSDT | 70 | -0.272 | -0.230 | +0.042 | +3.0 | +0 |
| TAOUSDT | 313 | -0.063 | -0.085 | -0.021 | -6.6 | +0 |
| ZECUSDT | 304 | -0.110 | -0.101 | +0.010 | +2.9 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 379 | -0.008 | -0.008 | +0.000 | +0.0 | +0 |
| nested | 749 | -0.047 | -0.084 | -0.037 | -27.9 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 416 | -0.055 | -0.101 | -0.047 | -19.5 | +0 |
| 1h | 500 | -0.008 | -0.025 | -0.017 | -8.5 | +0 |
| 30m | 212 | -0.054 | -0.054 | +0.000 | +0.1 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 13 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

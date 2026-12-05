# stop-be-on-close-beyond-tp1 on dev: FAIL the dev bar

Hypothesis: V2 (PREREG_stop_after_tp1_2026-12-04): keeping the original stop after TP1 until a trigger candle closes beyond TP1, then break-even plus fees, avoids break-even noise on wick-only TP1 fills and still protects trades with follow-through.

Candidate hash `daba30bbfd27`; set `ef7c37ad19a1`; 1128 trades in the set; judged at 3 bps.

Failed because: diff -0.0164R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | -0.003 | -0.015 | -0.012 | -0.047 to +0.023 | -3.2 | -16.4 | 36.3 | 41.6 | 39.9% | 45.3% | 1128->1128 |
| 3 | -0.034 | -0.050 | -0.016 | -0.052 to +0.019 | -38.3 | -56.7 | 56.1 | 74.9 | 39.9% | 45.2% | 1128->1128 |
| 5 | -0.055 | -0.072 | -0.017 | -0.053 to +0.018 | -61.6 | -81.2 | 78.4 | 98.7 | 39.9% | 45.2% | 1128->1128 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 88 of 678 baseline losers, +81.1R; flipped to no loss: 87; made worse: 0 (+0.0R)
- winners broken: 108 of 450 baseline winners, -141.5R; improved: 44 (+42.0R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 482 | -0.032 | -0.044 | -0.012 | -5.9 | +0 |
| 2024-11..2025-10 | 646 | -0.036 | -0.055 | -0.019 | -12.6 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 177 | +0.015 | -0.076 | -0.092 | -16.2 | +0 |
| ETHUSDT | 264 | +0.119 | +0.033 | -0.086 | -22.8 | +0 |
| HYPEUSDT | 70 | -0.272 | -0.231 | +0.041 | +2.9 | +0 |
| TAOUSDT | 313 | -0.063 | -0.021 | +0.042 | +13.1 | +0 |
| ZECUSDT | 304 | -0.110 | -0.095 | +0.015 | +4.5 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 379 | -0.008 | +0.006 | +0.014 | +5.3 | +0 |
| nested | 749 | -0.047 | -0.079 | -0.032 | -23.7 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 416 | -0.055 | -0.095 | -0.041 | -16.9 | +0 |
| 1h | 500 | -0.008 | -0.003 | +0.005 | +2.6 | +0 |
| 30m | 212 | -0.054 | -0.074 | -0.020 | -4.2 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 23 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

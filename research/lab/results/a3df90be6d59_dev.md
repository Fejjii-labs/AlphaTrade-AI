# stop-be-on-close-beyond-tp1 on dev: FAIL the dev bar

Hypothesis: V2 (PREREG_stop_after_tp1_2026-12-04): keeping the original stop after TP1 until a trigger candle closes beyond TP1, then break-even plus fees, avoids break-even noise on wick-only TP1 fills and still protects trades with follow-through.

Candidate hash `daba30bbfd27`; set `ef7c37ad19a1`; 1128 trades in the set; judged at 3 bps.

Failed because: diff -0.0361R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.018 | -0.015 | -0.032 | -0.069 to +0.004 | +20.1 | -16.4 | 37.1 | 41.6 | 35.2% | 45.3% | 1128->1128 |
| 3 | -0.014 | -0.050 | -0.036 | -0.073 to +0.001 | -16.0 | -56.7 | 45.0 | 74.9 | 35.2% | 45.2% | 1128->1128 |
| 5 | -0.036 | -0.072 | -0.037 | -0.074 to +0.001 | -40.1 | -81.2 | 64.3 | 98.7 | 35.2% | 45.2% | 1128->1128 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 114 of 731 baseline losers, +105.3R; flipped to no loss: 113; made worse: 0 (+0.0R)
- winners broken: 100 of 397 baseline winners, -161.8R; improved: 43 (+15.8R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 482 | -0.014 | -0.044 | -0.030 | -14.3 | +0 |
| 2024-11..2025-10 | 646 | -0.014 | -0.055 | -0.041 | -26.4 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 177 | +0.019 | -0.076 | -0.095 | -16.8 | +0 |
| ETHUSDT | 264 | +0.137 | +0.033 | -0.105 | -27.6 | +0 |
| HYPEUSDT | 70 | -0.302 | -0.231 | +0.071 | +5.0 | +0 |
| TAOUSDT | 313 | -0.003 | -0.021 | -0.018 | -5.7 | +0 |
| ZECUSDT | 304 | -0.110 | -0.095 | +0.015 | +4.4 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 379 | +0.050 | +0.006 | -0.045 | -17.0 | +0 |
| nested | 749 | -0.047 | -0.079 | -0.032 | -23.7 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 416 | -0.055 | -0.095 | -0.041 | -16.9 | +0 |
| 1h | 500 | +0.036 | -0.003 | -0.039 | -19.7 | +0 |
| 30m | 212 | -0.054 | -0.074 | -0.020 | -4.2 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 26 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

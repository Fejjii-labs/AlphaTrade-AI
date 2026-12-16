# stop-be-after-tp2 on dev: FAIL the dev bar

Hypothesis: V3 (PREREG_stop_after_tp1_2026-12-04): moving to break-even plus fees only after TP2 leaves the trade room through the noisy TP1 zone, so fewer TP2/TP3 winners are cut, while trades that reached TP2 can no longer end as losers.

Candidate hash `7304a45b2eae`; set `ef7c37ad19a1`; 1128 trades in the set; judged at 3 bps.

Failed because: diff -0.0053R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.018 | +0.014 | -0.004 | -0.015 to +0.008 | +20.1 | +15.8 | 37.1 | 36.7 | 35.2% | 35.2% | 1128->1128 |
| 3 | -0.014 | -0.020 | -0.005 | -0.017 to +0.007 | -16.0 | -22.0 | 45.0 | 47.2 | 35.2% | 35.2% | 1128->1128 |
| 5 | -0.036 | -0.041 | -0.005 | -0.017 to +0.007 | -40.1 | -45.7 | 64.3 | 69.9 | 35.2% | 35.2% | 1128->1128 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 0 of 731 baseline losers, +0.0R; flipped to no loss: 0; made worse: 0 (+0.0R)
- winners broken: 24 of 397 baseline winners, -26.8R; improved: 56 (+20.8R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 482 | -0.014 | -0.022 | -0.008 | -3.7 | +0 |
| 2024-11..2025-10 | 646 | -0.014 | -0.018 | -0.004 | -2.3 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 177 | +0.019 | +0.022 | +0.004 | +0.6 | +0 |
| ETHUSDT | 264 | +0.137 | +0.114 | -0.024 | -6.2 | +0 |
| HYPEUSDT | 70 | -0.302 | -0.301 | +0.001 | +0.1 | +0 |
| TAOUSDT | 313 | -0.003 | -0.005 | -0.002 | -0.6 | +0 |
| ZECUSDT | 304 | -0.110 | -0.109 | +0.000 | +0.1 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 379 | +0.050 | +0.035 | -0.016 | -5.9 | +0 |
| nested | 749 | -0.047 | -0.047 | -0.000 | -0.1 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 416 | -0.055 | -0.059 | -0.005 | -2.1 | +0 |
| 1h | 500 | +0.036 | +0.025 | -0.011 | -5.7 | +0 |
| 30m | 212 | -0.054 | -0.046 | +0.008 | +1.8 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 26 distinct candidates have been tried on dev and 0 on the holdout so far. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

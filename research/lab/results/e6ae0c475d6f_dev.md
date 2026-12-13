# legs-tp1-50 on dev: FAIL the dev bar

Hypothesis: Owner exit study (f), 8 Dec 2026: close 50% at TP1 (same levels and stop) and keep the 50:20:15 proportions of TP2, TP3 and the runner in the remaining 50% (29.41/11.76/8.83), so trades that fill TP1 and then return to the stop lose less.

Candidate hash `1afdef9cfaf5`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff +0.0053R < 0.05R per trade; better in 1 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | +0.027 | -0.006 | -0.061 to +0.048 | +26.1 | +21.2 | 30.4 | 22.1 | 37.2% | 39.3% | 791->511 |
| 3 | +0.005 | +0.011 | +0.005 | -0.050 to +0.060 | +4.2 | +8.4 | 37.5 | 24.4 | 37.2% | 39.1% | 791->511 |
| 5 | -0.013 | -0.000 | +0.013 | -0.042 to +0.068 | -10.3 | -0.1 | 45.5 | 28.2 | 37.2% | 39.1% | 791->511 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 260 of 497 baseline losers, +236.3R; flipped to no loss: 186; made worse: 0 (+0.0R)
- winners broken: 275 of 294 baseline winners, -233.9R; improved: 19 (+1.8R)
- skipped: 172 losers (+177.1R), 108 winners (-144.5R); reasons: {'live_checks': 280}
- trade count change: -280

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.036 | +0.026 | +8.5 | -121 |
| 2024-11..2025-10 | 463 | +0.053 | +0.044 | -0.009 | -4.3 | -159 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.059 | -0.035 | -4.5 | -60 |
| ETHUSDT | 169 | +0.029 | +0.038 | +0.009 | +1.6 | -62 |
| HYPEUSDT | 56 | -0.332 | -0.186 | +0.146 | +8.2 | -18 |
| TAOUSDT | 218 | +0.084 | +0.015 | -0.068 | -14.9 | -72 |
| ZECUSDT | 218 | -0.057 | +0.006 | +0.063 | +13.8 | -68 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.098 | -0.042 | -6.0 | +0 |
| nested | 647 | -0.024 | -0.009 | +0.016 | +10.2 | -280 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | +0.031 | +0.029 | +7.5 | -125 |
| 1h | 285 | +0.080 | +0.030 | -0.050 | -14.2 | -54 |
| 30m | 243 | -0.079 | -0.034 | +0.045 | +10.9 | -101 |

Better in 1 of 2 scored periods. Multiple testing: 58 dev trials so far (42 distinct candidates; one re-run on another trade set counts again; 32 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

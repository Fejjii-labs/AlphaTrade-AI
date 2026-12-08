# tp3-cap-3r on dev: FAIL the dev bar

Hypothesis: Owner exit study (a), 8 Dec 2026: TP3 at the nearer of its chart level and 3R from the entry (never before TP2), so more trades bank the 20% TP3 leg before reversing, while trades whose TP3 level is already within 3R are unchanged.

Candidate hash `bd187b0b5db8`; set `ceb1939b66e6`; 791 trades in the set; judged at 3 bps.

Failed because: diff -0.0118R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.033 | +0.021 | -0.012 | -0.027 to +0.003 | +26.1 | +16.7 | 30.4 | 32.8 | 37.2% | 37.2% | 791->791 |
| 3 | +0.005 | -0.006 | -0.012 | -0.027 to +0.003 | +4.2 | -5.1 | 37.5 | 42.2 | 37.2% | 37.2% | 791->791 |
| 5 | -0.013 | -0.025 | -0.012 | -0.027 to +0.003 | -10.3 | -19.7 | 45.5 | 50.2 | 37.2% | 37.2% | 791->791 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 0 of 497 baseline losers, +0.0R; flipped to no loss: 0; made worse: 0 (+0.0R)
- winners broken: 40 of 294 baseline winners, -18.0R; improved: 7 (+8.7R)
- skipped: 0 losers (+0.0R), 0 winners (+0.0R); reasons: none
- trade count change: +0

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 328 | -0.062 | -0.070 | -0.008 | -2.5 | +0 |
| 2024-11..2025-10 | 463 | +0.053 | +0.039 | -0.015 | -6.8 | +0 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 130 | +0.094 | +0.082 | -0.012 | -1.6 | +0 |
| ETHUSDT | 169 | +0.029 | +0.043 | +0.014 | +2.4 | +0 |
| HYPEUSDT | 56 | -0.332 | -0.332 | +0.000 | +0.0 | +0 |
| TAOUSDT | 218 | +0.084 | +0.078 | -0.005 | -1.1 | +0 |
| ZECUSDT | 218 | -0.057 | -0.099 | -0.042 | -9.1 | +0 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.124 | -0.015 | -2.2 | +0 |
| nested | 647 | -0.024 | -0.036 | -0.011 | -7.2 | +0 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 263 | +0.003 | -0.018 | -0.020 | -5.3 | +0 |
| 1h | 285 | +0.080 | +0.070 | -0.010 | -2.8 | +0 |
| 30m | 243 | -0.079 | -0.084 | -0.005 | -1.2 | +0 |

Better in 0 of 2 scored periods. Multiple testing: 52 dev trials so far (36 distinct candidates; one re-run on another trade set counts again; 26 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

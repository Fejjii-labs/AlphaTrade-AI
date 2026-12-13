# tp1-1r-tp2-second on dev: FAIL the dev bar

Hypothesis: Owner P4 (9 Dec): P1 and P3 together: Nested TP1 at 1.0R, then TP2 at the second qualifying level beyond TP1 and TP3 at the next (all families; D-line keeps its TP1); live legs and stop; new ladder through the live 1:1 check (refused signals it lifts to 1R are taken).

Candidate hash `c95968432e20`; set `ceb1939b66e6`; 1467 trades in the set; judged at 3 bps.

Failed because: diff -0.0063R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.018 | +0.017 | -0.001 | -0.045 to +0.043 | +26.1 | +25.0 | 30.4 | 46.3 | 37.2% | 34.2% | 791->1017 |
| 3 | +0.003 | -0.003 | -0.006 | -0.051 to +0.038 | +4.2 | -5.0 | 37.5 | 53.5 | 37.2% | 34.2% | 791->1017 |
| 5 | -0.007 | -0.017 | -0.010 | -0.054 to +0.034 | -10.3 | -25.0 | 45.5 | 58.5 | 37.2% | 34.2% | 791->1017 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 144 of 497 baseline losers, +82.6R; flipped to no loss: 79; made worse: 31 (-8.3R)
- winners broken: 82 of 294 baseline winners, -124.6R; improved: 198 (+73.8R)
- skipped: 79 losers (+80.2R), 46 winners (-81.3R); reasons: {'position_open_admitted_trade': 125, 'position_open_on_coin': 325}
- trade count change: +226

Entry extension: entry detail `0482c9fc6b34`.
Refused by the live planned-reward check: 1251 signals (companion set `6f09cac1c2ff`). The candidate admits 676; 351 are taken, 325 find a position already open on the coin, and 125 trades of the set are not taken because an admitted trade is open. The slots are the 791 trades of the set plus the 676 admitted ones (the baseline takes none of them: 0 R).

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 608 | -0.034 | -0.039 | -0.005 | -3.0 | +104 |
| 2024-11..2025-10 | 859 | +0.029 | +0.022 | -0.007 | -6.2 | +122 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 254 | +0.048 | +0.068 | +0.020 | +5.0 | +55 |
| ETHUSDT | 354 | +0.014 | -0.039 | -0.053 | -18.8 | +76 |
| HYPEUSDT | 92 | -0.202 | -0.136 | +0.065 | +6.0 | +11 |
| TAOUSDT | 393 | +0.046 | +0.060 | +0.014 | +5.4 | +27 |
| ZECUSDT | 374 | -0.033 | -0.052 | -0.019 | -6.9 | +57 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.128 | -0.011 | -1.6 | -23 |
| nested | 1323 | -0.012 | -0.018 | -0.006 | -7.6 | +249 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 519 | +0.001 | +0.017 | +0.015 | +8.0 | +79 |
| 1h | 446 | +0.051 | +0.028 | -0.024 | -10.5 | +50 |
| 30m | 502 | -0.038 | -0.052 | -0.013 | -6.7 | +97 |

| Slot | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| admitted | 676 | +0.000 | -0.048 | -0.048 | -32.8 | +351 |
| set | 791 | +0.005 | +0.035 | +0.030 | +23.5 | -125 |

Better in 0 of 2 scored periods. Multiple testing: 66 dev trials so far (50 distinct candidates; one re-run on another trade set counts again; 40 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

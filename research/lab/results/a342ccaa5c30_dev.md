# tp1-15r-rebuild on dev: FAIL the dev bar

Hypothesis: Owner P2 (9 Dec): as P1 with the Nested TP1 at 1.5R; TP2/TP3 rebuilt from it as live, D-line unchanged, live legs and stop, new ladder through the live 1:1 check (refused signals it lifts to 1R are taken).

Candidate hash `be49baed9c0c`; set `ceb1939b66e6`; 1870 trades in the set; judged at 3 bps.

Failed because: diff -0.0113R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.014 | +0.009 | -0.005 | -0.047 to +0.037 | +26.1 | +17.3 | 30.4 | 47.3 | 37.2% | 33.7% | 791->1113 |
| 3 | +0.002 | -0.009 | -0.011 | -0.053 to +0.031 | +4.2 | -16.8 | 37.5 | 54.3 | 37.2% | 33.7% | 791->1113 |
| 5 | -0.006 | -0.021 | -0.016 | -0.058 to +0.027 | -10.3 | -39.5 | 45.5 | 62.4 | 37.2% | 33.7% | 791->1113 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 141 of 497 baseline losers, +127.0R; flipped to no loss: 122; made worse: 67 (-17.7R)
- winners broken: 92 of 294 baseline winners, -150.8R; improved: 167 (+63.9R)
- skipped: 122 losers (+124.9R), 69 winners (-121.0R); reasons: {'position_open_admitted_trade': 191, 'position_open_on_coin': 566}
- trade count change: +322

Entry extension: entry detail `0482c9fc6b34`.
Refused by the live planned-reward check: 1251 signals (companion set `6f09cac1c2ff`). The candidate admits 1079; 513 are taken, 566 find a position already open on the coin, and 191 trades of the set are not taken because an admitted trade is open. The slots are the 791 trades of the set plus the 1079 admitted ones (the baseline takes none of them: 0 R).

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 790 | -0.026 | -0.047 | -0.021 | -16.4 | +144 |
| 2024-11..2025-10 | 1080 | +0.023 | +0.019 | -0.004 | -4.6 | +178 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 358 | +0.034 | +0.041 | +0.007 | +2.5 | +92 |
| ETHUSDT | 467 | +0.010 | -0.026 | -0.037 | -17.1 | +106 |
| HYPEUSDT | 124 | -0.150 | -0.082 | +0.068 | +8.4 | +19 |
| TAOUSDT | 472 | +0.039 | +0.019 | -0.019 | -9.2 | +35 |
| ZECUSDT | 449 | -0.028 | -0.040 | -0.013 | -5.7 | +70 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.049 | -0.090 | -13.0 | -29 |
| nested | 1726 | -0.009 | -0.014 | -0.005 | -8.0 | +351 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 716 | +0.001 | -0.010 | -0.011 | -7.6 | +149 |
| 1h | 523 | +0.044 | -0.005 | -0.049 | -25.5 | +51 |
| 30m | 631 | -0.031 | -0.012 | +0.019 | +12.0 | +122 |

| Slot | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| admitted | 1079 | +0.000 | -0.040 | -0.040 | -43.4 | +513 |
| set | 791 | +0.005 | +0.034 | +0.028 | +22.4 | -191 |

Better in 0 of 2 scored periods. Multiple testing: 64 dev trials so far (48 distinct candidates; one re-run on another trade set counts again; 38 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

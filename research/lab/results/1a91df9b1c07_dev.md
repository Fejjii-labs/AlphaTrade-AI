# tp1-1r-rebuild on dev: FAIL the dev bar

Hypothesis: Owner P1 (9 Dec): Nested TP1 at 1.0R instead of 0.75R, TP2 and TP3 rebuilt from the new TP1 exactly as live (first level beyond TP1, then the next), D-line unchanged, live legs 15/50/20/15 and stop; the new ladder goes through the live 1:1 check, so refused signals it lifts to 1R are taken. Should stop TP1 sitting so close that winners give up upside, without changing which losers stop out.

Candidate hash `0c48069ebebb`; set `ceb1939b66e6`; 1221 trades in the set; judged at 3 bps.

Failed because: diff -0.0026R < 0.05R per trade; better in 1 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.021 | +0.023 | +0.001 | -0.039 to +0.041 | +26.1 | +27.6 | 30.4 | 56.8 | 37.2% | 37.4% | 791->941 |
| 3 | +0.003 | +0.001 | -0.003 | -0.043 to +0.038 | +4.2 | +1.1 | 37.5 | 62.8 | 37.2% | 37.4% | 791->941 |
| 5 | -0.008 | -0.014 | -0.005 | -0.046 to +0.035 | -10.3 | -16.6 | 45.5 | 66.8 | 37.2% | 37.4% | 791->941 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 131 of 497 baseline losers, +67.2R; flipped to no loss: 65; made worse: 31 (-8.3R)
- winners broken: 36 of 294 baseline winners, -60.8R; improved: 218 (+19.3R)
- skipped: 65 losers (+64.7R), 32 winners (-56.6R); reasons: {'position_open_admitted_trade': 97, 'position_open_on_coin': 183}
- trade count change: +150

Entry extension: entry detail `0482c9fc6b34`.
Refused by the live planned-reward check: 1251 signals (companion set `6f09cac1c2ff`). The candidate admits 430; 247 are taken, 183 find a position already open on the coin, and 97 trades of the set are not taken because an admitted trade is open. The slots are the 791 trades of the set plus the 430 admitted ones (the baseline takes none of them: 0 R).

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 516 | -0.040 | -0.032 | +0.007 | +3.8 | +70 |
| 2024-11..2025-10 | 705 | +0.035 | +0.025 | -0.010 | -6.9 | +80 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 210 | +0.058 | +0.031 | -0.027 | -5.7 | +40 |
| ETHUSDT | 276 | +0.018 | -0.008 | -0.026 | -7.1 | +42 |
| HYPEUSDT | 78 | -0.238 | -0.247 | -0.009 | -0.7 | +11 |
| TAOUSDT | 335 | +0.054 | +0.075 | +0.020 | +6.8 | +15 |
| ZECUSDT | 322 | -0.039 | -0.027 | +0.012 | +3.7 | +42 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.105 | -0.034 | -4.9 | -19 |
| nested | 1077 | -0.015 | -0.013 | +0.002 | +1.8 | +169 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 426 | +0.002 | +0.023 | +0.022 | +9.3 | +48 |
| 1h | 386 | +0.059 | +0.026 | -0.034 | -13.0 | +31 |
| 30m | 409 | -0.047 | -0.046 | +0.001 | +0.6 | +71 |

| Slot | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| admitted | 430 | +0.000 | -0.048 | -0.048 | -20.6 | +247 |
| set | 791 | +0.005 | +0.027 | +0.022 | +17.4 | -97 |

Better in 1 of 2 scored periods. Multiple testing: 63 dev trials so far (47 distinct candidates; one re-run on another trade set counts again; 37 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

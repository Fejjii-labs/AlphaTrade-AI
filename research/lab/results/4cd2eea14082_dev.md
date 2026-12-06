# planned-reward-next-level on dev: FAIL the dev bar

Hypothesis: The 1:1 planned-reward check refuses signals whose first-level TP2 sits close even when the next level gives the plan room, so judging the check on the next level while keeping the first level as TP2 should admit trades that are worth taking and leave every trade of the set unchanged.

Candidate hash `53fc45819ede`; set `ceb1939b66e6`; 1155 trades in the set; judged at 3 bps.

Failed because: diff -0.0280R < 0.05R per trade; better in 0 of 2 periods; needs 2

| bps | base R/trade | cand R/trade | diff/trade | 95% interval | base net R | cand net R | base maxDD | cand maxDD | base win | cand win | trades base->cand |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | +0.023 | -0.001 | -0.024 | -0.056 to +0.008 | +26.1 | -1.5 | 30.4 | 49.7 | 37.2% | 39.5% | 791->937 |
| 3 | +0.004 | -0.024 | -0.028 | -0.060 to +0.004 | +4.2 | -28.2 | 37.5 | 55.9 | 37.2% | 39.5% | 791->937 |
| 5 | -0.009 | -0.040 | -0.031 | -0.063 to +0.002 | -10.3 | -45.9 | 45.5 | 60.0 | 37.2% | 39.2% | 791->937 |

R per trade averages over every baseline trade; a trade the candidate skips counts 0 R (so a filter is credited only for the losers it removes minus the winners it removes).

At 3 bps:

- losers fixed: 42 of 497 baseline losers, +42.7R; flipped to no loss: 42; made worse: 0 (+0.0R)
- winners broken: 26 of 294 baseline winners, -43.9R; improved: 0 (+0.0R)
- skipped: 42 losers (+42.7R), 26 winners (-43.9R); reasons: {'position_open_admitted_trade': 68, 'position_open_on_coin': 150}
- trade count change: +146

Entry extension: entry detail `0482c9fc6b34`.
Refused by the live planned-reward check: 1251 signals (companion set `6f09cac1c2ff`). The candidate admits 364; 214 are taken, 150 find a position already open on the coin, and 68 trades of the set are not taken because an admitted trade is open. The slots are the 791 trades of the set plus the 364 admitted ones (the baseline takes none of them: 0 R).

| Period | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 2023-11..2024-10 | 473 | -0.043 | -0.058 | -0.014 | -6.8 | +61 |
| 2024-11..2025-10 | 682 | +0.036 | -0.001 | -0.038 | -25.6 | +85 |

| Coin | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| BTCUSDT | 189 | +0.065 | +0.035 | -0.029 | -5.5 | +29 |
| ETHUSDT | 267 | +0.018 | -0.023 | -0.041 | -10.9 | +45 |
| HYPEUSDT | 72 | -0.258 | -0.209 | +0.049 | +3.5 | +8 |
| TAOUSDT | 328 | +0.056 | +0.059 | +0.003 | +1.0 | +30 |
| ZECUSDT | 299 | -0.042 | -0.110 | -0.069 | -20.5 | +34 |

| Family | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| dline | 144 | +0.139 | +0.178 | +0.038 | +5.5 | -12 |
| nested | 1011 | -0.016 | -0.053 | -0.037 | -37.9 | +158 |

| Timeframe | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| 15m | 382 | +0.002 | -0.031 | -0.033 | -12.4 | +47 |
| 1h | 380 | +0.060 | +0.036 | -0.025 | -9.3 | +33 |
| 30m | 393 | -0.049 | -0.076 | -0.027 | -10.6 | +66 |

| Slot | trades | base R/trade | cand R/trade | diff/trade | diff net R | count change |
|---|---|---|---|---|---|---|
| admitted | 364 | +0.000 | -0.086 | -0.086 | -31.3 | +214 |
| set | 791 | +0.005 | +0.004 | -0.001 | -1.1 | -68 |

Better in 0 of 2 scored periods. Multiple testing: 47 dev trials so far (31 distinct candidates; one re-run on another trade set counts again; 21 on this set) and 0 candidates on the holdout. A random candidate passes a one-sided 95% interval about 2.5% of the time by luck, so expect about 0.00 false holdout passes by now.

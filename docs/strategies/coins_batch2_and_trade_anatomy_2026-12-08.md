# Second coin batch and where the trades lose (8 Dec 2026)

Research only. Nothing in `backend/`, `frontend/`, settings, Render, BloFin or Telegram was touched.
No setting was tuned or picked. Part B is diagnosis only. All numbers are in R (one R is what one
trade risks, from the entry to the first stop), after BloFin fees. This is history, not a promise.

Same scripts, window (1 Nov 2023 to 25 Nov 2026), filters, exits, fees, yearly blocks and verdict
rule as the 7 Dec SOL/XRP report (`sol_xrp_backtest_2026-12-07.md`) and the 8 Dec candidate screen
(`new_coins_backtest_2026-12-08.md`).

## 1. Short answer

**Part A, more coins.** Seven of the eight new coins were run. OP could not be: the bot's own
symbol check refuses `OPUSDT` (section 2). One pair passes "keep": **DOT Nested 30m** (+20.1R,
97 trades). Six are "watch", and the other 28 are "weak". BCH is the only new coin that is positive
with all five strategies together (+8.6R). Across all 18 coins run through these scripts, there are
90 coin and strategy rows, and together they lost 518R on 10,487 trades. **Luck alone explains the
top of the ranking.** If no row had any edge, about 16 rows would still earn "keep" by chance. Only
8 do, and no row is two standard errors above zero.

**Part B, where the R goes.** The detectors find trades that, before fees, are about break-even:
+112R on 10,487 trades, or +0.01R per trade. Then four things decide the result:

1. **Fees cost 630R**, more than the whole loss. On the closest stops, fees take more than the
   strategy earns.
2. **Trades whose stop is 3% or more away lose 356R** before and after fees, in all five
   strategies. They win less often and win less.
3. **SFP 1h loses 265R**, half of the total, and is negative even before fees.
4. **The stop is not too tight, and TP1 is not too far.** Most losers go the wrong way early
   (median within the first hour). Most winners dip only about 0.3R first. But TP1 closes only 15%,
   so a third of the trades that reach TP1 still lose about 0.8R.

The details and the candidate fixes are in section 6. None was tested.

## 2. Part A: what was run, and what was skipped

- **LTC, DOT, NEAR, APT, ARB, INJ, BCH:** full window. Every coin has Binance USD-M candles from
  November 2023. There are no missing minutes in the 1-minute candles the replay uses.
- **OP: skipped. The bot cannot trade it as written.** The detectors build their candles through
  the bot's own instrument code, and `require_linear_usdt_symbol` in
  `backend/src/app/market_contracts/identity.py` refuses any symbol shorter than 7 characters.
  `OPUSDT` has 6. (The same function then checks for a base of at least 2 letters, so the
  7-character rule looks like an oversight.) The data was downloaded, but no OP number exists.
  Adding OP would need a bot code change first, which is outside this research task.
- **APT data:** the monthly 2-hour archive for December 2024 failed once to download. It was
  replaced with the 31 daily archives for that month (the same candles), and APT was re-run from
  scratch.
- **Price ticks** (the smallest price step) were added to the two wrapper scripts: LTC 0.01,
  DOT 0.0001, NEAR 0.001, APT 0.0001, ARB 0.0001, INJ 0.001, BCH 0.01. DOT and APT changed to a
  finer tick during the window (DOT in mid 2026, APT in September 2024). The current, finer tick is
  used for the whole window. This only changes how finely stops and targets are rounded.

The verdict rule is unchanged from 7 Dec. **keep**: at least +0.10R per trade, positive in at least
2 of the 3 yearly blocks, at least 40 trades. **weak**: below +0.02R per trade. **watch**: the rest.

## 3. Part A: results per coin and strategy

Trades, win rate, net R, R per trade (± one standard error, a measure of how uncertain the average
is), net R per yearly block (trades in brackets), worst drawdown (largest fall from a peak), verdict.

| Coin | Strategy | Trades | Win | Net R | R/trade (±1 SE) | Nov23-Oct24 | Nov24-Oct25 | Nov25-Nov26 | Max DD | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| LTC | D-line 1h | 57 | 32% | -3.9 | -0.069 (±0.19) | -0.9 (11) | -0.8 (24) | -2.2 (22) | -7.5 | weak |
| LTC | Nested 1h | 68 | 34% | -14.6 | -0.215 (±0.14) | -0.4 (18) | -4.6 (31) | -9.6 (19) | -15.0 | weak |
| LTC | Nested 30m | 119 | 33% | -19.4 | -0.163 (±0.12) | -8.1 (34) | -5.1 (50) | -6.2 (35) | -24.6 | weak |
| LTC | Nested 15m (4h trend) | 89 | 40% | +0.9 | +0.010 (±0.13) | -5.1 (28) | +3.8 (38) | +2.2 (23) | -15.2 | weak |
| LTC | SFP 1h | 174 | 32% | -27.5 | -0.158 (±0.10) | -1.2 (45) | -8.0 (63) | -18.3 (66) | -31.3 | weak |
| DOT | D-line 1h | 78 | 22% | -17.4 | -0.223 (±0.17) | -18.3 (24) | +9.6 (32) | -8.7 (22) | -24.2 | weak |
| DOT | Nested 1h | 56 | 39% | -1.2 | -0.021 (±0.17) | -5.8 (26) | +5.5 (22) | -0.8 (8) | -11.9 | weak |
| DOT | Nested 30m | 97 | 47% | +20.1 | +0.207 (±0.14) | -2.6 (32) | +16.7 (38) | +6.0 (27) | -9.0 | keep |
| DOT | Nested 15m (4h trend) | 105 | 40% | -2.4 | -0.023 (±0.12) | -12.1 (36) | +5.7 (40) | +4.0 (29) | -20.9 | weak |
| DOT | SFP 1h | 231 | 36% | -29.1 | -0.126 (±0.08) | +1.6 (74) | -17.0 (82) | -13.7 (75) | -38.0 | weak |
| NEAR | D-line 1h | 111 | 23% | -16.3 | -0.147 (±0.15) | -10.6 (37) | -6.6 (38) | +0.9 (36) | -23.2 | weak |
| NEAR | Nested 1h | 70 | 41% | -5.0 | -0.071 (±0.14) | -5.0 (28) | +1.7 (22) | -1.6 (20) | -10.6 | weak |
| NEAR | Nested 30m | 124 | 38% | -8.7 | -0.070 (±0.11) | -7.4 (45) | -5.5 (38) | +4.2 (41) | -18.1 | weak |
| NEAR | Nested 15m (4h trend) | 119 | 35% | -6.8 | -0.057 (±0.12) | -13.2 (43) | +2.0 (51) | +4.4 (25) | -20.3 | weak |
| NEAR | SFP 1h | 264 | 41% | +12.6 | +0.048 (±0.08) | +13.0 (85) | +14.7 (90) | -15.1 (89) | -18.8 | watch |
| APT | D-line 1h | 98 | 22% | -9.0 | -0.091 (±0.17) | +9.8 (35) | -10.8 (30) | -7.9 (33) | -20.3 | weak |
| APT | Nested 1h | 62 | 31% | -9.8 | -0.158 (±0.16) | +4.1 (18) | -13.9 (29) | -0.0 (15) | -18.8 | weak |
| APT | Nested 30m | 122 | 39% | -3.6 | -0.029 (±0.12) | -0.1 (38) | +0.4 (45) | -3.9 (39) | -17.6 | weak |
| APT | Nested 15m (4h trend) | 145 | 42% | +11.5 | +0.079 (±0.11) | +0.7 (39) | +10.3 (55) | +0.5 (51) | -11.9 | watch |
| APT | SFP 1h | 230 | 36% | -2.4 | -0.010 (±0.09) | +2.9 (82) | -4.7 (75) | -0.5 (73) | -16.9 | weak |
| ARB | D-line 1h | 95 | 18% | -40.4 | -0.426 (±0.13) | -14.1 (28) | -12.7 (29) | -13.7 (38) | -45.9 | weak |
| ARB | Nested 1h | 85 | 36% | -5.5 | -0.064 (±0.14) | -3.0 (27) | +0.3 (34) | -2.8 (24) | -8.9 | weak |
| ARB | Nested 30m | 101 | 43% | +6.8 | +0.068 (±0.13) | +2.4 (29) | -3.3 (39) | +7.8 (33) | -9.3 | watch |
| ARB | Nested 15m (4h trend) | 131 | 41% | +1.5 | +0.012 (±0.11) | -4.0 (52) | +12.5 (47) | -7.0 (32) | -14.5 | weak |
| ARB | SFP 1h | 249 | 36% | -22.5 | -0.090 (±0.08) | +5.0 (72) | -16.4 (88) | -11.0 (89) | -34.6 | weak |
| INJ | D-line 1h | 126 | 21% | -23.5 | -0.186 (±0.14) | -21.8 (41) | +2.2 (48) | -3.9 (37) | -30.2 | weak |
| INJ | Nested 1h | 91 | 34% | -16.6 | -0.183 (±0.12) | -5.8 (34) | -1.5 (27) | -9.4 (30) | -21.3 | weak |
| INJ | Nested 30m | 150 | 38% | -10.8 | -0.072 (±0.10) | -6.6 (42) | -1.1 (50) | -3.1 (58) | -15.2 | weak |
| INJ | Nested 15m (4h trend) | 166 | 36% | -16.1 | -0.097 (±0.10) | -22.3 (47) | -0.3 (66) | +6.4 (53) | -27.9 | weak |
| INJ | SFP 1h | 265 | 36% | -12.2 | -0.046 (±0.08) | -1.3 (94) | -4.6 (89) | -6.2 (82) | -32.0 | weak |
| BCH | D-line 1h | 66 | 30% | +9.0 | +0.136 (±0.23) | -12.2 (27) | +22.7 (19) | -1.5 (20) | -14.2 | watch |
| BCH | Nested 1h | 66 | 32% | -14.6 | -0.221 (±0.14) | -8.5 (23) | -7.6 (18) | +1.5 (25) | -20.3 | weak |
| BCH | Nested 30m | 91 | 43% | +7.4 | +0.081 (±0.14) | +5.3 (25) | +5.0 (35) | -2.9 (31) | -11.6 | watch |
| BCH | Nested 15m (4h trend) | 108 | 34% | -8.2 | -0.076 (±0.13) | +10.2 (38) | -3.4 (32) | -14.9 (38) | -28.7 | weak |
| BCH | SFP 1h | 185 | 38% | +15.0 | +0.081 (±0.11) | +4.3 (58) | -0.4 (67) | +11.2 (60) | -17.5 | watch |

All five strategies together, per coin: BCH +8.6R, APT -13.3R, NEAR -24.2R, DOT -30.0R,
ARB -60.1R, LTC -64.5R, INJ -79.2R. These sums ignore the live rule of one position per coin
across strategies, so they are rough.

In plain words:

- **DOT Nested 30m (keep):** +20.1R, +0.21R per trade, but +16.7R of it came from one year. Nested
  30m lost on 13 of the 18 coins.
- **Watch:** BCH SFP 1h (+15.0R), NEAR SFP 1h (+12.6R, but -15.1R in the last year), APT Nested 15m
  (+11.5R), BCH D-line 1h (+9.0R, one good year), BCH Nested 30m (+7.4R), ARB Nested 30m (+6.8R).
- **The worst D-line row so far:** ARB, -40.4R on 95 trades, negative in every year, 18% wins.

## 4. Part A: all 18 coins in one ranking

Sorted by net R. BTC, ETH, ZEC, SOL and XRP are the 7 Dec runs. BNB, DOGE, LINK, AVAX, ADA and SUI
are the 8 Dec runs. The rest are new. All 18 went through the same scripts and filters, and each
earlier row equals its report's number. TAO and HYPE were never run through these scripts, so they
are not in the ranking. OP is missing for the reason in section 2.

| Rank | Coin | Strategy | Trades | Net R | R/trade (±1 SE) | Nov23-Oct24 | Nov24-Oct25 | Nov25-Nov26 | Verdict |
|---|---|---|---|---|---|---|---|---|---|
| 1 | ETH | D-line 1h | 53 | +27.1 | +0.512 (±0.26) | +14.0 | +4.1 | +9.1 | keep |
| 2 | AVAX | Nested 15m (4h trend) | 146 | +25.4 | +0.174 (±0.11) | -4.2 | +21.2 | +8.4 | keep |
| 3 | DOT | Nested 30m | 97 | +20.1 | +0.207 (±0.14) | -2.6 | +16.7 | +6.0 | keep |
| 4 | ZEC | Nested 15m (4h trend) | 124 | +19.3 | +0.156 (±0.12) | +7.7 | +8.3 | +3.3 | keep |
| 5 | DOGE | Nested 30m | 114 | +15.6 | +0.136 (±0.12) | -1.9 | +19.3 | -1.8 | watch |
| 6 | BTC | SFP 1h | 108 | +15.5 | +0.144 (±0.13) | -1.5 | +7.4 | +9.7 | keep |
| 7 | BCH | SFP 1h | 185 | +15.0 | +0.081 (±0.11) | +4.3 | -0.4 | +11.2 | watch |
| 8 | ZEC | D-line 1h | 107 | +13.9 | +0.130 (±0.19) | +6.1 | +8.2 | -0.4 | keep |
| 9 | LINK | D-line 1h | 73 | +13.8 | +0.189 (±0.21) | -4.6 | +10.9 | +7.6 | keep |
| 10 | NEAR | SFP 1h | 264 | +12.6 | +0.048 (±0.08) | +13.0 | +14.7 | -15.1 | watch |
| 11 | ZEC | Nested 1h | 69 | +11.7 | +0.170 (±0.15) | +0.3 | -4.2 | +15.7 | keep |
| 12 | APT | Nested 15m (4h trend) | 145 | +11.5 | +0.079 (±0.11) | +0.7 | +10.3 | +0.5 | watch |
| 13 | BCH | D-line 1h | 66 | +9.0 | +0.136 (±0.23) | -12.2 | +22.7 | -1.5 | watch |
| 14 | BCH | Nested 30m | 91 | +7.4 | +0.081 (±0.14) | +5.3 | +5.0 | -2.9 | watch |
| 15 | ARB | Nested 30m | 101 | +6.8 | +0.068 (±0.13) | +2.4 | -3.3 | +7.8 | watch |
| 16 | BNB | Nested 1h | 61 | +5.2 | +0.085 (±0.16) | +4.1 | +2.1 | -1.1 | watch |
| 17 | SOL | Nested 1h | 69 | +4.6 | +0.067 (±0.16) | -1.5 | +7.1 | -1.0 | watch |
| 18 | XRP | Nested 15m (4h trend) | 102 | +4.3 | +0.042 (±0.13) | -3.8 | +4.4 | +3.7 | watch |
| 19 | BTC | Nested 1h | 43 | +3.6 | +0.084 (±0.20) | +3.5 | -2.4 | +2.5 | watch |
| 20 | SUI | SFP 1h | 172 | +3.6 | +0.021 (±0.11) | +3.3 | +0.3 | +0.0 | watch |
| 21 | ADA | D-line 1h | 81 | +3.2 | +0.040 (±0.21) | -9.7 | +16.3 | -3.4 | watch |
| 22 | XRP | Nested 1h | 46 | +2.7 | +0.059 (±0.19) | -3.4 | +8.1 | -2.0 | watch |
| 23 | ARB | Nested 15m (4h trend) | 131 | +1.5 | +0.012 (±0.11) | -4.0 | +12.5 | -7.0 | weak |
| 24 | BTC | Nested 30m | 69 | +1.5 | +0.022 (±0.16) | -4.4 | +4.2 | +1.7 | watch |
| 25 | BTC | Nested 15m (4h trend) | 62 | +1.2 | +0.020 (±0.17) | +0.8 | +9.3 | -8.9 | weak |
| 26 | LTC | Nested 15m (4h trend) | 89 | +0.9 | +0.010 (±0.13) | -5.1 | +3.8 | +2.2 | weak |
| 27 | BTC | D-line 1h | 25 | +0.8 | +0.031 (±0.40) | -7.5 | +6.5 | +1.7 | watch |
| 28 | SOL | SFP 1h | 224 | +0.2 | +0.001 (±0.09) | +7.0 | +7.6 | -14.5 | weak |
| 29 | ETH | Nested 1h | 53 | -0.0 | -0.000 (±0.19) | -3.0 | +1.8 | +1.2 | weak |
| 30 | ADA | Nested 1h | 78 | -0.2 | -0.002 (±0.14) | +0.5 | +0.1 | -0.8 | weak |
| 31 | SUI | Nested 1h | 56 | -0.3 | -0.005 (±0.16) | +3.2 | -1.8 | -1.7 | weak |
| 32 | LINK | Nested 30m | 120 | -0.9 | -0.007 (±0.11) | -1.4 | +6.0 | -5.5 | weak |
| 33 | DOT | Nested 1h | 56 | -1.2 | -0.021 (±0.17) | -5.8 | +5.5 | -0.8 | weak |
| 34 | ADA | Nested 15m (4h trend) | 115 | -1.6 | -0.014 (±0.12) | -4.9 | -1.6 | +4.9 | weak |
| 35 | ETH | Nested 30m | 80 | -1.7 | -0.022 (±0.15) | +0.3 | +6.1 | -8.1 | weak |
| 36 | LINK | Nested 1h | 78 | -2.2 | -0.029 (±0.14) | -3.4 | +3.5 | -2.3 | weak |
| 37 | XRP | D-line 1h | 74 | -2.4 | -0.032 (±0.20) | -11.8 | +16.8 | -7.3 | weak |
| 38 | DOT | Nested 15m (4h trend) | 105 | -2.4 | -0.023 (±0.12) | -12.1 | +5.7 | +4.0 | weak |
| 39 | APT | SFP 1h | 230 | -2.4 | -0.010 (±0.09) | +2.9 | -4.7 | -0.5 | weak |
| 40 | ZEC | Nested 30m | 133 | -2.8 | -0.021 (±0.11) | -11.5 | +0.5 | +8.2 | weak |
| 41 | APT | Nested 30m | 122 | -3.6 | -0.029 (±0.12) | -0.1 | +0.4 | -3.9 | weak |
| 42 | SUI | D-line 1h | 111 | -3.7 | -0.034 (±0.16) | +4.9 | -12.4 | +3.8 | weak |
| 43 | LTC | D-line 1h | 57 | -3.9 | -0.069 (±0.19) | -0.9 | -0.8 | -2.2 | weak |
| 44 | DOGE | D-line 1h | 80 | -4.7 | -0.059 (±0.19) | +0.6 | +7.7 | -13.0 | weak |
| 45 | NEAR | Nested 1h | 70 | -5.0 | -0.071 (±0.14) | -5.0 | +1.7 | -1.6 | weak |
| 46 | ARB | Nested 1h | 85 | -5.5 | -0.064 (±0.14) | -3.0 | +0.3 | -2.8 | weak |
| 47 | NEAR | Nested 15m (4h trend) | 119 | -6.8 | -0.057 (±0.12) | -13.2 | +2.0 | +4.4 | weak |
| 48 | DOGE | Nested 1h | 60 | -6.8 | -0.114 (±0.16) | +2.1 | -5.4 | -3.5 | weak |
| 49 | AVAX | Nested 1h | 69 | -7.5 | -0.108 (±0.15) | -5.4 | -1.1 | -1.0 | weak |
| 50 | BCH | Nested 15m (4h trend) | 108 | -8.2 | -0.076 (±0.13) | +10.2 | -3.4 | -14.9 | weak |
| 51 | SUI | Nested 30m | 135 | -8.3 | -0.062 (±0.11) | -5.5 | +2.1 | -4.9 | weak |
| 52 | ADA | Nested 30m | 100 | -8.4 | -0.084 (±0.12) | -1.0 | -7.3 | -0.1 | weak |
| 53 | NEAR | Nested 30m | 124 | -8.7 | -0.070 (±0.11) | -7.4 | -5.5 | +4.2 | weak |
| 54 | XRP | Nested 30m | 80 | -8.8 | -0.110 (±0.14) | -9.3 | +0.9 | -0.3 | weak |
| 55 | BNB | Nested 30m | 87 | -8.8 | -0.101 (±0.14) | -5.2 | +4.9 | -8.5 | weak |
| 56 | BNB | Nested 15m (4h trend) | 89 | -8.9 | -0.100 (±0.13) | -3.4 | -8.8 | +3.3 | weak |
| 57 | APT | D-line 1h | 98 | -9.0 | -0.091 (±0.17) | +9.8 | -10.8 | -7.9 | weak |
| 58 | SOL | D-line 1h | 90 | -9.3 | -0.104 (±0.17) | -14.0 | +6.3 | -1.7 | weak |
| 59 | SUI | Nested 15m (4h trend) | 135 | -9.6 | -0.071 (±0.11) | -1.7 | -0.9 | -7.1 | weak |
| 60 | APT | Nested 1h | 62 | -9.8 | -0.158 (±0.16) | +4.1 | -13.9 | -0.0 | weak |
| 61 | INJ | Nested 30m | 150 | -10.8 | -0.072 (±0.10) | -6.6 | -1.1 | -3.1 | weak |
| 62 | BNB | D-line 1h | 30 | -10.9 | -0.362 (±0.23) | -2.5 | -4.0 | -4.3 | weak |
| 63 | LINK | Nested 15m (4h trend) | 127 | -11.0 | -0.086 (±0.11) | -7.4 | +3.8 | -7.5 | weak |
| 64 | SOL | Nested 15m (4h trend) | 124 | -11.9 | -0.096 (±0.11) | -2.8 | -6.6 | -2.5 | weak |
| 65 | INJ | SFP 1h | 265 | -12.2 | -0.046 (±0.08) | -1.3 | -4.6 | -6.2 | weak |
| 66 | DOGE | Nested 15m (4h trend) | 126 | -12.8 | -0.101 (±0.11) | -17.5 | +1.4 | +3.3 | weak |
| 67 | ETH | SFP 1h | 156 | -13.3 | -0.085 (±0.11) | -1.2 | -2.0 | -10.1 | weak |
| 68 | ETH | Nested 15m (4h trend) | 88 | -13.5 | -0.154 (±0.13) | -9.5 | +2.7 | -6.8 | weak |
| 69 | SOL | Nested 30m | 135 | -13.9 | -0.103 (±0.10) | -4.0 | -3.9 | -6.0 | weak |
| 70 | XRP | SFP 1h | 190 | -14.4 | -0.076 (±0.09) | -7.6 | -10.0 | +3.2 | weak |
| 71 | BCH | Nested 1h | 66 | -14.6 | -0.221 (±0.14) | -8.5 | -7.6 | +1.5 | weak |
| 72 | LTC | Nested 1h | 68 | -14.6 | -0.215 (±0.14) | -0.4 | -4.6 | -9.6 | weak |
| 73 | INJ | Nested 15m (4h trend) | 166 | -16.1 | -0.097 (±0.10) | -22.3 | -0.3 | +6.4 | weak |
| 74 | NEAR | D-line 1h | 111 | -16.3 | -0.147 (±0.15) | -10.6 | -6.6 | +0.9 | weak |
| 75 | INJ | Nested 1h | 91 | -16.6 | -0.183 (±0.12) | -5.8 | -1.5 | -9.4 | weak |
| 76 | AVAX | Nested 30m | 135 | -17.1 | -0.127 (±0.10) | -12.4 | +5.7 | -10.5 | weak |
| 77 | DOT | D-line 1h | 78 | -17.4 | -0.223 (±0.17) | -18.3 | +9.6 | -8.7 | weak |
| 78 | ZEC | SFP 1h | 271 | -18.4 | -0.068 (±0.08) | -0.8 | -12.1 | -5.6 | weak |
| 79 | LTC | Nested 30m | 119 | -19.4 | -0.163 (±0.12) | -8.1 | -5.1 | -6.2 | weak |
| 80 | BNB | SFP 1h | 132 | -21.8 | -0.165 (±0.11) | +3.4 | -18.3 | -6.8 | weak |
| 81 | ARB | SFP 1h | 249 | -22.5 | -0.090 (±0.08) | +5.0 | -16.4 | -11.0 | weak |
| 82 | ADA | SFP 1h | 214 | -22.7 | -0.106 (±0.09) | +14.4 | -28.1 | -9.1 | weak |
| 83 | AVAX | D-line 1h | 90 | -23.1 | -0.256 (±0.15) | -16.3 | -0.2 | -6.6 | weak |
| 84 | INJ | D-line 1h | 126 | -23.5 | -0.186 (±0.14) | -21.8 | +2.2 | -3.9 | weak |
| 85 | AVAX | SFP 1h | 254 | -24.4 | -0.096 (±0.09) | -21.6 | +3.3 | -6.1 | weak |
| 86 | LTC | SFP 1h | 174 | -27.5 | -0.158 (±0.10) | -1.2 | -8.0 | -18.3 | weak |
| 87 | DOT | SFP 1h | 231 | -29.1 | -0.126 (±0.08) | +1.6 | -17.0 | -13.7 | weak |
| 88 | ARB | D-line 1h | 95 | -40.4 | -0.426 (±0.13) | -14.1 | -12.7 | -13.7 | weak |
| 89 | DOGE | SFP 1h | 219 | -48.5 | -0.221 (±0.08) | -5.0 | -29.6 | -13.9 | weak |
| 90 | LINK | SFP 1h | 231 | -54.4 | -0.235 (±0.08) | -17.3 | -32.7 | -4.4 | weak |

**How many rows would look good by luck alone?** Rows: 90. Positive: 28 (luck alone: about 45). At least 1 standard error above zero: 7 (luck alone: about 14). At least 2 standard errors above zero: 0 (luck alone: about 2.1). 'keep': 8 (luck alone, measured: about 16.5). Net R over all rows: -518.1 on 10487 trades.

In plain words: if every row had exactly zero edge, about half would be positive, about 14 would be
one standard error above zero and about 2 would be two above. Here 28 are positive, 7 are one
standard error above zero and none are two above. That is fewer than chance gives, because the
average row loses (mostly fees, section 6). "keep" is a weak filter at these sample sizes: a
zero-edge row with about 100 trades passes it about one time in five. **The top of this table is
what luck on top of a slightly losing average looks like.** No row stands out as a proven edge.
Before any coin is added, it needs a test on data no choice has seen. The usual candidate is
2020 to 2023, which exists for the older coins only.

## 5. Part B: anatomy of 10,487 trades

**What was measured.** Every trade in the ranking above (the trades the live filters take, one
position per coin per strategy and chart) was replayed again through the same simulator. The replay
was checked to give exactly the same result, and the price path of each trade was read minute by
minute from the 1-minute candles. Script: `research/backtests/trade_anatomy.py`.

**The exits in one line** (the live demo exits, unchanged): TP1 closes 15%, TP2 50% and TP3 20%,
and the last 15% (the "runner") follows the low or high of the last 5 closed candles once every
target is filled. When no third level exists, TP2 closes 70%. The stop does not move after TP1.
Nested and SFP put TP1 at 0.75R. D-line puts TP1 halfway to its structure level.

### 5.1 How trades end

Each cell: share of trades, total R, average R per trade.

- **Stopped before TP1:** the first stop was hit before any target.
- **TP1 / TP2 hit, then stopped:** that many targets filled, and the rest went back to the first
  stop.
- **TP3 hit:** all three targets filled, and the runner then trailed out.
- **Runner trail exit:** only two targets existed, both filled, and the runner trailed out.
- **Still open:** open on 25 Nov 2026, valued at the last price.

| Outcome | D-line 1h | Nested 1h | Nested 30m | Nested 15m (4h trend) | SFP 1h | All |
|---|---|---|---|---|---|---|
| Stopped before TP1 | 60%, -916.9R, -1.05 | 43%, -531.0R, -1.05 | 41%, -880.2R, -1.07 | 41%, -935.8R, -1.08 | 43%, -1695.9R, -1.05 | 45%, -4959.8R, -1.06 |
| TP1 hit, then stopped | 14%, -136.3R, -0.66 | 19%, -172.5R, -0.79 | 20%, -318.6R, -0.80 | 20%, -346.5R, -0.82 | 22%, -648.4R, -0.79 | 20%, -1622.3R, -0.78 |
| TP2 hit, then stopped | 4%, +71.6R, +1.17 | 7%, +30.1R, +0.39 | 7%, +53.1R, +0.40 | 5%, +36.9R, +0.38 | 7%, +115.9R, +0.42 | 6%, +307.7R, +0.48 |
| TP3 hit (runner then trailed) | 13%, +564.7R, +2.97 | 22%, +423.9R, +1.66 | 17%, +590.4R, +1.74 | 12%, +415.6R, +1.72 | 21%, +1496.8R, +1.88 | 17%, +3491.4R, +1.92 |
| Runner trail exit (two-target ladder, after TP2) | 8%, +318.6R, +2.77 | 10%, +193.3R, +1.60 | 15%, +493.4R, +1.65 | 23%, +791.2R, +1.67 | 7%, +459.1R, +1.79 | 12%, +2255.6R, +1.78 |
| Still open at the end of the data | 0%, +1.8R, +1.79 | 0%, -0.2R, -0.09 | 0 | 0 | 0%, +7.8R, +2.60 | 0%, +9.4R, +1.57 |
| **All trades** | 1445, -96.6R | 1180, -56.4R | 1992, -61.8R | 2101, -38.6R | 3769, -264.7R | 10487, -518.1R |

Almost half of all trades (45%) are stopped before TP1, and they cost 1.06R each, slightly more than
1R because of fees and gaps. Another 20% reach TP1 and still lose 0.78R. All the profit comes from
the 35% that reach TP2 or further.

### 5.2 Winners, losers and fees

"Break-even win rate" is the win rate that would make the strategy exactly zero, given its average
winner and average loser. "Gross" is before fees.

| Strategy | Trades | Win rate | Avg winner | Avg loser | Break-even win rate | Net R/trade | Fees R/trade | Gross R/trade | Median TP1 distance (R) | Runner R total |
|---|---|---|---|---|---|---|---|---|---|---|
| D-line 1h | 1445 | 25% | +2.61 | -0.98 | 27% | -0.067 | -0.052 | -0.015 | 1.41 | +172.1 |
| Nested 1h | 1180 | 38% | +1.43 | -0.97 | 40% | -0.048 | -0.051 | +0.003 | 0.75 | +124.0 |
| Nested 30m | 1992 | 39% | +1.47 | -0.98 | 40% | -0.031 | -0.067 | +0.036 | 0.75 | +213.2 |
| Nested 15m (4h trend) | 2101 | 39% | +1.53 | -0.99 | 39% | -0.018 | -0.081 | +0.062 | 0.75 | +226.9 |
| SFP 1h | 3769 | 35% | +1.56 | -0.96 | 38% | -0.070 | -0.051 | -0.019 | 0.75 | +398.8 |
| All | 10487 | 36% | +1.62 | -0.98 | 38% | -0.049 | -0.060 | +0.011 | 0.75 | +1134.9 |

Every strategy wins less often than it needs to, or just as often. Before fees, all five together
make +0.011R per trade. Fees take 0.060R per trade.

**By fee cost.** The fee is a fixed share of the price (0.06% in and 0.06% out), so a close stop
pays more fee per R than a far stop. The rows below sort all trades by how much fee they paid in R,
which is roughly how far away the stop was.

| Fees per trade | Roughly a stop this far away | Trades | Gross R/trade | Fees R/trade | Net R/trade | Net R |
|---|---|---|---|---|---|---|
| 0.00 to 0.04R | 3% or more | 3053 | -0.088 | -0.029 | -0.117 | -356.4 |
| 0.04 to 0.08R | 1.5% to 3% | 5243 | +0.052 | -0.058 | -0.006 | -31.7 |
| 0.08 to 0.12R | 1% to 1.5% | 1593 | +0.036 | -0.096 | -0.060 | -96.0 |
| 0.12R or more | under 1% | 598 | +0.084 | -0.141 | -0.057 | -34.0 |

The far-stop trades (3% or more) are the worst before fees in every strategy: D-line -0.17R per
trade, Nested 1h -0.10, Nested 30m -0.05, Nested 15m -0.04, SFP -0.09. They win less often (33% vs
36% to 38%) and their winners are smaller. The middle group (stop 1.5% to 3%) is about break-even
after fees. The closest stops make money before fees and lose it to fees.

### 5.3 Losers: did they first go our way? (MFE)

MFE (maximum favourable excursion) is how far the price moved in our favour, in R, before the trade
was stopped. "Reached half of TP1" uses each trade's own TP1. For Nested and SFP, no stopped trade
can reach 0.75R, because TP1 would then have filled.

| Strategy | Stopped before TP1 | Total R | MFE >= 0.25R | >= 0.5R | >= 0.75R | >= 1R | Median MFE | Median TP1 distance (R) | Reached half of TP1 |
|---|---|---|---|---|---|---|---|---|---|
| D-line 1h | 872 (60%) | -916.9 | 66% | 43% | 28% | 17% | 0.42 | 1.49 | 30% |
| Nested 1h | 506 (43%) | -531.0 | 52% | 21% | 0% | 0% | 0.27 | 0.75 | 37% |
| Nested 30m | 824 (41%) | -880.2 | 50% | 22% | 0% | 0% | 0.25 | 0.75 | 35% |
| Nested 15m (4h trend) | 865 (41%) | -935.8 | 52% | 22% | 0% | 0% | 0.27 | 0.75 | 35% |
| SFP 1h | 1614 (43%) | -1695.9 | 51% | 24% | 0% | 0% | 0.26 | 0.75 | 36% |
| All | 4681 (45%) | -4959.8 | 54% | 27% | 5% | 3% | 0.28 | 0.75 | 35% |

Half of the trades stopped before TP1 were up 0.25R at some point, and a quarter were up 0.5R. For
Nested and SFP, only about a third got halfway to TP1. So TP1 at 0.75R is not "just out of reach"
for most losers: most never got close. D-line is different. Its TP1 sits a median 1.5R away, 28% of
its stopped trades got past 0.75R, and 17% got past 1R before turning round.

### 5.4 Winners: how far did they go against us first? (MAE)

MAE (maximum adverse excursion) is how far the price moved against us, in R, before TP1 filled. It
tells whether a closer stop would have kept the winners.

| Strategy | Winners | Median MAE | 75th pct | 90th pct | MAE >= 0.25R | >= 0.5R | >= 0.75R | Median MAE, whole trade |
|---|---|---|---|---|---|---|---|---|
| D-line 1h | 367 | 0.40 | 0.65 | 0.86 | 65% | 41% | 19% | 0.56 |
| Nested 1h | 454 | 0.30 | 0.56 | 0.80 | 57% | 30% | 14% | 0.50 |
| Nested 30m | 772 | 0.30 | 0.56 | 0.82 | 55% | 29% | 13% | 0.51 |
| Nested 15m (4h trend) | 812 | 0.26 | 0.54 | 0.80 | 51% | 29% | 13% | 0.45 |
| SFP 1h | 1331 | 0.28 | 0.54 | 0.79 | 54% | 28% | 12% | 0.54 |
| All | 3736 | 0.29 | 0.56 | 0.81 | 55% | 30% | 13% | 0.51 |

The median winner dipped only 0.29R before TP1. But 30% of winners dipped 0.5R or more, and those
1,115 winners made +1,862R. A stop at half the distance would have closed them at a loss, and it
would also double the fee per R. **The stop is not clearly too tight, and a closer stop is not a
free gain.**

### 5.5 Losers: how fast?

Hours from the entry, for trades stopped before TP1.

| Strategy | Median time to stop | Median time to MFE | Stopped within 1 candle | Stopped within 4 candles |
|---|---|---|---|---|
| D-line 1h | 7.6 | 1.5 | 6% | 30% |
| Nested 1h | 8.6 | 0.7 | 3% | 26% |
| Nested 30m | 3.6 | 0.3 | 2% | 25% |
| Nested 15m (4h trend) | 2.1 | 0.2 | 2% | 23% |
| SFP 1h | 6.2 | 0.9 | 4% | 33% |

The best moment of a losing trade comes early, a median of 0.2 to 1.5 hours after the entry. The
stop comes hours later. The typical loser goes a little our way, turns within the first candle or
two, and then drifts to the stop. Very few are stopped inside the first candle (2% to 6%).

### 5.6 Long and short, and by year

Each cell: trades, win rate, net R, R per trade, share stopped before TP1.

| Strategy | Long | Short |
|---|---|---|
| D-line 1h | 697, 26%, -22.2R, -0.032, 61% | 748, 25%, -74.4R, -0.099, 59% |
| Nested 1h | 606, 37%, -41.0R, -0.068, 43% | 574, 40%, -15.4R, -0.027, 43% |
| Nested 30m | 1072, 38%, -49.6R, -0.046, 43% | 920, 40%, -12.2R, -0.013, 40% |
| Nested 15m (4h trend) | 1051, 37%, -52.4R, -0.050, 42% | 1050, 41%, +13.9R, +0.013, 40% |
| SFP 1h | 1996, 35%, -175.4R, -0.088, 44% | 1773, 36%, -89.3R, -0.050, 42% |
| All | 5422, 35%, -340.6R, -0.063, 45% | 5065, 36%, -177.5R, -0.035, 44% |

| Strategy | Nov23-Oct24 | Nov24-Oct25 | Nov25-Nov26 |
|---|---|---|---|
| D-line 1h | 479, 23%, -108.8R, -0.227, 63% | 547, 30%, +63.8R, +0.117, 56% | 419, 23%, -51.6R, -0.123, 63% |
| Nested 1h | 395, 39%, -27.3R, -0.069, 43% | 438, 37%, -12.4R, -0.028, 43% | 347, 40%, -16.7R, -0.048, 43% |
| Nested 30m | 618, 37%, -73.6R, -0.119, 43% | 762, 41%, +45.5R, +0.060, 39% | 612, 38%, -33.8R, -0.055, 43% |
| Nested 15m (4h trend) | 681, 34%, -92.5R, -0.136, 43% | 846, 41%, +63.9R, +0.076, 40% | 574, 40%, -10.1R, -0.018, 41% |
| SFP 1h | 1246, 38%, -2.8R, -0.002, 41% | 1413, 34%, -150.7R, -0.107, 45% | 1110, 35%, -111.2R, -0.100, 42% |
| All | 3419, 35%, -305.0R, -0.089, 45% | 4006, 36%, +10.2R, +0.003, 44% | 3062, 35%, -223.3R, -0.073, 45% |

Longs lost more than shorts in four of the five strategies. D-line is the exception: its shorts
lost 74R. Most of these coins fell over the window, especially in the last year. D-line, Nested 30m
and Nested 15m made money in the middle year (Nov 2024 to Oct 2025) and lost in the other two.
Nested 1h lost a little every year. SFP was flat in the first year and lost in the last two. Within
each strategy, the share of trades stopped before TP1 moves only a few points from year to year.
What changes is how far the winners run.

## 6. Observations, ranked by how much R they explain

Total: -518R on 10,487 trades. The groups overlap (for example, many SFP trades are far-stop
trades), so the numbers do not add up to the total.

1. **Fees: 630R.** Before fees the trades make +112R. After fees they make -518R. Fees hurt most on
   the closest stops: Nested 15m makes +131R before fees and -39R after, and Nested 30m makes +73R
   and -62R. *Candidate fix to pre-register:* enter with a resting limit order (the maker fee is
   0.02% instead of 0.06%) on Nested 15m and 30m, or tighten the live fee rule (fees under 20% of
   the risk today) to, say, 10%. Neither has been tested for Nested.
2. **Far stops: 3,053 trades with a stop 3% or more away lost 356R**, negative before fees in all
   five strategies and spread over all 18 coins. *Candidate fix:* a maximum stop distance, for
   example skip a signal whose stop is more than 3% away, pre-registered and run on 2020-2023 data.
   This split was found by looking at the results, so it must be tested on data that was not
   looked at.
3. **SFP 1h: 265R**, half of the total loss. It is negative before fees (-73R), negative on 13 of
   18 coins, and has been the weakest family in every report since November. *Candidate fix:*
   switch SFP 1h off on the demo until a fresh-data check of the bot's SFP passes. That check
   should compare this stepped ladder with the single full-size target the 26 Nov report assumed.
4. **Reaching TP1 does not protect the trade.** 2,068 trades (20%) filled TP1 and then went back to
   the first stop, -1,622R in total, -0.78R each. That is 36% of all trades that fill TP1. TP1
   closes only 15%, so a TP1 hit banks about +0.11R. Moving the stop after TP1 (to break-even or
   to -0.5R) was already tested on 2 Dec and 5 Dec and cost more in cut-short winners than it
   saved (`breakeven_check_2026-12-02.md`, `trade_set_v2_2026-12-05.md`). *Candidate fix, not yet
   tested:* a larger TP1 share, for example 33% or 50% at TP1, with the same stop.
5. **Most losers are wrong from the start, not stopped too early.** 45% of trades lose about 1R
   before TP1. Their best moment comes in the first hour, and only about a third get halfway to TP1.
   Winners dip a median of only 0.29R. So the entries pick the wrong direction about as often as
   the win rates show (25% to 39%, at or below break-even), and changing the stop or TP1 distance
   does not fix that. *Candidate fix:* an entry filter that is not yet live everywhere. For example,
   the 4h-trend agreement already used on Nested 15m (the least-losing Nested chart here) could be
   applied to Nested 30m and 1h and to D-line, pre-registered on 2020-2023.

Answer to the owner's question: **the entries are the main problem, then fees.** The stop distance
and TP1 distance are not where most of the R goes, with two exceptions: very far stops are bad
trades, and D-line's TP1 is far enough away that 17% of its losers had been up 1R.

## 7. Caveats

- **Diagnosis, not a test.** Nothing here was pre-registered, and every split (fee buckets, years,
  long and short) was read after the results were known. Each candidate fix needs its own
  pre-registration and a test on unseen data (2020-2023) before it goes near the demo.
- **The same simulator gaps as on 7 Dec** (section 3 of that report): Nested TP2/TP3 look back 120
  higher-chart candles where live looks back about 64; SFP uses the stepped ladder; one position per
  coin is applied inside each strategy and chart only; no slippage or funding; Binance prices stand
  in for BloFin; entry is the next candle's open.
- **Inside one minute** the simulator assumes the stop came first. MFE on stopped trades therefore
  ignores the stop minute, and MAE counts it.
- **Coins overlap in time.** Many coins move together, so the 10,487 trades are not 10,487
  independent tries. The ranges in section 3 are, if anything, too narrow.

## 8. How to reproduce

```bash
B=/path/outside/the/repo/bt-data-coins   # same layout as the 8 Dec report; 7 Dec data in $B7
C=LTCUSDT,DOTUSDT,NEARUSDT,APTUSDT,ARBUSDT,INJUSDT,BCHUSDT
# downloads, signals and simulation: exactly section 7 of new_coins_backtest_2026-12-08.md with $C
python3 -I research/backtests/solxrp_analyze.py $B $C
# per coin S (7 Dec, 8 Dec and new): extra per-trade detail, the saved replay is checked, not rewritten
python3 -I research/backtests/trade_anatomy.py collect $B $S
python3 -I research/backtests/coins_rank.py $B7:BTCUSDT,ETHUSDT,ZECUSDT,SOLUSDT,XRPUSDT \
    $B:BNBUSDT,DOGEUSDT,LINKUSDT,AVAXUSDT,ADAUSDT,SUIUSDT,$C
python3 -I research/backtests/trade_anatomy.py report $B7:BTCUSDT,ETHUSDT,ZECUSDT,SOLUSDT,XRPUSDT \
    $B:BNBUSDT,DOGEUSDT,LINKUSDT,AVAXUSDT,ADAUSDT,SUIUSDT,$C
```

History, not a promise: these are replays of past prices with a simulator that is simpler than the
live bot. They say how the rules would have behaved, not how they will behave.

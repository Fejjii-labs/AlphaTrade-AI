# Every strategy from 2020 to 12 Dec 2026, on 20 coins (13 Dec 2026)

Research only. Nothing in `backend/`, `frontend/`, settings, Render, BloFin or Telegram was touched.
Network: `git` and the public candle archive (`data.binance.vision`) only. All numbers are in R (one
R is what one trade risks), after BloFin fees (0.06% per side), 3 bps slippage per side on market
entries and stops, and estimated funding. This is history, not a promise.

## 1. Short answer

The owner asked why the earlier reports only used 2023 to 2025. This run uses everything the archive
has: **1 Jan 2020 (or the coin's first month) to 12 Dec 2026**, all of 2026 and this month
included. It covers 20 coins and every live strategy and chart, plus D-line on 30m and 15m for the
five demo coins.

1. **Over seven years, with the live rules, there is no edge. Not on any strategy, and not on BTC
   or ETH.**
   - 23,434 trades, **-2,170R** in total.
   - Even before fees and slippage the trades lose: **-283R** (-0.012R per trade).
   - Then fees take 1,306R and slippage 551R.
2. **Every year from 2020 to 2026 lost money** across the 20 coins, 2026 included (-189.5R).
   - On the five demo coins alone, 2026 is the only positive year (+33.8R). That is why the recent
     results look better than the long history.
3. **Every strategy loses over the full window:**
   - SFP 1h: -765R.
   - Nested 30m: -407R.
   - Nested 15m with the 4h trend: -321R.
   - D-line 1h: -261R.
   - Nested 1h: -254R.
   - On the five demo coins, D-line 30m (-100R) and D-line 15m (-63R) lose more per trade than
     D-line 1h (-30R). **The owner's doubt about lower-timeframe D-line is right.**
4. **BTC and ETH: -205R together** (BTC -116R on 1,015 trades, ETH -89R on 1,482).
   - 2025 is their only positive year (+12.5R).
   - Their best rows are ETH D-line 30m (+7.6R on 156 trades) and BTC D-line 1h (+1.4R on 90).
     Both are about zero.
5. **The entries do not pick the direction better than a coin flip.**
   - The check: replay every trade at the same moment in the opposite direction, with the same
     stop and target distances.
   - The real trades do no better than their mirror image: -0.011R per trade, 95% range -0.042 to
     +0.019.
   - No strategy is clearly better than its mirror. The closest hint is Nested 15m with the 4h
     trend (+0.046R, range -0.022 to +0.114).
6. **The stop is not the main problem.**
   - 46% of trades are stopped before TP1. Nested losers got a median of only 0.25R in our favour
     first, and winners dipped a median of 0.30R.
   - Before costs, every stop-distance bucket is close to zero.
   - Close stops pay the most fee per R: under 1% costs 0.14R per trade in fees alone.
7. **Luck explains the top of the ranking.**
   - 17 of the 110 coin, strategy and chart rows are positive; with no edge at all, about 55 would
     be. Only 4 earn "keep", where chance alone gives about 15.
   - The four are SOL D-line 1h (+32.6R), TAO Nested 1h, TAO D-line 1h and HYPE D-line 15m. Three
     of them come from coins with under three years of data.

In plain words, to the question "do I have an edge?": **with these entries, on this history, no.**
The detectors find setups that are right about as often as the opposite trade would be. The
stepped exits do not turn that into a profit, and fees turn break-even into a steady loss. The
2023 to 2026 screens looked better because they started in a stretch that suited Nested and
D-line, and because the best of many rows is always flattering.

## 2. What was run

- **Data.** Binance USD-M candles (15m, 30m, 1h, 2h, 4h), 1-minute candles and funding rates from
  `data.binance.vision`, 1 Jan 2020 to 12 Dec 2026. December comes from the daily archives.
  Funding ends on 30 Nov 2026, because there is no daily funding archive.
  - Each coin starts at its first month on Binance futures: BTC, ETH, XRP, LINK, ADA, LTC and BCH
    in 2020-01; ZEC and BNB in 2020-02; DOGE in 2020-07; DOT in 2020-08; SOL and AVAX in 2020-09;
    NEAR in 2020-10; INJ in 2022-08; APT in 2022-10; ARB in 2023-03; SUI in 2023-05; TAO in 2024-04;
    HYPE in 2025-05.
- **Coins and charts.**
  - Phase 1 (BTC, ETH, ZEC, TAO, HYPE): all seven strategy and chart pairs. Those are D-line 1h,
    30m and 15m; Nested 1h, 30m and 15m (with the 4h trend); and SFP 1h.
  - Phase 2 (SOL, XRP, BNB, DOGE, LINK, AVAX, ADA, SUI, LTC, DOT, NEAR, APT, ARB, INJ, BCH): the
    five live pairs. D-line 30m and 15m were left out for time: D-line 15m alone takes about 18
    minutes per coin and year.
- **Pipeline.** The 7/8 Dec coin-screen scripts, unchanged.
  - `solxrp_signals.py` runs the bot's own detectors: Nested `detect_nested` on a rolling
    256-candle window, D-line `detect_dline_live`, and SFP `detect_sfp` with a 0.3% minimum sweep.
  - `bt3y_common.simulate` does the minute-by-minute exits.
  - New, small scripts: `fw_chunks.py` (time chunks), `fw_run_signals.sh` (4 jobs at a time),
    `fw_gapfix.py` (archive holes, below), `fw_simulate.py` (slippage, funding, the mirror replay,
    excursions) and `fw_analyze.py` (tables).
- **Live rules.**
  - Market entry at the next candle's open, with the live pre-trade checks.
  - D-line: stop at least 1.5% away, the same rule on 30m and 15m. Its ladder is the detector's
    own: TP1 halfway to the structure, then the structure, then the higher-chart swing.
  - Nested: stage N2 and later, and Nested 15m only with the 4h trend. TP1 at 0.75R (15%), TP2
    50% and TP3 20% at the first levels, a 15% runner trailing 5 candles.
  - No break-even move. One position per coin per strategy and chart.
- **Chunks.** The detectors run on time chunks (Nested and SFP: one year; D-line 1h: one year,
  30m: half a year, 15m: a quarter). Each chunk has two months of warm-up and one month after. A
  signal is kept only from the chunk that owns its time.
  - Nested signals do not depend on the chunk.
  - D-line scans a whole chunk, so its signals can differ slightly from one long scan.
- **Holes in the archive.** ZEC, SOL, XRP, LTC and NEAR have no candles from 26 Feb to 1 Mar 2022
  and from 1 to 3 Apr 2022 (about five days).
  - Over a hole, the D-line and SFP scans return nothing for the whole chunk.
  - `fw_gapfix.py` reran those 13 chunks as gap-free segments.
  - The five days themselves have no trades.
- **Check against the 8 Dec report.** All ten BTC and ETH rows of the 8 Dec ranking were
  reproduced exactly on 2023-11 to 2026-11-25: same trades, net R and yearly blocks, on
  re-downloaded data with the 7/8 Dec scripts. The new `fw_simulate.py` and `fw_analyze.py`
  (`--verify`) give the same ten rows.
- **Verdict rule (the 7 Dec rule, years made calendar years).**
  - **keep:** at least +0.10R per trade, at least 40 trades, and positive in at least half of its
    calendar years with trades.
  - **weak:** below +0.02R per trade.
  - **watch:** everything else.

## 3. BTC and ETH first

### BTC and ETH (rank in the full table)

| Rank | Coin | Strategy | Trades | Win | Net R | R/trade (±1 SE) | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 | Long | Short | Gross R | Max DD | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 8 | ETH | D-line 30m | 156 | 33% | +7.6 | +0.049 (±0.13) | -7.9 | +9.6 | +4.0 | -4.3 | -5.6 | -5.0 | +16.9 | -5.2 | +12.8 | +19.5 | -16.8 | watch |
| 14 | BTC | D-line 1h | 90 | 29% | +1.4 | +0.016 (±0.18) | -2.2 | -1.7 | +3.3 | -2.6 | -3.5 | +6.1 | +2.0 | -8.4 | +9.8 | +7.4 | -13.2 | weak |
| 20 | ETH | D-line 1h | 146 | 27% | -0.5 | -0.004 (±0.14) | -2.9 | -5.7 | -12.8 | -1.7 | +14.4 | -3.0 | +11.1 | +7.7 | -8.3 | +9.4 | -27.0 | weak |
| 24 | BTC | Nested 1h | 104 | 40% | -1.9 | -0.018 (±0.12) | +0.1 | -1.6 | -4.7 | +3.7 | +3.5 | -2.6 | -0.2 | +0.8 | -2.7 | +8.2 | -10.2 | weak |
| 34 | ETH | Nested 30m | 200 | 38% | -8.2 | -0.041 (±0.09) | -4.2 | -1.4 | -6.9 | +1.5 | +6.2 | +1.6 | -5.0 | -11.3 | +3.1 | +12.2 | -15.8 | weak |
| 35 | ETH | D-line 15m | 166 | 29% | -8.3 | -0.050 (±0.12) | -1.3 | +3.7 | +1.3 | -3.3 | -2.4 | -3.5 | -2.8 | +12.5 | -20.8 | +5.4 | -20.3 | weak |
| 40 | BTC | D-line 30m | 94 | 26% | -10.6 | -0.113 (±0.16) | -2.5 | -6.3 | +6.8 | +3.4 | -5.1 | -1.8 | -5.1 | -3.6 | -7.0 | -3.2 | -15.3 | weak |
| 52 | ETH | Nested 1h | 129 | 36% | -14.8 | -0.115 (±0.11) | +5.5 | -5.6 | -11.9 | -3.2 | +0.3 | -1.0 | +1.1 | -10.7 | -4.1 | -3.8 | -31.2 | weak |
| 66 | BTC | SFP 1h | 337 | 37% | -22.1 | -0.066 (±0.07) | -12.1 | -17.0 | -7.0 | +4.9 | -12.0 | +14.9 | +6.2 | -14.2 | -7.9 | +10.2 | -44.9 | weak |
| 70 | BTC | Nested 30m | 162 | 36% | -23.9 | -0.148 (±0.10) | -8.3 | -15.1 | +2.6 | -4.5 | -4.5 | +6.5 | -0.5 | -13.9 | -10.0 | -3.4 | -30.6 | weak |
| 71 | ETH | Nested 15m (4h trend) | 246 | 37% | -24.6 | -0.100 (±0.08) | +6.0 | -8.6 | +0.1 | -9.0 | -4.9 | -1.8 | -6.4 | -3.6 | -21.0 | +5.9 | -35.7 | weak |
| 72 | BTC | Nested 15m (4h trend) | 150 | 35% | -25.0 | -0.167 (±0.11) | -0.7 | -18.1 | -10.1 | +2.2 | -0.6 | +6.8 | -4.5 | -15.6 | -9.4 | -4.5 | -33.5 | weak |
| 87 | BTC | D-line 15m | 78 | 18% | -33.9 | -0.435 (±0.15) | -8.8 | -13.9 | -1.0 | +1.1 | -8.4 | -0.7 | -2.2 | +0.6 | -34.5 | -26.9 | -33.9 | weak |
| 95 | ETH | SFP 1h | 439 | 36% | -40.6 | -0.093 (±0.06) | -10.2 | +5.2 | +1.5 | -16.7 | -5.1 | -4.0 | -11.4 | -9.6 | -31.0 | -4.2 | -49.2 | weak |


### BTC and ETH per year

| Group | Trades | Win | Net R | R/trade | Gross R | Fees R | Long R | Short R |
|---|---|---|---|---|---|---|---|---|
| ('BTC', '2020') | 160 | 31% | -34.6 | -0.216 | -17.4 | 11.1 | -12.4 | -22.2 |
| ('BTC', '2021') | 256 | 27% | -73.7 | -0.288 | -52.0 | 14.9 | -38.5 | -35.3 |
| ('BTC', '2022') | 176 | 34% | -10.0 | -0.057 | +7.2 | 12.3 | -0.1 | -9.9 |
| ('BTC', '2023') | 87 | 41% | +8.1 | +0.093 | +17.8 | 6.7 | +16.5 | -8.4 |
| ('BTC', '2024') | 149 | 32% | -30.6 | -0.205 | -13.8 | 12.0 | -7.4 | -23.2 |
| ('BTC', '2025') | 97 | 47% | +29.2 | +0.302 | +40.3 | 8.1 | +4.0 | +25.2 |
| ('BTC', '2026') | 90 | 38% | -4.5 | -0.049 | +5.7 | 7.0 | -16.4 | +12.0 |
| ('ETH', '2020') | 251 | 35% | -14.9 | -0.059 | +5.4 | 14.7 | +15.4 | -30.3 |
| ('ETH', '2021') | 346 | 35% | -2.8 | -0.008 | +24.1 | 18.5 | -3.2 | +0.4 |
| ('ETH', '2022') | 263 | 35% | -24.6 | -0.094 | -2.5 | 15.7 | -13.1 | -11.5 |
| ('ETH', '2023') | 107 | 26% | -36.7 | -0.343 | -23.5 | 8.6 | -16.9 | -19.8 |
| ('ETH', '2024') | 182 | 38% | +2.8 | +0.016 | +22.3 | 13.2 | +4.9 | -2.1 |
| ('ETH', '2025') | 190 | 33% | -16.7 | -0.088 | +0.9 | 12.3 | -7.6 | -9.1 |
| ('ETH', '2026') | 143 | 35% | +3.5 | +0.024 | +17.7 | 9.7 | +0.3 | +3.2 |

**BTC and ETH together** (net R per calendar year; 2026 = 1 Jan to 12 Dec)

| Strategy | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 | Total |
|---|---|---|---|---|---|---|---|---|
| D-line 1h | -5.1 | -7.4 | -9.5 | -4.3 | +10.9 | +3.1 | +13.1 | +0.9 |
| D-line 30m | -10.4 | +3.3 | +10.9 | -1.0 | -10.8 | -6.8 | +11.7 | -3.0 |
| D-line 15m | -10.1 | -10.2 | +0.3 | -2.2 | -10.8 | -4.2 | -5.0 | -42.2 |
| Nested 1h | +5.6 | -7.2 | -16.6 | +0.5 | +3.8 | -3.6 | +0.9 | -16.7 |
| Nested 30m | -12.5 | -16.5 | -4.3 | -3.0 | +1.7 | +8.0 | -5.5 | -32.1 |
| Nested 15m (4h trend) | +5.3 | -26.7 | -10.0 | -6.8 | -5.5 | +5.1 | -10.9 | -49.6 |
| SFP 1h | -22.3 | -11.8 | -5.4 | -11.9 | -17.1 | +10.9 | -5.2 | -62.8 |
| All | -49.5 | -76.5 | -34.6 | -28.6 | -27.8 | +12.5 | -0.9 | -205.4 |

- **BTC lost in five of seven years.** The good years were 2023 (+8.1R) and 2025 (+29.2R).
- **ETH lost in five of seven years.** It was slightly positive in 2024 and 2026.
- **ETH D-line 1h looked like the best row of 2023 to 2026, but over seven years it is about zero.**
  2020 to 2023 lost 23.1R, and 2024 (+14.4R) and 2026 (+11.1R) won it back.
- **D-line 15m is the worst D-line chart on BTC and ETH** (-42.2R together). BTC D-line 15m alone
  lost 33.9R on 78 trades, with 18% winners.

## 4. Strategy by year


**All 20 coins (D-line 30m and 15m: the five phase 1 coins only)** (net R per calendar year; 2026 = 1 Jan to 12 Dec)

| Strategy | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 | Total |
|---|---|---|---|---|---|---|---|---|
| D-line 1h | -51.4 | -55.4 | -1.6 | -45.2 | -86.8 | +46.4 | -66.5 | -260.5 |
| D-line 30m | -26.4 | -5.1 | -2.2 | -4.8 | -26.4 | -46.0 | +10.8 | -100.1 |
| D-line 15m | -14.1 | -12.1 | +8.3 | -4.9 | -1.7 | -41.1 | +2.9 | -62.6 |
| Nested 1h | -13.8 | -62.4 | -71.6 | -56.3 | -29.3 | -22.0 | +1.2 | -254.2 |
| Nested 30m | -81.1 | -70.5 | -120.0 | -50.2 | -40.9 | -21.3 | -23.0 | -407.0 |
| Nested 15m (4h trend) | -61.9 | -39.3 | -40.3 | -75.6 | -106.8 | +11.6 | -8.7 | -320.9 |
| SFP 1h | -137.8 | -18.9 | -54.7 | -127.5 | -112.0 | -207.6 | -106.3 | -764.8 |
| All | -386.5 | -263.7 | -282.2 | -364.4 | -403.9 | -280.0 | -189.5 | -2170.1 |

**The five demo coins (BTC, ETH, ZEC, TAO, HYPE)** (net R per calendar year; 2026 = 1 Jan to 12 Dec)

| Strategy | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 | Total |
|---|---|---|---|---|---|---|---|---|
| D-line 1h | -19.7 | -14.0 | -8.9 | -18.7 | +24.1 | +11.7 | -4.2 | -29.6 |
| D-line 30m | -26.4 | -5.1 | -2.2 | -4.8 | -26.4 | -46.0 | +10.8 | -100.1 |
| D-line 15m | -14.1 | -12.1 | +8.3 | -4.9 | -1.7 | -41.1 | +2.9 | -62.6 |
| Nested 1h | +13.1 | -10.9 | -29.1 | -6.7 | +17.8 | -0.1 | +27.4 | +11.7 |
| Nested 30m | -19.3 | -10.5 | +1.1 | -7.4 | -5.0 | -11.7 | +12.0 | -40.9 |
| Nested 15m (4h trend) | -3.1 | -28.2 | -8.0 | -15.2 | -9.7 | +9.4 | -5.8 | -60.6 |
| SFP 1h | -40.9 | -21.7 | -17.9 | -27.2 | -41.9 | -45.2 | -9.3 | -204.1 |
| All | -110.3 | -102.4 | -56.8 | -84.7 | -42.8 | -123.0 | +33.8 | -486.2 |


## 5. Full ranking, best to worst (110 rows)

Columns:
- Long and Short are net R per direction.
- Gross R is before fees, slippage and funding.
- Max DD is the largest fall from a peak, with trades in exit order.
- A dash means no trades that year: the coin was not listed yet.

### Full ranking, best to worst

| Rank | Coin | Strategy | Trades | Win | Net R | R/trade (±1 SE) | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 | Long | Short | Gross R | Max DD | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | SOL | D-line 1h | 208 | 34% | +32.6 | +0.157 (±0.12) | +5.5 | +19.7 | +7.9 | +2.9 | -11.6 | +4.6 | +3.6 | +18.7 | +13.9 | +47.6 | -20.9 | keep |
| 2 | AVAX | Nested 15m (4h trend) | 273 | 44% | +24.6 | +0.090 (±0.08) | -5.1 | +4.5 | +0.5 | +6.5 | +6.6 | +4.5 | +7.0 | +16.3 | +8.2 | +52.5 | -13.2 | watch |
| 3 | TAO | Nested 1h | 74 | 53% | +22.5 | +0.303 (±0.15) | - | - | - | - | +10.9 | +5.8 | +5.7 | +10.4 | +12.1 | +26.2 | -3.9 | keep |
| 4 | TAO | D-line 1h | 94 | 33% | +14.9 | +0.159 (±0.19) | - | - | - | - | +9.4 | +10.1 | -4.5 | -5.4 | +20.3 | +21.4 | -10.7 | keep |
| 5 | HYPE | D-line 15m | 57 | 35% | +9.9 | +0.174 (±0.22) | - | - | - | - | - | +4.2 | +5.7 | +4.9 | +5.0 | +15.0 | -7.7 | keep |
| 6 | LINK | D-line 1h | 208 | 29% | +7.8 | +0.037 (±0.12) | -12.5 | +17.1 | -9.7 | +1.2 | -0.8 | +5.2 | +7.3 | +2.2 | +5.5 | +22.7 | -25.2 | watch |
| 7 | ADA | SFP 1h | 485 | 38% | +7.6 | +0.016 (±0.06) | +2.2 | +9.8 | +22.0 | +12.2 | +0.9 | -31.2 | -8.2 | -30.0 | +37.6 | +40.2 | -46.9 | weak |
| 8 | ETH | D-line 30m | 156 | 33% | +7.6 | +0.049 (±0.13) | -7.9 | +9.6 | +4.0 | -4.3 | -5.6 | -5.0 | +16.9 | -5.2 | +12.8 | +19.5 | -16.8 | watch |
| 9 | HYPE | Nested 1h | 38 | 53% | +7.2 | +0.189 (±0.20) | - | - | - | - | - | +2.6 | +4.6 | +8.3 | -1.1 | +9.8 | -5.5 | watch |
| 10 | NEAR | SFP 1h | 513 | 39% | +6.4 | +0.013 (±0.06) | -0.2 | +2.4 | -2.9 | +2.5 | +1.2 | +16.7 | -13.2 | +22.8 | -16.3 | +33.8 | -21.1 | weak |
| 11 | TAO | Nested 30m | 139 | 42% | +2.5 | +0.018 (±0.11) | - | - | - | - | -3.1 | -1.5 | +7.1 | -4.3 | +6.9 | +12.4 | -15.7 | weak |
| 12 | TAO | Nested 15m (4h trend) | 142 | 40% | +2.4 | +0.017 (±0.11) | - | - | - | - | -10.8 | +10.9 | +2.3 | -5.0 | +7.4 | +15.5 | -17.7 | weak |
| 13 | ZEC | Nested 15m (4h trend) | 248 | 40% | +1.8 | +0.007 (±0.08) | -8.4 | -1.5 | +2.0 | -8.4 | +6.6 | +4.0 | +7.5 | -3.4 | +5.2 | +27.7 | -18.6 | weak |
| 14 | BTC | D-line 1h | 90 | 29% | +1.4 | +0.016 (±0.18) | -2.2 | -1.7 | +3.3 | -2.6 | -3.5 | +6.1 | +2.0 | -8.4 | +9.8 | +7.4 | -13.2 | weak |
| 15 | ZEC | Nested 30m | 258 | 40% | +0.7 | +0.003 (±0.08) | -6.8 | +6.1 | +5.4 | -4.4 | -3.6 | -5.5 | +9.7 | -19.2 | +20.0 | +20.4 | -19.6 | weak |
| 16 | SUI | SFP 1h | 222 | 38% | +0.5 | +0.002 (±0.10) | - | - | - | -0.7 | -0.7 | +4.9 | -2.9 | -2.3 | +2.8 | +12.7 | -18.6 | weak |
| 17 | XRP | Nested 15m (4h trend) | 212 | 41% | +0.4 | +0.002 (±0.09) | -15.1 | +10.5 | -3.0 | +4.2 | -3.7 | +5.7 | +1.8 | +4.2 | -3.8 | +23.3 | -18.7 | weak |
| 18 | APT | Nested 30m | 146 | 40% | -0.1 | -0.001 (±0.11) | - | - | -1.4 | +2.3 | +6.4 | -6.0 | -1.4 | -8.6 | +8.5 | +12.6 | -19.1 | weak |
| 19 | SUI | D-line 1h | 126 | 29% | -0.5 | -0.004 (±0.15) | - | - | - | +7.1 | -3.6 | -4.3 | +0.3 | -5.4 | +5.0 | +8.4 | -17.8 | weak |
| 20 | ETH | D-line 1h | 146 | 27% | -0.5 | -0.004 (±0.14) | -2.9 | -5.7 | -12.8 | -1.7 | +14.4 | -3.0 | +11.1 | +7.7 | -8.3 | +9.4 | -27.0 | weak |
| 21 | INJ | SFP 1h | 352 | 39% | -1.1 | -0.003 (±0.07) | - | - | +14.7 | -6.2 | +1.8 | -10.0 | -1.4 | +0.7 | -1.9 | +19.3 | -35.7 | weak |
| 22 | ZEC | Nested 1h | 149 | 40% | -1.3 | -0.009 (±0.10) | +7.6 | -3.7 | -12.5 | -7.1 | +3.1 | -5.0 | +16.2 | -9.6 | +8.3 | +6.7 | -32.0 | weak |
| 23 | BCH | Nested 30m | 237 | 41% | -1.6 | -0.007 (±0.09) | -1.8 | -8.8 | +1.2 | +2.8 | +5.0 | +1.5 | -1.5 | -1.4 | -0.2 | +23.0 | -15.2 | weak |
| 24 | BTC | Nested 1h | 104 | 40% | -1.9 | -0.018 (±0.12) | +0.1 | -1.6 | -4.7 | +3.7 | +3.5 | -2.6 | -0.2 | +0.8 | -2.7 | +8.2 | -10.2 | weak |
| 25 | APT | Nested 15m (4h trend) | 180 | 41% | -2.4 | -0.013 (±0.10) | - | - | -7.0 | +0.5 | +2.5 | +5.9 | -4.3 | -31.4 | +29.0 | +17.5 | -15.4 | weak |
| 26 | NEAR | Nested 1h | 139 | 42% | -2.6 | -0.019 (±0.10) | +1.2 | -3.9 | -0.5 | +6.9 | -7.4 | +6.1 | -5.0 | +7.8 | -10.4 | +4.9 | -12.0 | weak |
| 27 | LINK | Nested 15m (4h trend) | 306 | 40% | -3.1 | -0.010 (±0.08) | +0.4 | +6.6 | +4.4 | -2.4 | -2.3 | -7.1 | -2.8 | -0.7 | -2.5 | +29.5 | -21.2 | weak |
| 28 | APT | D-line 1h | 132 | 25% | -3.5 | -0.026 (±0.15) | - | - | +1.2 | +8.8 | +2.5 | -9.1 | -6.8 | -0.3 | -3.2 | +6.4 | -22.2 | weak |
| 29 | DOT | Nested 30m | 217 | 41% | -4.2 | -0.019 (±0.09) | -1.9 | -12.7 | -11.2 | +1.9 | +0.8 | +12.3 | +6.6 | -7.2 | +3.0 | +15.0 | -30.2 | weak |
| 30 | ARB | Nested 30m | 119 | 39% | -4.3 | -0.036 (±0.12) | - | - | - | -9.6 | +3.3 | -3.8 | +5.8 | -8.4 | +4.2 | +6.0 | -17.3 | weak |
| 31 | DOGE | Nested 30m | 204 | 41% | -4.4 | -0.022 (±0.09) | +0.9 | -1.9 | -7.5 | -13.8 | +1.4 | +18.9 | -2.4 | -0.1 | -4.3 | +13.5 | -30.4 | weak |
| 32 | BCH | D-line 1h | 182 | 26% | -6.4 | -0.035 (±0.13) | +4.9 | -13.3 | -11.7 | +5.0 | -4.4 | +14.6 | -1.4 | +17.7 | -24.1 | +7.6 | -36.9 | weak |
| 33 | DOT | Nested 1h | 134 | 40% | -7.4 | -0.055 (±0.11) | +3.0 | -0.1 | -3.2 | -5.3 | -5.8 | +6.4 | -2.4 | -11.2 | +3.8 | +2.1 | -24.9 | weak |
| 34 | ETH | Nested 30m | 200 | 38% | -8.2 | -0.041 (±0.09) | -4.2 | -1.4 | -6.9 | +1.5 | +6.2 | +1.6 | -5.0 | -11.3 | +3.1 | +12.2 | -15.8 | weak |
| 35 | ETH | D-line 15m | 166 | 29% | -8.3 | -0.050 (±0.12) | -1.3 | +3.7 | +1.3 | -3.3 | -2.4 | -3.5 | -2.8 | +12.5 | -20.8 | +5.4 | -20.3 | weak |
| 36 | XRP | D-line 1h | 179 | 25% | -8.8 | -0.049 (±0.13) | -3.5 | +1.0 | -2.4 | -3.4 | -1.7 | +10.5 | -9.3 | +8.9 | -17.7 | +5.4 | -23.2 | weak |
| 37 | ARB | Nested 1h | 97 | 36% | -9.3 | -0.096 (±0.13) | - | - | - | -1.8 | -6.0 | +0.7 | -2.3 | -11.3 | +1.9 | -3.6 | -11.7 | weak |
| 38 | SUI | Nested 1h | 71 | 38% | -9.6 | -0.135 (±0.14) | - | - | - | -10.6 | +3.0 | -2.3 | +0.3 | -9.0 | -0.6 | -5.4 | -13.9 | weak |
| 39 | ADA | Nested 15m (4h trend) | 255 | 40% | -10.0 | -0.039 (±0.08) | +4.1 | -3.9 | -6.7 | +2.4 | +0.6 | -11.9 | +5.4 | -0.8 | -9.2 | +16.7 | -23.7 | weak |
| 40 | BTC | D-line 30m | 94 | 26% | -10.6 | -0.113 (±0.16) | -2.5 | -6.3 | +6.8 | +3.4 | -5.1 | -1.8 | -5.1 | -3.6 | -7.0 | -3.2 | -15.3 | weak |
| 41 | BNB | Nested 1h | 140 | 40% | -10.7 | -0.077 (±0.10) | +2.7 | -3.8 | -5.6 | -8.8 | +2.5 | +0.1 | +2.3 | +1.9 | -12.7 | +1.2 | -24.3 | weak |
| 42 | INJ | Nested 30m | 188 | 40% | -10.9 | -0.058 (±0.09) | - | - | -1.4 | +3.2 | -9.1 | -0.1 | -3.4 | -10.6 | -0.3 | +3.3 | -18.3 | weak |
| 43 | ZEC | D-line 15m | 306 | 28% | -11.0 | -0.036 (±0.09) | -4.0 | -1.8 | +8.0 | -2.7 | +2.3 | -11.7 | -1.1 | +11.5 | -22.5 | +12.8 | -31.6 | weak |
| 44 | SOL | Nested 1h | 150 | 37% | -11.1 | -0.074 (±0.10) | +1.2 | -5.8 | -5.9 | -2.0 | -6.3 | +7.0 | +0.8 | +6.6 | -17.7 | -2.3 | -27.8 | weak |
| 45 | HYPE | Nested 30m | 82 | 37% | -12.1 | -0.147 (±0.13) | - | - | - | - | - | -12.8 | +0.7 | -6.4 | -5.6 | -4.4 | -13.8 | weak |
| 46 | APT | Nested 1h | 77 | 32% | -12.6 | -0.163 (±0.14) | - | - | +2.2 | -2.9 | +2.8 | -15.8 | +1.1 | -14.4 | +1.8 | -7.7 | -19.8 | weak |
| 47 | INJ | Nested 15m (4h trend) | 202 | 39% | -13.2 | -0.065 (±0.09) | - | - | +2.8 | +4.2 | -23.9 | -3.9 | +7.7 | -4.0 | -9.2 | +6.2 | -31.6 | weak |
| 48 | HYPE | SFP 1h | 137 | 36% | -13.5 | -0.099 (±0.11) | - | - | - | - | - | -11.3 | -2.3 | -6.3 | -7.2 | -5.2 | -22.3 | weak |
| 49 | ARB | Nested 15m (4h trend) | 152 | 38% | -13.6 | -0.089 (±0.10) | - | - | - | -3.1 | -11.1 | +11.3 | -10.7 | +1.6 | -15.2 | +2.5 | -15.7 | weak |
| 50 | DOT | D-line 1h | 175 | 28% | -14.1 | -0.080 (±0.12) | +0.0 | -5.1 | +11.3 | -5.3 | -17.5 | +11.0 | -8.5 | -11.3 | -2.7 | -1.9 | -27.8 | weak |
| 51 | ADA | Nested 1h | 158 | 38% | -14.8 | -0.094 (±0.10) | -6.6 | +1.8 | -5.4 | -3.6 | -0.6 | +1.6 | -2.0 | -1.8 | -13.0 | -4.3 | -20.6 | weak |
| 52 | ETH | Nested 1h | 129 | 36% | -14.8 | -0.115 (±0.11) | +5.5 | -5.6 | -11.9 | -3.2 | +0.3 | -1.0 | +1.1 | -10.7 | -4.1 | -3.8 | -31.2 | weak |
| 53 | HYPE | Nested 15m (4h trend) | 77 | 31% | -15.2 | -0.198 (±0.15) | - | - | - | - | - | -10.6 | -4.6 | -2.3 | -12.9 | -7.4 | -19.8 | weak |
| 54 | INJ | Nested 1h | 112 | 38% | -15.9 | -0.142 (±0.11) | - | - | -0.4 | +4.3 | -5.7 | -5.3 | -8.8 | +3.0 | -18.9 | -9.3 | -22.8 | weak |
| 55 | BCH | Nested 15m (4h trend) | 222 | 37% | -16.6 | -0.075 (±0.09) | +1.9 | -0.8 | -0.9 | -5.4 | +4.7 | -4.1 | -12.0 | -15.1 | -1.5 | +10.4 | -31.4 | weak |
| 56 | SUI | Nested 30m | 151 | 38% | -16.7 | -0.110 (±0.10) | - | - | - | -10.0 | +2.4 | -6.2 | -2.9 | -25.1 | +8.4 | -3.5 | -24.4 | weak |
| 57 | DOGE | Nested 1h | 118 | 36% | -17.7 | -0.150 (±0.11) | -4.0 | +1.5 | -2.9 | -2.7 | +1.5 | -9.2 | -1.9 | -9.8 | -8.0 | -9.7 | -17.7 | weak |
| 58 | TAO | D-line 30m | 120 | 24% | -17.9 | -0.149 (±0.15) | - | - | - | - | -13.1 | -8.2 | +3.5 | -20.8 | +2.9 | -9.0 | -30.2 | weak |
| 59 | LTC | D-line 1h | 177 | 27% | -18.5 | -0.104 (±0.12) | -2.0 | -2.6 | -0.1 | -9.3 | +0.2 | -1.0 | -3.7 | +2.1 | -20.6 | -4.9 | -24.7 | weak |
| 60 | HYPE | D-line 30m | 55 | 18% | -18.6 | -0.338 (±0.19) | - | - | - | - | - | -19.0 | +0.4 | -4.2 | -14.4 | -13.8 | -22.8 | weak |
| 61 | ADA | D-line 1h | 196 | 25% | -18.6 | -0.095 (±0.12) | -3.2 | -17.5 | -0.1 | -5.1 | +11.9 | -0.0 | -4.7 | -6.3 | -12.3 | -4.8 | -36.7 | weak |
| 62 | SUI | Nested 15m (4h trend) | 156 | 36% | -19.2 | -0.123 (±0.10) | - | - | - | -7.9 | -4.4 | -0.5 | -6.4 | -8.7 | -10.5 | -3.7 | -20.2 | weak |
| 63 | TAO | D-line 15m | 138 | 25% | -19.3 | -0.140 (±0.14) | - | - | - | - | +6.8 | -29.4 | +3.3 | -17.1 | -2.2 | -7.8 | -35.9 | weak |
| 64 | HYPE | D-line 1h | 54 | 17% | -21.8 | -0.403 (±0.19) | - | - | - | - | - | -13.2 | -8.5 | -4.2 | -17.6 | -17.5 | -22.6 | weak |
| 65 | APT | SFP 1h | 305 | 35% | -22.1 | -0.072 (±0.08) | - | - | +1.1 | -17.9 | -1.7 | -6.2 | +2.5 | -16.2 | -5.9 | -2.0 | -36.0 | weak |
| 66 | BTC | SFP 1h | 337 | 37% | -22.1 | -0.066 (±0.07) | -12.1 | -17.0 | -7.0 | +4.9 | -12.0 | +14.9 | +6.2 | -14.2 | -7.9 | +10.2 | -44.9 | weak |
| 67 | XRP | Nested 1h | 101 | 34% | -22.2 | -0.220 (±0.12) | -6.4 | -0.4 | -10.2 | -7.0 | -4.3 | +4.5 | +1.7 | -9.0 | -13.2 | -15.2 | -28.5 | weak |
| 68 | ZEC | D-line 1h | 244 | 24% | -23.6 | -0.097 (±0.11) | -14.6 | -6.5 | +0.6 | -14.4 | +3.7 | +11.8 | -4.2 | +22.9 | -46.6 | -6.8 | -39.2 | weak |
| 69 | ADA | Nested 30m | 245 | 37% | -23.7 | -0.097 (±0.08) | -4.0 | +1.6 | -8.4 | +1.2 | -1.0 | -12.1 | -1.0 | -9.3 | -14.5 | -2.3 | -28.1 | weak |
| 70 | BTC | Nested 30m | 162 | 36% | -23.9 | -0.148 (±0.10) | -8.3 | -15.1 | +2.6 | -4.5 | -4.5 | +6.5 | -0.5 | -13.9 | -10.0 | -3.4 | -30.6 | weak |
| 71 | ETH | Nested 15m (4h trend) | 246 | 37% | -24.6 | -0.100 (±0.08) | +6.0 | -8.6 | +0.1 | -9.0 | -4.9 | -1.8 | -6.4 | -3.6 | -21.0 | +5.9 | -35.7 | weak |
| 72 | BTC | Nested 15m (4h trend) | 150 | 35% | -25.0 | -0.167 (±0.11) | -0.7 | -18.1 | -10.1 | +2.2 | -0.6 | +6.8 | -4.5 | -15.6 | -9.4 | -4.5 | -33.5 | weak |
| 73 | DOGE | D-line 1h | 191 | 24% | -25.0 | -0.131 (±0.12) | -6.5 | +8.7 | -11.5 | -10.5 | -0.2 | +6.7 | -11.7 | -17.7 | -7.4 | -10.7 | -30.9 | weak |
| 74 | LTC | Nested 1h | 150 | 37% | -25.5 | -0.170 (±0.10) | -6.8 | -9.2 | +9.4 | -3.3 | -5.4 | -1.0 | -9.2 | -29.7 | +4.2 | -13.2 | -28.5 | weak |
| 75 | SOL | Nested 15m (4h trend) | 284 | 38% | -25.6 | -0.090 (±0.07) | -3.6 | +3.6 | -0.0 | -11.6 | -6.9 | -4.6 | -2.4 | -12.1 | -13.4 | +4.3 | -31.3 | weak |
| 76 | BCH | SFP 1h | 466 | 35% | -25.8 | -0.055 (±0.06) | -17.7 | +12.1 | -24.7 | +0.4 | -7.0 | +5.3 | +5.7 | -40.3 | +14.5 | +7.3 | -45.7 | weak |
| 77 | NEAR | D-line 1h | 234 | 24% | -25.9 | -0.111 (±0.11) | -1.8 | -34.3 | +21.3 | +6.9 | -16.9 | -3.4 | +2.4 | -18.6 | -7.3 | -9.3 | -40.8 | weak |
| 78 | AVAX | D-line 1h | 189 | 24% | -26.0 | -0.137 (±0.12) | -6.7 | -0.7 | +5.7 | +7.3 | -27.2 | +4.1 | -8.5 | +6.8 | -32.8 | -11.6 | -33.7 | weak |
| 79 | DOGE | SFP 1h | 408 | 35% | -26.4 | -0.065 (±0.07) | -16.7 | +33.1 | +5.4 | +5.7 | -6.8 | -35.8 | -11.4 | -18.0 | -8.5 | +1.8 | -60.7 | weak |
| 80 | DOT | Nested 15m (4h trend) | 227 | 36% | -26.5 | -0.117 (±0.08) | -2.2 | -1.8 | -7.6 | -6.1 | -18.1 | +10.3 | -0.9 | -17.4 | -9.1 | -2.2 | -39.1 | weak |
| 81 | SOL | SFP 1h | 504 | 37% | -28.0 | -0.056 (±0.06) | +1.8 | -4.6 | -6.7 | -4.5 | -5.1 | +7.0 | -15.8 | -17.2 | -10.8 | +3.7 | -37.1 | weak |
| 82 | LTC | SFP 1h | 448 | 36% | -30.1 | -0.067 (±0.06) | -22.7 | +0.3 | +23.4 | +5.7 | -10.7 | -1.8 | -24.3 | -35.4 | +5.3 | +2.7 | -38.9 | weak |
| 83 | BCH | Nested 1h | 137 | 33% | -31.4 | -0.229 (±0.10) | -7.0 | -6.5 | -4.1 | +1.7 | -8.1 | -10.1 | +2.8 | -16.0 | -15.4 | -19.8 | -35.2 | weak |
| 84 | AVAX | Nested 1h | 149 | 32% | -31.5 | -0.212 (±0.10) | -0.2 | -11.2 | -2.6 | -7.3 | -1.5 | -5.8 | -3.0 | -16.0 | -15.6 | -22.4 | -33.1 | weak |
| 85 | DOGE | Nested 15m (4h trend) | 235 | 37% | -32.2 | -0.137 (±0.08) | -7.5 | +7.5 | -5.3 | -15.4 | -5.4 | -10.0 | +3.9 | -16.8 | -15.4 | -6.9 | -41.6 | weak |
| 86 | NEAR | Nested 30m | 242 | 36% | -33.6 | -0.139 (±0.08) | -4.0 | +4.6 | -23.5 | +4.4 | -8.2 | -0.1 | -6.7 | -1.6 | -32.0 | -16.6 | -39.2 | weak |
| 87 | BTC | D-line 15m | 78 | 18% | -33.9 | -0.435 (±0.15) | -8.8 | -13.9 | -1.0 | +1.1 | -8.4 | -0.7 | -2.2 | +0.6 | -34.5 | -26.9 | -33.9 | weak |
| 88 | AVAX | Nested 30m | 207 | 35% | -35.5 | -0.171 (±0.08) | +4.0 | -15.0 | -4.7 | -1.1 | -14.1 | +1.7 | -6.2 | -37.1 | +1.7 | -17.9 | -45.8 | weak |
| 89 | ARB | SFP 1h | 299 | 35% | -36.1 | -0.121 (±0.08) | - | - | - | -4.0 | +1.5 | -20.3 | -13.4 | -28.4 | -7.7 | -16.2 | -42.3 | weak |
| 90 | XRP | Nested 30m | 197 | 35% | -36.2 | -0.184 (±0.09) | -15.7 | -5.1 | -7.7 | +2.3 | -6.6 | -3.5 | +0.1 | -22.8 | -13.3 | -17.6 | -37.4 | weak |
| 91 | INJ | D-line 1h | 163 | 20% | -37.8 | -0.232 (±0.13) | - | - | -0.3 | -20.4 | -22.8 | +13.3 | -7.6 | -23.3 | -14.5 | -25.8 | -48.3 | weak |
| 92 | NEAR | Nested 15m (4h trend) | 243 | 32% | -38.8 | -0.160 (±0.08) | -10.3 | -12.3 | -0.6 | -12.6 | -13.0 | +7.1 | +3.0 | -37.0 | -1.7 | -17.7 | -50.5 | weak |
| 93 | LTC | Nested 15m (4h trend) | 211 | 34% | -39.0 | -0.185 (±0.08) | -7.5 | -11.6 | -10.0 | -4.8 | -13.3 | +7.0 | +1.2 | -34.3 | -4.6 | -13.4 | -50.7 | weak |
| 94 | TAO | SFP 1h | 230 | 32% | -39.7 | -0.173 (±0.08) | - | - | - | - | -13.7 | -24.9 | -1.0 | -24.8 | -14.9 | -26.8 | -62.2 | weak |
| 95 | ETH | SFP 1h | 439 | 36% | -40.6 | -0.093 (±0.06) | -10.2 | +5.2 | +1.5 | -16.7 | -5.1 | -4.0 | -11.4 | -9.6 | -31.0 | -4.2 | -49.2 | weak |
| 96 | ARB | D-line 1h | 111 | 20% | -41.2 | -0.371 (±0.13) | - | - | - | -1.4 | -15.5 | -15.1 | -9.2 | -33.0 | -8.2 | -32.6 | -49.5 | weak |
| 97 | SOL | Nested 30m | 274 | 36% | -43.1 | -0.157 (±0.07) | -2.4 | +0.5 | -13.4 | -11.6 | -1.7 | -6.4 | -8.1 | -21.6 | -21.5 | -19.3 | -47.2 | weak |
| 98 | LINK | Nested 1h | 155 | 30% | -43.5 | -0.281 (±0.09) | -4.0 | -14.0 | -13.3 | -7.1 | -5.7 | +1.1 | -0.5 | -33.7 | -9.9 | -33.8 | -47.4 | weak |
| 99 | LINK | Nested 30m | 283 | 35% | -44.1 | -0.156 (±0.07) | -14.9 | -8.2 | -19.1 | +1.9 | -2.8 | -0.8 | -0.1 | -32.0 | -12.0 | -19.2 | -55.0 | weak |
| 100 | BNB | Nested 30m | 228 | 34% | -45.0 | -0.197 (±0.08) | -13.0 | +7.9 | -18.9 | -11.4 | -6.5 | +4.8 | -7.9 | -18.3 | -26.7 | -18.2 | -47.4 | weak |
| 101 | BNB | D-line 1h | 99 | 17% | -45.1 | -0.456 (±0.13) | -6.0 | -14.5 | -4.3 | -10.3 | -3.4 | -2.2 | -4.5 | -15.2 | -30.0 | -37.0 | -45.4 | weak |
| 102 | BNB | Nested 15m (4h trend) | 225 | 35% | -45.3 | -0.201 (±0.08) | -13.8 | -13.3 | +1.1 | -9.1 | -9.4 | -7.4 | +6.6 | -28.5 | -16.8 | -16.7 | -55.0 | weak |
| 103 | BNB | SFP 1h | 373 | 34% | -56.1 | -0.151 (±0.07) | -2.3 | -8.0 | -10.6 | -10.1 | +1.4 | -20.7 | -5.8 | -16.2 | -40.0 | -23.6 | -66.6 | weak |
| 104 | XRP | SFP 1h | 431 | 34% | -57.2 | -0.133 (±0.06) | -14.8 | -2.9 | -3.3 | -13.1 | -10.0 | -11.8 | -1.4 | -40.5 | -16.7 | -23.8 | -63.2 | weak |
| 105 | ZEC | D-line 30m | 268 | 21% | -60.6 | -0.226 (±0.09) | -16.0 | -8.5 | -13.1 | -3.8 | -2.5 | -11.9 | -4.8 | -32.6 | -28.0 | -39.8 | -69.5 | weak |
| 106 | LTC | Nested 30m | 239 | 30% | -62.9 | -0.263 (±0.08) | -9.0 | -22.8 | -5.0 | -5.3 | -5.2 | -9.9 | -5.8 | -39.4 | -23.5 | -39.8 | -66.9 | weak |
| 107 | DOT | SFP 1h | 515 | 37% | -69.5 | -0.135 (±0.05) | -3.4 | -13.2 | -4.3 | -17.3 | +5.6 | -30.3 | -6.5 | -31.9 | -37.6 | -37.3 | -76.8 | weak |
| 108 | AVAX | SFP 1h | 534 | 34% | -81.3 | -0.152 (±0.06) | -6.3 | -9.6 | -27.1 | -18.1 | -15.7 | -1.4 | -3.2 | -53.8 | -27.6 | -46.9 | -83.6 | weak |
| 109 | ZEC | SFP 1h | 587 | 34% | -88.1 | -0.150 (±0.05) | -18.6 | -9.9 | -12.5 | -15.3 | -11.1 | -19.8 | -0.9 | -24.6 | -63.5 | -54.8 | -97.0 | weak |
| 110 | LINK | SFP 1h | 567 | 31% | -141.3 | -0.249 (±0.05) | -17.0 | -16.6 | -23.8 | -35.0 | -24.5 | -26.8 | +2.3 | -76.1 | -65.3 | -103.6 | -149.1 | weak |

Rows: 110. Positive: 17 (luck alone: about 55). At least 1 SE above zero: 3 (luck alone: about 17). At least 2 SE above zero: 1 (luck alone: about 2.5). 'keep': 4 (luck alone, measured: about 14.8).
Net R over all rows: -2170.0 on 23434 trades; gross before fees and slippage -283.0; fees 1305.6.
Costs over all taken trades: fees 1305.6R, 3 bps slippage 550.7R, funding +30.7R (a cost when positive).


**Luck check.**
- If no row had an edge, about 55 of 110 would be positive, about 17 would sit one standard error
  above zero, and about 2.5 two above. Here 17 are positive, 3 sit one standard error above and 1
  sits two above.
- About 15 rows would earn "keep" by chance alone. Four do.
- Fewer good rows than chance would give means the average row loses, not that a few rows are
  special.
- The four "keep" rows:

  | Row | Net R | Trades | Caveat |
  |---|---|---|---|
  | SOL D-line 1h | +32.6 | 208 | lost 11.6R in 2024 |
  | TAO Nested 1h | +22.5 | 74 | 2.7 years of data |
  | TAO D-line 1h | +14.9 | 94 | 2.7 years of data |
  | HYPE D-line 15m | +9.9 | 57 | 1.6 years of data |

## 6. Totals

### Per strategy and chart

| Group | Trades | Win | Net R | R/trade | Gross R | Fees R | Long R | Short R |
|---|---|---|---|---|---|---|---|---|
| D-line 1h | 3198 | 26% | -260.5 | -0.081 | -26.7 | 158.7 | -61.9 | -198.5 |
| D-line 30m | 693 | 25% | -100.1 | -0.144 | -46.4 | 37.9 | -66.4 | -33.6 |
| D-line 15m | 745 | 27% | -62.6 | -0.084 | -1.6 | 42.5 | +12.3 | -74.9 |
| Nested 1h | 2382 | 37% | -254.2 | -0.107 | -91.4 | 109.8 | -143.2 | -111.0 |
| Nested 30m | 4018 | 37% | -406.9 | -0.101 | -43.7 | 249.7 | -298.7 | -108.2 |
| Nested 15m (4h trend) | 4246 | 38% | -321.0 | -0.076 | +139.3 | 315.6 | -214.5 | -106.5 |
| SFP 1h | 8152 | 36% | -764.8 | -0.094 | -212.6 | 391.3 | -462.2 | -302.5 |


### Per coin

| Group | Trades | Win | Net R | R/trade | Gross R | Fees R | Long R | Short R |
|---|---|---|---|---|---|---|---|---|
| LINK | 1519 | 33% | -224.3 | -0.148 | -104.4 | 82.5 | -140.2 | -84.1 |
| BNB | 1065 | 34% | -202.3 | -0.190 | -94.3 | 75.2 | -76.2 | -126.1 |
| ZEC | 2060 | 32% | -182.1 | -0.088 | -33.7 | 103.4 | -54.9 | -127.1 |
| LTC | 1225 | 33% | -175.9 | -0.144 | -68.6 | 72.5 | -136.8 | -39.2 |
| AVAX | 1352 | 34% | -149.7 | -0.111 | -46.3 | 70.4 | -83.8 | -66.0 |
| XRP | 1120 | 34% | -123.9 | -0.111 | -27.8 | 65.3 | -59.2 | -64.8 |
| DOT | 1268 | 37% | -121.6 | -0.096 | -24.3 | 67.8 | -79.0 | -42.7 |
| BTC | 1015 | 34% | -116.0 | -0.114 | -12.3 | 72.1 | -54.3 | -61.8 |
| DOGE | 1156 | 35% | -105.8 | -0.092 | -12.0 | 62.9 | -62.3 | -43.5 |
| ARB | 778 | 34% | -104.5 | -0.134 | -43.9 | 42.5 | -79.5 | -25.0 |
| NEAR | 1371 | 35% | -94.5 | -0.069 | -5.0 | 62.5 | -26.6 | -67.8 |
| ETH | 1482 | 35% | -89.4 | -0.060 | +44.4 | 92.9 | -20.2 | -69.2 |
| BCH | 1244 | 35% | -81.8 | -0.066 | +28.5 | 74.5 | -55.1 | -26.7 |
| INJ | 1017 | 36% | -78.9 | -0.078 | -6.3 | 50.8 | -34.1 | -44.7 |
| SOL | 1420 | 36% | -75.2 | -0.053 | +33.9 | 76.1 | -25.7 | -49.5 |
| HYPE | 500 | 33% | -64.1 | -0.128 | -23.6 | 28.6 | -10.3 | -53.8 |
| ADA | 1339 | 36% | -59.5 | -0.044 | +45.5 | 73.8 | -48.1 | -11.4 |
| SUI | 726 | 36% | -45.4 | -0.063 | +8.5 | 38.3 | -50.5 | +5.1 |
| APT | 840 | 35% | -40.6 | -0.048 | +27.0 | 46.0 | -70.9 | +30.3 |
| TAO | 937 | 34% | -34.5 | -0.037 | +31.8 | 47.3 | -67.0 | +32.5 |


### Per calendar year

| Group | Trades | Win | Net R | R/trade | Gross R | Fees R | Long R | Short R |
|---|---|---|---|---|---|---|---|---|
| 2020 | 2104 | 31% | -386.4 | -0.184 | -225.9 | 110.5 | -195.8 | -190.6 |
| 2021 | 3845 | 35% | -263.7 | -0.069 | -16.7 | 164.2 | -82.5 | -181.2 |
| 2022 | 2942 | 34% | -282.2 | -0.096 | -55.1 | 158.7 | -186.7 | -95.5 |
| 2023 | 2599 | 34% | -364.4 | -0.140 | -127.6 | 164.8 | -130.6 | -233.8 |
| 2024 | 4043 | 35% | -403.8 | -0.100 | -68.8 | 233.8 | -207.7 | -196.1 |
| 2025 | 4427 | 35% | -280.0 | -0.063 | +95.0 | 260.7 | -186.1 | -93.9 |
| 2026 | 3474 | 36% | -189.5 | -0.055 | +116.1 | 212.8 | -245.1 | +55.6 |


### Long and short

| Group | Trades | Win | Net R | R/trade | Gross R | Fees R | Long R | Short R |
|---|---|---|---|---|---|---|---|---|
| long | 12179 | 34% | -1234.6 | -0.101 | -161.4 | 688.8 | -1234.6 | +0.0 |
| short | 11255 | 35% | -935.4 | -0.083 | -121.6 | 616.8 | +0.0 | -935.4 |


Costs over all taken trades: fees 1305.6R, 3 bps slippage 550.7R, funding +30.7R (a cost when positive).

- **Longs lost more than shorts** (-1,235R against -935R).
- **Every coin lost.** TAO, APT and SUI lost least, but they also have the shortest histories.
  LINK, BNB and ZEC lost most.
- **Only Nested 15m with the 4h trend makes money before costs** (+139R gross on 4,246 trades,
  about +0.03R per trade). Its fees are 316R, because its stops are close.

## 7. Do the entries know the direction? (the mirror check)

Each trade is replayed again at the same moment and the same entry price, in the opposite
direction, with the stop and every target reflected around the entry. Distances, fees and costs
stay the same. If the detector's direction carried information, the real trades would clearly beat
their mirror.

**All 20 coins:**


| Strategy | Trades | Real net R | Real win | Mirror net R | Mirror win | Real minus mirror per trade [95%] |
|---|---|---|---|---|---|---|
| D-line 1h | 3198 | -260.5 | 26% | -227.2 | 26% | -0.010 [-0.106, +0.086] |
| D-line 30m | 693 | -100.1 | 25% | -112.6 | 23% | +0.018 [-0.176, +0.213] |
| D-line 15m | 745 | -62.6 | 27% | -57.9 | 26% | -0.006 [-0.201, +0.189] |
| Nested 1h | 2382 | -254.2 | 37% | -147.0 | 38% | -0.045 [-0.133, +0.043] |
| Nested 30m | 4018 | -406.9 | 37% | -248.2 | 38% | -0.039 [-0.109, +0.030] |
| Nested 15m (4h trend) | 4246 | -321.0 | 38% | -516.2 | 36% | +0.046 [-0.022, +0.114] |
| SFP 1h | 8152 | -764.8 | 36% | -593.8 | 36% | -0.021 [-0.071, +0.029] |
| All | 23434 | -2170.0 | 35% | -1902.9 | 34% | -0.011 [-0.042, +0.019] |


**The five demo coins only:**


| Strategy | Trades | Real net R | Real win | Mirror net R | Mirror win | Real minus mirror per trade [95%] |
|---|---|---|---|---|---|---|
| D-line 1h | 628 | -29.6 | 26% | -124.0 | 23% | +0.150 [-0.061, +0.362] |
| D-line 30m | 693 | -100.1 | 25% | -112.6 | 23% | +0.018 [-0.176, +0.213] |
| D-line 15m | 745 | -62.6 | 27% | -57.9 | 26% | -0.006 [-0.201, +0.189] |
| Nested 1h | 494 | +11.7 | 42% | -78.0 | 34% | +0.182 [-0.015, +0.378] |
| Nested 30m | 841 | -40.9 | 39% | -42.4 | 37% | +0.002 [-0.155, +0.159] |
| Nested 15m (4h trend) | 863 | -60.6 | 37% | -72.4 | 37% | +0.014 [-0.141, +0.168] |
| SFP 1h | 1730 | -204.1 | 35% | -133.5 | 35% | -0.041 [-0.149, +0.068] |
| All | 5994 | -486.1 | 33% | -620.8 | 32% | +0.022 [-0.039, +0.084] |


- **Across 23,434 trades, the real direction is no better than the opposite one** (-0.011R per
  trade, range -0.042 to +0.019).
- On the five demo coins, Nested 1h (+0.18R) and D-line 1h (+0.15R) hint at direction, with ranges
  touching zero. Over all 20 coins, both hints disappear (Nested 1h -0.045R, D-line 1h -0.010R).
- Both the real trades and the mirrors lose. After costs, the trade geometry itself is a loser: a
  ladder that banks 15% at 0.75R, with most of the position at the first level.

## 8. Where the R goes (stop, TP1, fees)

### Where the R goes: stop distance

| Stop distance | Trades | Win | Gross R/trade | Fees R/trade | Net R/trade | Net R |
|---|---|---|---|---|---|---|
| under 1% | 965 | 35% | -0.008 | 0.141 | -0.210 | -202.7 |
| 1% to 1.5% | 2787 | 37% | +0.005 | 0.096 | -0.133 | -369.9 |
| 1.5% to 3% | 11716 | 34% | +0.017 | 0.058 | -0.066 | -773.4 |
| 3% or more | 7966 | 34% | -0.062 | 0.028 | -0.103 | -823.9 |


### Where the R goes: how trades end, losers' best move, winners' worst dip (3 bps replay)

| Strategy | Stopped before TP1 | Their R | Losers' median MFE | MFE >= 0.5R | Winners' median dip before TP1 | Dip >= 0.5R |
|---|---|---|---|---|---|---|
| D-line 1h | 60% | -2047.7 | 0.43 | 44% | 0.37 | 36% |
| D-line 30m | 59% | -442.0 | 0.42 | 43% | 0.34 | 29% |
| D-line 15m | 56% | -455.5 | 0.38 | 41% | 0.39 | 42% |
| Nested 1h | 44% | -1114.5 | 0.25 | 21% | 0.30 | 30% |
| Nested 30m | 43% | -1889.5 | 0.25 | 21% | 0.30 | 31% |
| Nested 15m (4h trend) | 42% | -1978.7 | 0.27 | 22% | 0.27 | 29% |
| SFP 1h | 43% | -3748.4 | 0.27 | 23% | 0.29 | 29% |
| All | 46% | -11676.3 | 0.29 | 28% | 0.30 | 31% |


- **The stop is not too tight.**
  - Winners dip a median of 0.27R to 0.39R before TP1.
  - About 30% dip 0.5R or more, and still win.
- **Nested and SFP losers are wrong from the start.**
  - Their median best move is 0.25R to 0.27R.
  - Only about one in five got 0.5R our way.
- **D-line losers often went our way first.** 41% to 44% of them were up 0.5R before turning,
  because D-line's TP1 sits further away. Banking earlier was tested on the lab's dev set and did
  not pay.
- **Before costs, every stop-distance bucket is close to zero.** Far stops (3% or more) are the
  only bucket clearly negative before costs (-0.062R per trade). Close stops lose most after costs,
  because fees per R scale with closeness.

## 9. Caveats

- **Diagnosis, not a test.** Nothing here was pre-registered, and every split was read after the
  results were known. The lab's holdout uses 2020 to 2023 with a different trade-set build (one
  position per coin across strategies, the live entry rules version 2).
- **The same simulator limits as on 7 Dec.**
  - Binance prices stand in for BloFin. The entry is the next candle's open.
  - Inside one minute, the stop is assumed to come first.
  - One position per coin applies inside each strategy and chart, not across strategies as live.
  - Nested TP2/TP3 look back 120 higher-chart candles; live looks back about 64.
  - D-line runs in chunks (section 2).
- **D-line 30m and 15m are not live**, and were run on the five demo coins only. They use the live
  1h stop rule (at least 1.5% away), which removes many close-stop signals on the lower charts.
- **Funding** ends on 30 Nov 2026. It is small: 30.7R over all trades.
- **Coins move together,** so 23,434 trades are not 23,434 independent tries. The ranges are, if
  anything, too narrow.

## 10. How to reproduce

```bash
F=/path/outside/the/repo/fw-data          # klines/ klines1m/ funding/ out/ logs/
C=BTCUSDT,ETHUSDT,ZECUSDT,TAOUSDT,HYPEUSDT   # phase 1; phase 2 as listed in section 2
python3 -I research/backtests/download_klines.py $F/klines   $C 15m,30m,1h,2h,4h 2020-01 2026-12-12
python3 -I research/backtests/download_klines.py $F/funding  $C funding 2020-01 2026-12-12
python3 -I research/backtests/download_klines.py $F/klines1m $C 1m 2020-01 2026-12-12
python3 -I research/backtests/fw_chunks.py $F $C 2026-12-12 > jobs.txt
# phase 2: drop the D-line 30m / 15m lines:  grep -v -E '^dline .* (30m|15m)$'
PY=backend/.venv/bin/python research/backtests/fw_run_signals.sh jobs.txt $F/logs 4
(cd backend && PY=.venv/bin/python .venv/bin/python ../research/backtests/fw_gapfix.py $F)
for S in ${C//,/ }; do python3 -I research/backtests/fw_simulate.py $F $S; done
python3 -I research/backtests/fw_analyze.py $F $C --csv ranking.csv > tables.md
# check against 8 Dec: a 7/8 Dec-layout folder V (2023-11..2026-11-25, D-line folders kl_A/B/C),
# solxrp_signals.py / solxrp_simulate.py as in that report, then
python3 -I research/backtests/fw_simulate.py $V BTCUSDT --legacy   # and ETHUSDT
python3 -I research/backtests/fw_analyze.py $V BTCUSDT,ETHUSDT --verify
```

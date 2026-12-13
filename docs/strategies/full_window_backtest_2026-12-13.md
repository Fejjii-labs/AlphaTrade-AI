# Every strategy from 2020 to 12 Dec 2026 (13 Dec 2026)

Research only. Nothing in `backend/`, `frontend/`, settings, Render, BloFin or Telegram was touched.
Network: `git` and the public candle archive (`data.binance.vision`) only. All numbers are in R (one
R is what one trade risks), after BloFin fees (0.06% per side), 3 bps slippage per side on market
entries and stops, and estimated funding. This is history, not a promise.

**Status of this report: phase 1 (BTC, ETH, ZEC, TAO, HYPE) is complete. Phase 2 (15 more coins) is
still running and will be added to this file.**

## 1. Short answer

The owner asked why the earlier reports only used 2023 to 2025. This run uses everything the archive
has: **1 Jan 2020 (or the coin's first month) to 12 Dec 2026**, including all of 2026 and this
month. It covers every strategy and chart, D-line on 15m, 30m and 1h included.

1. **Over seven years the strategies have no edge on these five coins.**
   - 5,870 trades, **-465.6R** in total.
   - Before any cost the trades make **+18.5R**, about zero. Fees take 338R and slippage 144R.
2. **Every year from 2020 to 2025 lost money. 2026 is the only positive year** (+33.8R on 1,154
   trades). The 2023 to 2026 window the earlier reports used is not typical: it holds the only
   winning year.
3. **Lower-timeframe D-line is worse, as the owner suspected.**
   - D-line 30m: -86.3R on 668 trades. D-line 15m: -63.2R on 718. D-line 1h: -30.2R on 593.
   - BTC D-line 15m is one of the worst rows: -33.9R on 78 trades, 18% winners.
4. **Nested 1h is the only strategy above zero (+11.7R on 494 trades, +0.02R per trade).** That
   is not distinguishable from zero. SFP 1h is the worst (-196R).
5. **BTC and ETH:** no row is clearly positive.
   - ETH D-line 1h, the best row of the 2023 to 2026 screen (+27.1R), is -0.5R over seven years.
   - The best BTC or ETH row is ETH D-line 30m: +7.6R on 156 trades, losing in four of seven years.
6. **The entries pick a direction about as well as a coin flip.** The check: replay every trade
   at the same moment in the opposite direction, with the same stop and target distances.
   - The real direction beats the mirror by +0.025R per trade overall (95% range -0.038 to
     +0.087).
   - No strategy is clearly better than its mirror. Nested 1h comes closest: +0.18R, range
     -0.015 to +0.378.
   - SFP and D-line 15m do no better than their mirror.
7. **The stop is not the main problem.**
   - About half of the trades (48%) are stopped before TP1.
   - Nested losers got a median of only 0.25R in our favour before turning.
   - Winners dipped a median of only 0.30R first.
   - Far stops (3% or more) lose least per trade here, because they pay the least fee per R. The
     closest stops (under 1%) lose most: -0.195R per trade, mostly fees.
   - What decides the result is the direction of the entry, and then costs.

In plain words: you asked "do I have an edge?" Over seven years, on BTC, ETH, ZEC, TAO and HYPE,
with the live rules: **no measurable edge.** The setups are about as often right as wrong, the
winners are not big enough to pay for that, and costs turn break-even into a loss. 2026 has been a
good year for Nested, which is why the live results can look better than this history.

## 2. What was run

- **Data.** Binance USD-M candles (15m, 30m, 1h, 2h, 4h), 1-minute candles and funding rates from
  `data.binance.vision`, 1 Jan 2020 to 12 Dec 2026 (December from the daily archives; funding to
  the end of November, there is no daily funding archive).
  - First signals: BTC 4 Jan 2020, ETH 3 Jan 2020, ZEC 6 Feb 2020, TAO 13 Apr 2024, HYPE 31 May
    2025.
  - ZEC has 7,200 one-minute candles missing (about five days). Missing minutes touch nothing in
    the replay.
- **Pipeline.** The 7/8 Dec coin-screen scripts, unchanged.
  - `solxrp_signals.py` runs the bot's own detectors: Nested `detect_nested` on a rolling
    256-candle window, D-line `detect_dline_live`, and SFP `detect_sfp` with a 0.3% minimum sweep.
  - `bt3y_common.simulate` does the minute-by-minute exits.
  - New, small scripts: `fw_chunks.py` (time chunks), `fw_run_signals.sh` (4 jobs at a time),
    `fw_simulate.py` (slippage, funding, the mirror replay, excursions) and `fw_analyze.py`
    (tables).
- **Live rules.**
  - Market entry at the next candle's open, with the live pre-trade checks.
  - D-line: stop at least 1.5% away, the same rule on 30m and 15m. Its ladder is the detector's
    own: TP1 halfway to the structure, then the structure, then the higher-chart swing.
  - Nested: stage N2 and later, and Nested 15m only with the 4h trend. TP1 at 0.75R (15%), TP2
    50% and TP3 20% at the first levels, a 15% runner trailing 5 candles.
  - No break-even move. One position per coin per strategy and chart.
- **Chunks.** The detectors run on time chunks (Nested and SFP: one year; D-line 1h: one year,
  30m: half a year, 15m: a quarter). Each chunk has two months of warm-up before it and one month
  after. A signal is kept only from the chunk that owns its time. Nested signals do not depend on
  the chunk (rolling 256 candles). D-line scans a whole chunk, so its signals can differ slightly
  from one long scan.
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
| 4 | ETH | D-line 30m | 156 | 33% | +7.6 | +0.049 (±0.13) | -7.9 | +9.6 | +4.0 | -4.3 | -5.6 | -5.0 | +16.9 | -5.2 | +12.8 | +19.5 | -16.8 | watch |
| 9 | BTC | D-line 1h | 90 | 29% | +1.4 | +0.016 (±0.18) | -2.2 | -1.7 | +3.3 | -2.6 | -3.5 | +6.1 | +2.0 | -8.4 | +9.8 | +7.4 | -13.2 | weak |
| 11 | ETH | D-line 1h | 146 | 27% | -0.5 | -0.004 (±0.14) | -2.9 | -5.7 | -12.8 | -1.7 | +14.4 | -3.0 | +11.1 | +7.7 | -8.3 | +9.4 | -27.0 | weak |
| 13 | BTC | Nested 1h | 104 | 40% | -1.9 | -0.018 (±0.12) | +0.1 | -1.6 | -4.7 | +3.7 | +3.5 | -2.6 | -0.2 | +0.8 | -2.7 | +8.2 | -10.2 | weak |
| 14 | ETH | Nested 30m | 200 | 38% | -8.2 | -0.041 (±0.09) | -4.2 | -1.4 | -6.9 | +1.5 | +6.2 | +1.6 | -5.0 | -11.3 | +3.1 | +12.2 | -15.8 | weak |
| 15 | ETH | D-line 15m | 166 | 29% | -8.3 | -0.050 (±0.12) | -1.3 | +3.7 | +1.3 | -3.3 | -2.4 | -3.5 | -2.8 | +12.5 | -20.8 | +5.4 | -20.3 | weak |
| 16 | BTC | D-line 30m | 94 | 26% | -10.6 | -0.113 (±0.16) | -2.5 | -6.3 | +6.8 | +3.4 | -5.1 | -1.8 | -5.1 | -3.6 | -7.0 | -3.2 | -15.3 | weak |
| 20 | ETH | Nested 1h | 129 | 36% | -14.8 | -0.115 (±0.11) | +5.5 | -5.6 | -11.9 | -3.2 | +0.3 | -1.0 | +1.1 | -10.7 | -4.1 | -3.8 | -31.2 | weak |
| 26 | BTC | SFP 1h | 337 | 37% | -22.1 | -0.066 (±0.07) | -12.1 | -17.0 | -7.0 | +4.9 | -12.0 | +14.9 | +6.2 | -14.2 | -7.9 | +10.2 | -44.9 | weak |
| 27 | BTC | Nested 30m | 162 | 36% | -23.9 | -0.148 (±0.10) | -8.3 | -15.1 | +2.6 | -4.5 | -4.5 | +6.5 | -0.5 | -13.9 | -10.0 | -3.4 | -30.6 | weak |
| 29 | ETH | Nested 15m (4h trend) | 246 | 37% | -24.6 | -0.100 (±0.08) | +6.0 | -8.6 | +0.1 | -9.0 | -4.9 | -1.8 | -6.4 | -3.6 | -21.0 | +5.9 | -35.7 | weak |
| 30 | BTC | Nested 15m (4h trend) | 150 | 35% | -25.0 | -0.167 (±0.11) | -0.7 | -18.1 | -10.1 | +2.2 | -0.6 | +6.8 | -4.5 | -15.6 | -9.4 | -4.5 | -33.5 | weak |
| 31 | BTC | D-line 15m | 78 | 18% | -33.9 | -0.435 (±0.15) | -8.8 | -13.9 | -1.0 | +1.1 | -8.4 | -0.7 | -2.2 | +0.6 | -34.5 | -26.9 | -33.9 | weak |
| 33 | ETH | SFP 1h | 439 | 36% | -40.6 | -0.093 (±0.06) | -10.2 | +5.2 | +1.5 | -16.7 | -5.1 | -4.0 | -11.4 | -9.6 | -31.0 | -4.2 | -49.2 | weak |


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


- **BTC lost in five of seven years.** The good years were 2023 (+8.1R) and 2025 (+29.2R).
- **ETH lost in five of seven years.** It was slightly positive in 2024 and 2026.
- **ETH D-line 1h looked like the best row of 2023 to 2026, but over seven years it is about zero.**
  2020 to 2023 lost 23.1R, and 2024 (+14.4R) and 2026 (+11.1R) won it back.

## 4. Full ranking, best to worst (35 rows: 5 coins, 7 strategy and chart pairs)

Columns:
- Long and Short are net R per direction.
- Gross R is before fees, slippage and funding.
- Max DD is the largest fall from a peak, with trades in exit order.

### Full ranking, best to worst

| Rank | Coin | Strategy | Trades | Win | Net R | R/trade (±1 SE) | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 | Long | Short | Gross R | Max DD | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | TAO | Nested 1h | 74 | 53% | +22.5 | +0.303 (±0.15) | - | - | - | - | +10.9 | +5.8 | +5.7 | +10.4 | +12.1 | +26.2 | -3.9 | keep |
| 2 | TAO | D-line 1h | 94 | 33% | +14.9 | +0.159 (±0.19) | - | - | - | - | +9.4 | +10.1 | -4.5 | -5.4 | +20.3 | +21.4 | -10.7 | keep |
| 3 | HYPE | D-line 15m | 57 | 35% | +9.9 | +0.174 (±0.22) | - | - | - | - | - | +4.2 | +5.7 | +4.9 | +5.0 | +15.0 | -7.7 | keep |
| 4 | ETH | D-line 30m | 156 | 33% | +7.6 | +0.049 (±0.13) | -7.9 | +9.6 | +4.0 | -4.3 | -5.6 | -5.0 | +16.9 | -5.2 | +12.8 | +19.5 | -16.8 | watch |
| 5 | HYPE | Nested 1h | 38 | 53% | +7.2 | +0.189 (±0.20) | - | - | - | - | - | +2.6 | +4.6 | +8.3 | -1.1 | +9.8 | -5.5 | watch |
| 6 | TAO | Nested 30m | 139 | 42% | +2.5 | +0.018 (±0.11) | - | - | - | - | -3.1 | -1.5 | +7.1 | -4.3 | +6.9 | +12.4 | -15.7 | weak |
| 7 | TAO | Nested 15m (4h trend) | 142 | 40% | +2.4 | +0.017 (±0.11) | - | - | - | - | -10.8 | +10.9 | +2.3 | -5.0 | +7.4 | +15.5 | -17.7 | weak |
| 8 | ZEC | Nested 15m (4h trend) | 248 | 40% | +1.8 | +0.007 (±0.08) | -8.4 | -1.5 | +2.0 | -8.4 | +6.6 | +4.0 | +7.5 | -3.4 | +5.2 | +27.7 | -18.6 | weak |
| 9 | BTC | D-line 1h | 90 | 29% | +1.4 | +0.016 (±0.18) | -2.2 | -1.7 | +3.3 | -2.6 | -3.5 | +6.1 | +2.0 | -8.4 | +9.8 | +7.4 | -13.2 | weak |
| 10 | ZEC | Nested 30m | 258 | 40% | +0.7 | +0.003 (±0.08) | -6.8 | +6.1 | +5.4 | -4.4 | -3.6 | -5.5 | +9.7 | -19.2 | +20.0 | +20.4 | -19.6 | weak |
| 11 | ETH | D-line 1h | 146 | 27% | -0.5 | -0.004 (±0.14) | -2.9 | -5.7 | -12.8 | -1.7 | +14.4 | -3.0 | +11.1 | +7.7 | -8.3 | +9.4 | -27.0 | weak |
| 12 | ZEC | Nested 1h | 149 | 40% | -1.3 | -0.009 (±0.10) | +7.6 | -3.7 | -12.5 | -7.1 | +3.1 | -5.0 | +16.2 | -9.6 | +8.3 | +6.7 | -32.0 | weak |
| 13 | BTC | Nested 1h | 104 | 40% | -1.9 | -0.018 (±0.12) | +0.1 | -1.6 | -4.7 | +3.7 | +3.5 | -2.6 | -0.2 | +0.8 | -2.7 | +8.2 | -10.2 | weak |
| 14 | ETH | Nested 30m | 200 | 38% | -8.2 | -0.041 (±0.09) | -4.2 | -1.4 | -6.9 | +1.5 | +6.2 | +1.6 | -5.0 | -11.3 | +3.1 | +12.2 | -15.8 | weak |
| 15 | ETH | D-line 15m | 166 | 29% | -8.3 | -0.050 (±0.12) | -1.3 | +3.7 | +1.3 | -3.3 | -2.4 | -3.5 | -2.8 | +12.5 | -20.8 | +5.4 | -20.3 | weak |
| 16 | BTC | D-line 30m | 94 | 26% | -10.6 | -0.113 (±0.16) | -2.5 | -6.3 | +6.8 | +3.4 | -5.1 | -1.8 | -5.1 | -3.6 | -7.0 | -3.2 | -15.3 | weak |
| 17 | ZEC | D-line 15m | 279 | 28% | -11.5 | -0.041 (±0.10) | -4.0 | -1.8 | +7.4 | -2.7 | +2.3 | -11.7 | -1.1 | +14.4 | -26.0 | +10.0 | -31.6 | weak |
| 18 | HYPE | Nested 30m | 82 | 37% | -12.1 | -0.147 (±0.13) | - | - | - | - | - | -12.8 | +0.7 | -6.4 | -5.6 | -4.4 | -13.8 | weak |
| 19 | HYPE | SFP 1h | 137 | 36% | -13.5 | -0.099 (±0.11) | - | - | - | - | - | -11.3 | -2.3 | -6.3 | -7.2 | -5.2 | -22.3 | weak |
| 20 | ETH | Nested 1h | 129 | 36% | -14.8 | -0.115 (±0.11) | +5.5 | -5.6 | -11.9 | -3.2 | +0.3 | -1.0 | +1.1 | -10.7 | -4.1 | -3.8 | -31.2 | weak |
| 21 | HYPE | Nested 15m (4h trend) | 77 | 31% | -15.2 | -0.198 (±0.15) | - | - | - | - | - | -10.6 | -4.6 | -2.3 | -12.9 | -7.4 | -19.8 | weak |
| 22 | TAO | D-line 30m | 120 | 24% | -17.9 | -0.149 (±0.15) | - | - | - | - | -13.1 | -8.2 | +3.5 | -20.8 | +2.9 | -9.0 | -30.2 | weak |
| 23 | HYPE | D-line 30m | 55 | 18% | -18.6 | -0.338 (±0.19) | - | - | - | - | - | -19.0 | +0.4 | -4.2 | -14.4 | -13.8 | -22.8 | weak |
| 24 | TAO | D-line 15m | 138 | 25% | -19.3 | -0.140 (±0.14) | - | - | - | - | +6.8 | -29.4 | +3.3 | -17.1 | -2.2 | -7.8 | -35.9 | weak |
| 25 | HYPE | D-line 1h | 54 | 17% | -21.8 | -0.403 (±0.19) | - | - | - | - | - | -13.2 | -8.5 | -4.2 | -17.6 | -17.5 | -22.6 | weak |
| 26 | BTC | SFP 1h | 337 | 37% | -22.1 | -0.066 (±0.07) | -12.1 | -17.0 | -7.0 | +4.9 | -12.0 | +14.9 | +6.2 | -14.2 | -7.9 | +10.2 | -44.9 | weak |
| 27 | BTC | Nested 30m | 162 | 36% | -23.9 | -0.148 (±0.10) | -8.3 | -15.1 | +2.6 | -4.5 | -4.5 | +6.5 | -0.5 | -13.9 | -10.0 | -3.4 | -30.6 | weak |
| 28 | ZEC | D-line 1h | 209 | 23% | -24.2 | -0.116 (±0.12) | -14.6 | -6.5 | - | -14.4 | +3.7 | +11.8 | -4.2 | +16.8 | -41.1 | -9.8 | -39.8 | weak |
| 29 | ETH | Nested 15m (4h trend) | 246 | 37% | -24.6 | -0.100 (±0.08) | +6.0 | -8.6 | +0.1 | -9.0 | -4.9 | -1.8 | -6.4 | -3.6 | -21.0 | +5.9 | -35.7 | weak |
| 30 | BTC | Nested 15m (4h trend) | 150 | 35% | -25.0 | -0.167 (±0.11) | -0.7 | -18.1 | -10.1 | +2.2 | -0.6 | +6.8 | -4.5 | -15.6 | -9.4 | -4.5 | -33.5 | weak |
| 31 | BTC | D-line 15m | 78 | 18% | -33.9 | -0.435 (±0.15) | -8.8 | -13.9 | -1.0 | +1.1 | -8.4 | -0.7 | -2.2 | +0.6 | -34.5 | -26.9 | -33.9 | weak |
| 32 | TAO | SFP 1h | 230 | 32% | -39.7 | -0.173 (±0.08) | - | - | - | - | -13.7 | -24.9 | -1.0 | -24.8 | -14.9 | -26.8 | -62.2 | weak |
| 33 | ETH | SFP 1h | 439 | 36% | -40.6 | -0.093 (±0.06) | -10.2 | +5.2 | +1.5 | -16.7 | -5.1 | -4.0 | -11.4 | -9.6 | -31.0 | -4.2 | -49.2 | weak |
| 34 | ZEC | D-line 30m | 243 | 22% | -46.9 | -0.193 (±0.10) | -16.0 | -8.5 | +0.6 | -3.8 | -2.5 | -11.9 | -4.8 | -26.2 | -20.6 | -27.9 | -55.8 | weak |
| 35 | ZEC | SFP 1h | 550 | 33% | -80.1 | -0.146 (±0.05) | -18.6 | -9.9 | -4.5 | -15.3 | -11.1 | -19.8 | -0.9 | -21.3 | -58.8 | -48.9 | -89.0 | weak |

Rows: 35. Positive: 10 (luck alone: about 18). At least 1 SE above zero: 1 (luck alone: about 6). At least 2 SE above zero: 1 (luck alone: about 0.8). 'keep': 3 (luck alone, measured: about 5.7).
Net R over all rows: -465.6 on 5870 trades; gross before fees and slippage +18.5; fees 338.1.
Costs over all taken trades: fees 338.1R, 3 bps slippage 143.7R, funding +2.2R (a cost when positive).


**Luck check.**
- If no row had an edge, about 18 of 35 would be positive, and about 6 would sit one standard
  error above zero. Here 10 are positive and 1 is.
- About 5.7 rows would earn "keep" by chance alone. Three do: TAO Nested 1h, TAO D-line 1h and
  HYPE D-line 15m. All three come from coins with under three years of data.
- TAO Nested 1h is the only row two standard errors above zero (+22.5R on 74 trades). With 35
  rows, about one such row is expected by chance.

## 5. Totals

### Per strategy and chart

| Group | Trades | Win | Net R | R/trade | Gross R | Fees R | Long R | Short R |
|---|---|---|---|---|---|---|---|---|
| D-line 1h | 593 | 26% | -30.2 | -0.051 | +10.8 | 30.0 | +6.7 | -36.9 |
| D-line 30m | 668 | 25% | -86.3 | -0.129 | -34.5 | 36.6 | -60.0 | -26.3 |
| D-line 15m | 718 | 27% | -63.2 | -0.088 | -4.4 | 40.9 | +15.2 | -78.4 |
| Nested 1h | 494 | 42% | +11.7 | +0.024 | +47.2 | 24.2 | -0.9 | +12.5 |
| Nested 30m | 841 | 39% | -40.9 | -0.049 | +37.1 | 53.5 | -55.2 | +14.3 |
| Nested 15m (4h trend) | 863 | 37% | -60.6 | -0.070 | +37.2 | 66.7 | -29.8 | -30.8 |
| SFP 1h | 1693 | 35% | -196.1 | -0.116 | -75.0 | 86.2 | -76.3 | -119.8 |


### Per coin

| Group | Trades | Win | Net R | R/trade | Gross R | Fees R | Long R | Short R |
|---|---|---|---|---|---|---|---|---|
| ZEC | 1936 | 32% | -161.5 | -0.083 | -21.8 | 97.3 | -48.5 | -113.0 |
| BTC | 1015 | 34% | -116.0 | -0.114 | -12.3 | 72.1 | -54.3 | -61.8 |
| ETH | 1482 | 35% | -89.4 | -0.060 | +44.4 | 92.9 | -20.2 | -69.2 |
| HYPE | 500 | 33% | -64.1 | -0.128 | -23.6 | 28.6 | -10.3 | -53.8 |
| TAO | 937 | 34% | -34.5 | -0.037 | +31.8 | 47.3 | -67.0 | +32.5 |


### Per calendar year

| Group | Trades | Win | Net R | R/trade | Gross R | Fees R | Long R | Short R |
|---|---|---|---|---|---|---|---|---|
| 2020 | 672 | 31% | -110.3 | -0.164 | -54.0 | 38.9 | -13.0 | -97.4 |
| 2021 | 990 | 32% | -102.4 | -0.103 | -29.1 | 50.2 | -47.3 | -55.1 |
| 2022 | 600 | 35% | -36.2 | -0.060 | +14.7 | 36.1 | -19.4 | -16.8 |
| 2023 | 365 | 29% | -84.7 | -0.232 | -45.7 | 26.5 | -30.1 | -54.6 |
| 2024 | 897 | 34% | -42.8 | -0.048 | +34.1 | 53.9 | -15.4 | -27.3 |
| 2025 | 1192 | 32% | -123.0 | -0.103 | -28.6 | 67.0 | -75.2 | -47.8 |
| 2026 | 1154 | 37% | +33.8 | +0.029 | +127.0 | 65.5 | +0.2 | +33.6 |


### Long and short

| Group | Trades | Win | Net R | R/trade | Gross R | Fees R | Long R | Short R |
|---|---|---|---|---|---|---|---|---|
| long | 2927 | 34% | -200.3 | -0.068 | +76.6 | 173.9 | -200.3 | +0.0 |
| short | 2943 | 33% | -265.3 | -0.090 | -58.1 | 164.2 | +0.0 | -265.3 |


Costs over all taken trades: fees 338.1R, 3 bps slippage 143.7R, funding +2.2R (a cost when positive).

**Strategy by year:**
- Nested 1h made money in 2020, 2024 and 2026, lost in 2021, 2022 and 2023, and was flat in 2025.
- D-line 1h made money only in 2024 and 2025.
- D-line 30m and 15m lost in most years.
- SFP lost in every year.

### Per year and strategy

| Group | Trades | Win | Net R | R/trade | Gross R | Fees R | Long R | Short R |
|---|---|---|---|---|---|---|---|---|
| ('2020', 'D-line 1h') | 71 | 21% | -19.7 | -0.277 | -15.3 | 3.5 | -7.8 | -11.9 |
| ('2020', 'D-line 30m') | 87 | 21% | -26.4 | -0.304 | -19.1 | 4.9 | -5.5 | -20.9 |
| ('2020', 'D-line 15m') | 78 | 26% | -14.1 | -0.180 | -8.3 | 4.2 | +2.0 | -16.0 |
| ('2020', 'Nested 1h') | 53 | 51% | +13.1 | +0.248 | +16.9 | 2.6 | +6.5 | +6.7 |
| ('2020', 'Nested 30m') | 83 | 33% | -19.3 | -0.233 | -11.8 | 5.2 | -8.1 | -11.3 |
| ('2020', 'Nested 15m (4h trend)') | 108 | 40% | -3.1 | -0.029 | +9.9 | 8.3 | +9.1 | -12.2 |
| ('2020', 'SFP 1h') | 192 | 31% | -40.8 | -0.213 | -26.3 | 10.3 | -9.1 | -31.7 |
| ('2021', 'D-line 1h') | 104 | 25% | -14.0 | -0.134 | -7.8 | 4.9 | -8.7 | -5.2 |
| ('2021', 'D-line 30m') | 111 | 25% | -5.1 | -0.046 | +2.4 | 5.8 | -16.0 | +10.9 |
| ('2021', 'D-line 15m') | 138 | 26% | -12.0 | -0.087 | -1.8 | 7.4 | +16.6 | -28.6 |
| ('2021', 'Nested 1h') | 80 | 36% | -10.9 | -0.136 | -5.3 | 3.0 | -5.3 | -5.6 |
| ('2021', 'Nested 30m') | 118 | 37% | -10.5 | -0.089 | +0.6 | 6.5 | -13.0 | +2.5 |
| ('2021', 'Nested 15m (4h trend)') | 133 | 32% | -28.2 | -0.212 | -13.9 | 9.3 | -15.5 | -12.7 |
| ('2021', 'SFP 1h') | 306 | 36% | -21.7 | -0.071 | -3.3 | 13.4 | -5.4 | -16.3 |
| ('2022', 'D-line 1h') | 44 | 23% | -9.5 | -0.215 | -6.3 | 2.2 | -4.1 | -5.4 |
| ('2022', 'D-line 30m') | 59 | 36% | +11.5 | +0.195 | +15.9 | 3.3 | +5.1 | +6.4 |
| ('2022', 'D-line 15m') | 64 | 36% | +7.7 | +0.121 | +13.5 | 4.0 | +15.7 | -8.0 |
| ('2022', 'Nested 1h') | 60 | 25% | -29.1 | -0.484 | -24.5 | 3.1 | -21.5 | -7.6 |
| ('2022', 'Nested 30m') | 106 | 39% | +1.1 | +0.010 | +10.3 | 6.7 | -5.4 | +6.5 |
| ('2022', 'Nested 15m (4h trend)') | 91 | 36% | -8.0 | -0.088 | +2.3 | 7.3 | -4.0 | -4.0 |
| ('2022', 'SFP 1h') | 176 | 39% | -9.9 | -0.056 | +3.5 | 9.6 | -5.1 | -4.8 |
| ('2023', 'D-line 1h') | 39 | 15% | -18.7 | -0.479 | -15.2 | 2.2 | -0.3 | -18.4 |
| ('2023', 'D-line 30m') | 46 | 28% | -4.8 | -0.104 | -0.8 | 2.7 | +4.4 | -9.2 |
| ('2023', 'D-line 15m') | 34 | 26% | -4.9 | -0.144 | -1.8 | 2.1 | +3.1 | -8.0 |
| ('2023', 'Nested 1h') | 32 | 34% | -6.6 | -0.208 | -3.6 | 2.1 | -0.7 | -6.0 |
| ('2023', 'Nested 30m') | 44 | 36% | -7.4 | -0.169 | -1.8 | 3.8 | -9.8 | +2.4 |
| ('2023', 'Nested 15m (4h trend)') | 47 | 28% | -15.2 | -0.322 | -8.5 | 4.4 | -12.1 | -3.0 |
| ('2023', 'SFP 1h') | 123 | 31% | -27.2 | -0.221 | -13.9 | 9.1 | -14.6 | -12.5 |
| ('2024', 'D-line 1h') | 88 | 34% | +24.1 | +0.274 | +29.8 | 4.4 | +6.8 | +17.3 |
| ('2024', 'D-line 30m') | 86 | 22% | -26.4 | -0.307 | -19.5 | 4.7 | -14.4 | -12.0 |
| ('2024', 'D-line 15m') | 124 | 28% | -1.7 | -0.014 | +8.3 | 6.9 | +9.0 | -10.6 |
| ('2024', 'Nested 1h') | 72 | 47% | +17.8 | +0.248 | +23.5 | 4.0 | +9.9 | +8.0 |
| ('2024', 'Nested 30m') | 123 | 40% | -5.0 | -0.040 | +6.8 | 8.2 | -7.6 | +2.7 |
| ('2024', 'Nested 15m (4h trend)') | 147 | 37% | -9.7 | -0.066 | +7.6 | 11.9 | -10.2 | +0.5 |
| ('2024', 'SFP 1h') | 257 | 32% | -41.9 | -0.163 | -22.3 | 13.8 | -8.9 | -33.1 |
| ('2025', 'D-line 1h') | 129 | 30% | +11.7 | +0.091 | +20.7 | 6.5 | +3.8 | +7.9 |
| ('2025', 'D-line 30m') | 136 | 19% | -46.0 | -0.338 | -35.4 | 7.4 | -32.2 | -13.8 |
| ('2025', 'D-line 15m') | 152 | 22% | -41.1 | -0.270 | -28.1 | 8.7 | -19.9 | -21.1 |
| ('2025', 'Nested 1h') | 84 | 39% | -0.1 | -0.001 | +5.3 | 3.9 | -3.0 | +2.9 |
| ('2025', 'Nested 30m') | 185 | 37% | -11.7 | -0.063 | +4.7 | 11.7 | -14.4 | +2.7 |
| ('2025', 'Nested 15m (4h trend)') | 176 | 42% | +9.4 | +0.053 | +28.7 | 13.7 | +5.4 | +4.0 |
| ('2025', 'SFP 1h') | 330 | 33% | -45.2 | -0.137 | -24.6 | 15.1 | -14.9 | -30.3 |
| ('2026', 'D-line 1h') | 118 | 24% | -4.2 | -0.035 | +4.9 | 6.2 | +16.9 | -21.1 |
| ('2026', 'D-line 30m') | 143 | 29% | +10.8 | +0.076 | +22.1 | 7.8 | -1.4 | +12.2 |
| ('2026', 'D-line 15m') | 128 | 30% | +2.9 | +0.023 | +13.8 | 7.6 | -11.2 | +14.1 |
| ('2026', 'Nested 1h') | 113 | 52% | +27.4 | +0.242 | +34.9 | 5.5 | +13.3 | +14.1 |
| ('2026', 'Nested 30m') | 182 | 45% | +12.0 | +0.066 | +28.3 | 11.5 | +3.2 | +8.8 |
| ('2026', 'Nested 15m (4h trend)') | 161 | 38% | -5.8 | -0.036 | +11.1 | 11.8 | -2.4 | -3.4 |
| ('2026', 'SFP 1h') | 309 | 39% | -9.4 | -0.030 | +11.9 | 15.0 | -18.3 | +8.9 |


## 6. Do the entries know the direction? (the mirror check)

Each trade is replayed again at the same moment and the same entry price, in the opposite
direction, with the stop and every target reflected around the entry. Distances, fees and costs
stay the same. If the detector's direction carried information, the real trades would clearly beat
their mirror.

### Mirror check: same moment, opposite direction, same stop and target distances (3 bps, funding)

| Strategy | Trades | Real net R | Real win | Mirror net R | Mirror win | Real minus mirror per trade [95%] |
|---|---|---|---|---|---|---|
| D-line 1h | 593 | -30.2 | 26% | -103.5 | 23% | +0.124 [-0.096, +0.343] |
| D-line 30m | 668 | -86.3 | 25% | -122.3 | 22% | +0.054 [-0.144, +0.252] |
| D-line 15m | 718 | -63.2 | 27% | -55.8 | 26% | -0.010 [-0.208, +0.188] |
| Nested 1h | 494 | +11.7 | 42% | -78.0 | 34% | +0.182 [-0.015, +0.378] |
| Nested 30m | 841 | -40.9 | 39% | -42.4 | 37% | +0.002 [-0.155, +0.159] |
| Nested 15m (4h trend) | 863 | -60.6 | 37% | -72.4 | 37% | +0.014 [-0.141, +0.168] |
| SFP 1h | 1693 | -196.1 | 35% | -135.7 | 35% | -0.036 [-0.146, +0.074] |
| All | 5870 | -465.6 | 33% | -610.1 | 32% | +0.025 [-0.038, +0.087] |


- Over all 5,870 trades, the real direction is ahead of its mirror by +0.025R per trade. That is
  inside the noise.
- **Nested 1h is the only strategy with a hint of direction** (+0.18R per trade, the range just
  touching zero). It is also the only strategy above zero.
- **D-line 15m, Nested 30m, Nested 15m and SFP:** taking the opposite trade would have done about
  as well, or better.
- Both the real trades and their mirrors lose. The geometry itself loses after costs: a ladder that
  banks 15% at 0.75R, with most of the position at the first level.

## 7. Where the R goes (stop, TP1, fees)

### Where the R goes: stop distance

| Stop distance | Trades | Win | Gross R/trade | Fees R/trade | Net R/trade | Net R |
|---|---|---|---|---|---|---|
| under 1% | 222 | 35% | +0.008 | 0.141 | -0.195 | -43.4 |
| 1% to 1.5% | 656 | 35% | -0.012 | 0.096 | -0.151 | -99.3 |
| 1.5% to 3% | 3306 | 32% | +0.009 | 0.059 | -0.075 | -246.8 |
| 3% or more | 1686 | 35% | -0.003 | 0.029 | -0.045 | -76.1 |


### Where the R goes: how trades end, losers' best move, winners' worst dip (3 bps replay)

| Strategy | Stopped before TP1 | Their R | Losers' median MFE | MFE >= 0.5R | Winners' median dip before TP1 | Dip >= 0.5R |
|---|---|---|---|---|---|---|
| D-line 1h | 59% | -376.3 | 0.46 | 47% | 0.38 | 35% |
| D-line 30m | 58% | -422.6 | 0.42 | 43% | 0.34 | 29% |
| D-line 15m | 56% | -437.0 | 0.38 | 40% | 0.40 | 42% |
| Nested 1h | 40% | -215.8 | 0.25 | 20% | 0.29 | 30% |
| Nested 30m | 44% | -402.1 | 0.24 | 19% | 0.30 | 34% |
| Nested 15m (4h trend) | 43% | -411.1 | 0.25 | 22% | 0.26 | 29% |
| SFP 1h | 43% | -786.5 | 0.28 | 21% | 0.29 | 28% |
| All | 48% | -3051.2 | 0.31 | 30% | 0.30 | 32% |

wrote /tmp/claude-0/s/769546437573/scratchpad/fw_ranking.csv

- **Stops are not too tight.**
  - Winners dip a median of 0.26R to 0.40R before TP1.
  - Only about 30% dip 0.5R or more, and those still win.
  - A wider stop would also cut the R per trade of every winner.
- **Nested losers are wrong from the start.**
  - Their median best move is 0.25R. Only about one in five got 0.5R our way.
  - TP1 at 0.75R is not "just missed".
- **D-line losers often went our way first.**
  - 40% to 47% of them were up 0.5R before turning, because D-line's TP1 sits further away.
  - Banking earlier was tested on dev v2 and did not pay.
- **Costs scale with how close the stop is.**
  - Under 1%: fees take 0.14R per trade.
  - 3% or more: fees take 0.03R per trade.
  - Before costs every stop bucket is about zero.

## 8. Caveats

- **Diagnosis, not a test.** Nothing here was pre-registered, and every split was read after the
  results were known. 2020 to 2023 is not "unseen" for every question: the lab holdout covers it
  with a different trade-set build.
- **The same simulator limits as on 7 Dec.**
  - Binance prices stand in for BloFin. The entry is the next candle's open.
  - Inside one minute, the stop is assumed to come first.
  - One position per coin applies inside each strategy and chart, not across strategies as live.
  - Nested TP2/TP3 look back 120 higher-chart candles; live looks back about 64.
  - D-line runs in chunks (section 2).
- **D-line 30m and 15m are not live.** They use the live 1h stop rule (at least 1.5% away). That
  removes many close-stop signals on the lower charts.
- **Funding** ends on 30 Nov 2026 (no daily archive). It is small: +2.2R in total.
- **Coins move together,** so 5,870 trades are not 5,870 independent tries. The ranges are, if
  anything, too narrow.

## 9. How to reproduce

```bash
F=/path/outside/the/repo/fw-data          # klines/ klines1m/ funding/ out/ logs/
C=BTCUSDT,ETHUSDT,ZECUSDT,TAOUSDT,HYPEUSDT
python3 -I research/backtests/download_klines.py $F/klines   $C 15m,30m,1h,2h,4h 2020-01 2026-12-12
python3 -I research/backtests/download_klines.py $F/funding  $C funding 2020-01 2026-12-12
python3 -I research/backtests/download_klines.py $F/klines1m $C 1m 2020-01 2026-12-12
python3 -I research/backtests/fw_chunks.py $F $C 2026-12-12 > jobs.txt
PY=backend/.venv/bin/python research/backtests/fw_run_signals.sh jobs.txt $F/logs 4
for S in ${C//,/ }; do python3 -I research/backtests/fw_simulate.py $F $S; done
python3 -I research/backtests/fw_analyze.py $F $C --csv ranking.csv > tables.md
# check against 8 Dec: a 7/8 Dec-layout folder V (2023-11..2026-11-25, D-line folders kl_A/B/C),
# solxrp_signals.py / solxrp_simulate.py as in that report, then
python3 -I research/backtests/fw_simulate.py $V BTCUSDT --legacy   # and ETHUSDT
python3 -I research/backtests/fw_analyze.py $V BTCUSDT,ETHUSDT --verify
```

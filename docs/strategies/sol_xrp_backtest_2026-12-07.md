# SOL and XRP: how the live strategies would have done (7 Dec 2026)

Research only. Nothing in `backend/`, `frontend/`, settings, Render, BloFin or Telegram was touched.
This is history, not a promise: a strategy that made R in the past can lose it in the future, and
one that lost can win. All numbers are in R (one R is what one trade risks), after BloFin fees.

## 1. Short answer

On three years of SOL and XRP history, **none of the strategies copied over from TAO and HYPE
earned a clear edge.** Nothing earns "keep". The best that can be said is that Nested on the 1h
chart was slightly positive on both coins, and it is the only one worth leaving on while it is
watched. D-line, Nested 30m, Nested 15m (SOL) and SFP were flat or negative.

How to read the verdicts (the rule was fixed before the tables were read):

- **keep**: average R per trade at least +0.10, positive in at least 2 of the 3 yearly blocks,
  and at least 40 trades;
- **weak**: average R below +0.02 (negative, or too close to zero to matter after fees);
- **watch**: everything else.

| Strategy | SOL verdict | SOL total R (trades) | XRP verdict | XRP total R (trades) |
|---|---|---|---|---|
| D-line 1h | weak | -9.3R (90) | weak | -2.4R (74) |
| Nested 1h | watch | +4.6R (69) | watch | +2.7R (46) |
| Nested 30m | weak | -13.9R (135) | weak | -8.8R (80) |
| Nested 15m (4h trend) | weak | -11.9R (124) | not live (watch if it were: +4.3R, 102) | +4.3R (102) |
| SFP 1h | weak (flat: +0.2R) | +0.2R (224) | weak | -14.4R (190) |

Why nothing is stronger than "watch":

- The noise is large. The standard error of the average R per trade is 0.1 to 0.2R on these
  samples, so even the best "watch" (Nested 1h, about +0.06R per trade) cannot be told apart from
  zero. The two weakest rows (SOL Nested 30m and SOL D-line, about -0.10R per trade) are only one
  standard error or less below zero.
- Results flip from year to year. Nested 1h on SOL: -1.5R, +7.1R, -1.0R. D-line on XRP: -11.8R,
  +16.8R, -7.3R. A good year on one coin was followed by a bad one almost every time.
- Drawdowns are real: SFP on XRP fell 27R from its peak, D-line on SOL lost 14 trades in a row.
- For comparison, the same scripts on BTC, ETH and ZEC were not uniformly good either. D-line did
  well on ETH (+27R) and ZEC (+14R) but not on BTC (+0.8R). SFP 1h lost on ETH and ZEC and made
  +15.5R on BTC. SOL and XRP are not worse than the older coins in a way that is clearly beyond
  noise, but they are not better. The standout older results (D-line on ETH, Nested on ZEC) did not
  carry over to SOL or XRP.

## 2. What was run

**Data.** Binance USD-M perpetual candles from `data.binance.vision` (SOLUSDT, XRPUSDT, and
BTCUSDT, ETHUSDT, ZECUSDT for the side-by-side): 15m, 30m, 1h, 2h, 4h, 1d, 1-minute candles and funding
rates, 1 Nov 2023 to 25 Nov 2026, the same window as the 26 Nov three-year report. No 1-minute
candle is missing. Raw data stayed in a scratch folder outside the repo.

**Same pipeline, all five coins.** BTC, ETH and ZEC were re-run through exactly the same scripts as
SOL and XRP, so the side-by-side is like for like and not copied from older tables. Check: Nested
1h (stage N2 and later, the same stepped exits) gives BTC 43 trades +3.6R, ETH 53 trades 0.0R and
ZEC 69 trades +11.7R, which equals the sums of the "earlier" and "blind" columns of the 26 Nov
report (BTC 28+15 trades, +1.1R +2.5R; ETH 37+16, -1.2R +1.2R; ZEC 34+35, -3.9R +15.7R). So the
pipeline reproduces the old report.

**Signals.** The bot's own detectors (`detect_dline_live`, `detect_nested` on a rolling 256-candle
window, `detect_sfp` with a 0.3% minimum sweep), through the existing study scripts. Market entry at
the open of the candle after the signal. Live pre-trade checks on every trade (10 bps zone, planned
reward at least the risk, fee rule, and for D-line reward to TP2 at least 2x the risk).

**Live rules used, per strategy** (the same exits the earlier reports use for the other coins):

| Strategy | Charts | Filter | Exits |
|---|---|---|---|
| D-line | 1h | stop at least 1.5% of the entry away | the detector's ladder: TP1 15% halfway to the structure, TP2 50% at the structure, TP3 20% at the next-chart swing, 15% runner trailing the last 5 closed candles; the stop does not move after TP1 |
| Nested | 1h, 30m (SOL and XRP), 15m (SOL only) | stage N2 and later; on 15m only trades with the 4h trend (long above, short below the EMA-50 of the 4h closes) | TP1 0.75R (15%), TP2 (50%) and TP3 (20%) at the first levels beyond it, first of measured move and higher-chart swing, no break-even, 15% runner trailing 5 candles |
| SFP | 1h | the bot's detector, 0.3% minimum sweep | the same stepped ladder as Nested |

Other simulation rules: one position per coin within each strategy and chart (a signal that starts
while the previous trade of that series is open is skipped); stop first inside the same minute;
fees 0.06% on market entries and every exit; funding left out (the older reports found it moves
totals by less than 1R). Max drawdown is the biggest fall of cumulative R from a peak, trades in
exit order. Worst losing streak is the longest run of trades with R at or below zero.

**Years** are the blocks of the earlier reports: Nov 2023 to Oct 2024, Nov 2024 to Oct 2025, and
Nov 2025 to 25 Nov 2026 (about 13 months).

Scripts (new, small; no old script was edited so older outputs stay reproducible):
`research/backtests/solxrp_signals.py`, `solxrp_simulate.py`, `solxrp_analyze.py`. Commands are in
section 5.

## 3. What the scripts could not reproduce

Said plainly instead of invented:

1. **Nested TP2/TP3 look-back.** Live builds the higher chart from the last 256 trigger candles it
   reads (about 64 higher candles). The scripts look back 120 higher candles (`pivot_levels`). The
   5 Dec D-line/Nested baseline note estimated that this changes TP2 or TP3 on roughly a quarter of
   the Nested ladders. Nested and SFP results here use the 120-candle look-back, so they can differ
   a little from what live would have done. This was not fixed.
2. **SFP exits.** The 26 Nov report modelled live SFP as one full-size target. This request said to
   use the stepped ladder for SFP, so that is what was run. I could not read the Render settings to
   confirm which one live uses on SFP.
3. **One position per coin across strategies.** Live takes one position per coin for all
   strategies together. Here it is applied inside each strategy and chart only, so overlapping
   trades from different strategies are counted separately.
4. **Small-size merging.** Live merges a leg below the exchange minimum into the next leg. Not
   modelled.
5. **Entry price.** Entry is the next candle's open, as in the earlier reports, not the live
   order-book quote.
6. **Slippage and funding** are not in the tables. Binance prices stand in for BloFin.
7. The D-line detector's own bookkeeping for a second attempt on the same line still assumes
   break-even after TP1 (noted on 5 Dec). The signals are the detector's, so this is included as
   is.
8. TAO and HYPE are not covered here (no new run was needed for them).

## 4. Verdict by strategy, in plain words

**D-line 1h: weak on both.** SOL lost 9.3R over 90 trades (27% wins, -0.10R per trade, 14 losses in
a row at worst). XRP lost 2.4R over 74 trades. Both coins lost badly in the first year (-14R and
-12R) and then bounced in the second year (+6R and +17R) before losing again in the last year
(-2R and -7R). Win rate was 26 to 27%, so it depends on a few big winners. On ETH the same rules made +27R, so this
is a coin question, not a rule problem.

**Nested 1h: watch on both.** The only strategy that was positive on both coins: SOL +4.6R on 69
trades, XRP +2.7R on 46 trades, about +0.06R per trade each. That is a thin result, inside the
noise, and the years alternate (SOL: -1.5R, +7.1R, -1.0R; XRP: -3.4R, +8.1R, -2.0R). It is similar to
BTC (+3.6R) and ETH (0.0R) and below ZEC (+11.7R).

**Nested 30m: weak on both.** SOL -13.9R on 135 trades (negative in all three years), XRP -8.8R on
80 trades (very bad first year, flat after). On BTC, ETH and ZEC the same strategy was about flat,
so SOL and XRP are the worst of the five.

**Nested 15m with the 4h trend (SOL live): weak on SOL.** SOL -11.9R on 124 trades, negative in all
three years. XRP, where it is not live, made +4.3R on 102 trades (negative first year, positive
after), which would be a "watch". The older coins: ZEC +19.3R, BTC +1.2R, ETH -13.5R. The 4h-trend
filter did not rescue SOL.

**SFP 1h: weak on both.** SOL ended at +0.2R on 224 trades: +7.0R and +7.6R in the first two years,
then -14.5R in the last year, so the latest year is the worst. XRP lost 14.4R on 190 trades with a
27R drawdown. On older coins SFP 1h made +15.5R on BTC and lost 13R and 18R on ETH and ZEC. SFP has
been the weakest family in every earlier report too.

**What this means for the watchlist swap.** The copy of the strategies to SOL and XRP has no
history behind it. If the owner wants to cut exposure, the weakest rows are SOL Nested 30m, SOL
Nested 15m, SOL D-line and XRP SFP. Nested 1h is the one to keep watching. These are verdicts about
history; the decision stays with the owner.

## 5. How to reproduce

```bash
B=/path/outside/the/repo/bt-data     # klines/ klines1m/ funding/ out/
python3 research/backtests/download_klines.py $B/klines SOLUSDT,XRPUSDT 15m,30m,1h,2h,4h,1d 2023-11 2026-11-25
python3 research/backtests/download_klines.py $B/klines1m SOLUSDT,XRPUSDT 1m 2023-11 2026-11-25
python3 research/backtests/download_klines.py $B/funding SOLUSDT,XRPUSDT funding 2023-11 2026-10-31
cd backend   # backend venv, PYTHONPATH=src
python ../research/backtests/solxrp_signals.py nested $B/klines $B/klines1m $B/out/sn_nested_SOLUSDT_all.json SOLUSDT 15m,30m,1h
SFP_MIN_SWEEP=0.003 python ../research/backtests/solxrp_signals.py sfp $B/klines $B/klines1m $B/out/sn_sfp_SOLUSDT.json SOLUSDT 1h
# D-line: yearly folders A (to Nov 2024), B (Oct 2024 to Nov 2025), C (Oct 2025 on), 1h and 4h candles only
python ../research/backtests/solxrp_signals.py dline $B/kl_A $B/out/dline_SOLUSDT_A.json SOLUSDT 1h   # and B, C
cd ..
python3 -I research/backtests/solxrp_simulate.py $B SOLUSDT          # then XRPUSDT, and BTC/ETH/ZEC for the comparison
python3 -I research/backtests/solxrp_analyze.py $B > tables.md
```

## 6. Tables

Each strategy has two tables: totals over the three years, then the same split by year (trades /
total R / average R per trade). The standard error is one standard error of the average. SOL and
XRP are the new coins; BTC, ETH and ZEC are the comparison. Max drawdown is shown as a negative R
number.


### D-line 1h

| Coin | Trades | Win rate | Avg R (± 1 std error) | Total R | Max drawdown (R) | Worst losing streak |
|---|---|---|---|---|---|---|
| SOL | 90 | 27% | -0.104 (±0.17) | -9.3 | -18.9 | 14 |
| XRP | 74 | 26% | -0.032 (±0.20) | -2.4 | -11.8 | 9 |
| BTC | 25 | 24% | +0.031 (±0.40) | +0.8 | -7.5 | 7 |
| ETH | 53 | 42% | +0.512 (±0.26) | +27.1 | -7.4 | 5 |
| ZEC | 107 | 26% | +0.130 (±0.19) | +13.9 | -11.8 | 9 |

| Coin | Nov23-Oct24 trades / total R / avg R | Nov24-Oct25 trades / total R / avg R | Nov25-Nov26 trades / total R / avg R |
|---|---|---|---|
| SOL | 36 / -14.0 / -0.39 | 35 / +6.3 / +0.18 | 19 / -1.7 / -0.09 |
| XRP | 21 / -11.8 / -0.56 | 30 / +16.8 / +0.56 | 23 / -7.3 / -0.32 |
| BTC | 10 / -7.5 / -0.75 | 10 / +6.5 / +0.65 | 5 / +1.7 / +0.35 |
| ETH | 13 / +14.0 / +1.08 | 22 / +4.1 / +0.19 | 18 / +9.1 / +0.50 |
| ZEC | 22 / +6.1 / +0.28 | 39 / +8.2 / +0.21 | 46 / -0.4 / -0.01 |

### Nested 1h

| Coin | Trades | Win rate | Avg R (± 1 std error) | Total R | Max drawdown (R) | Worst losing streak |
|---|---|---|---|---|---|---|
| SOL | 69 | 41% | +0.067 (±0.16) | +4.6 | -11.6 | 12 |
| XRP | 46 | 41% | +0.059 (±0.19) | +2.7 | -5.1 | 5 |
| BTC | 43 | 42% | +0.084 (±0.20) | +3.6 | -7.3 | 7 |
| ETH | 53 | 36% | -0.000 (±0.19) | -0.0 | -7.6 | 7 |
| ZEC | 69 | 46% | +0.170 (±0.15) | +11.7 | -8.1 | 7 |

| Coin | Nov23-Oct24 trades / total R / avg R | Nov24-Oct25 trades / total R / avg R | Nov25-Nov26 trades / total R / avg R |
|---|---|---|---|
| SOL | 28 / -1.5 / -0.05 | 26 / +7.1 / +0.27 | 15 / -1.0 / -0.07 |
| XRP | 16 / -3.4 / -0.21 | 13 / +8.1 / +0.62 | 17 / -2.0 / -0.12 |
| BTC | 16 / +3.5 / +0.22 | 12 / -2.4 / -0.20 | 15 / +2.5 / +0.17 |
| ETH | 19 / -3.0 / -0.16 | 18 / +1.8 / +0.10 | 16 / +1.2 / +0.08 |
| ZEC | 15 / +0.3 / +0.02 | 19 / -4.2 / -0.22 | 35 / +15.7 / +0.45 |

### Nested 30m

| Coin | Trades | Win rate | Avg R (± 1 std error) | Total R | Max drawdown (R) | Worst losing streak |
|---|---|---|---|---|---|---|
| SOL | 135 | 38% | -0.103 (±0.10) | -13.9 | -19.2 | 8 |
| XRP | 80 | 35% | -0.110 (±0.14) | -8.8 | -12.0 | 6 |
| BTC | 69 | 42% | +0.022 (±0.16) | +1.5 | -8.7 | 4 |
| ETH | 80 | 36% | -0.022 (±0.15) | -1.7 | -11.0 | 11 |
| ZEC | 133 | 38% | -0.021 (±0.11) | -2.8 | -14.7 | 6 |

| Coin | Nov23-Oct24 trades / total R / avg R | Nov24-Oct25 trades / total R / avg R | Nov25-Nov26 trades / total R / avg R |
|---|---|---|---|
| SOL | 52 / -4.0 / -0.08 | 48 / -3.9 / -0.08 | 35 / -6.0 / -0.17 |
| XRP | 24 / -9.3 / -0.39 | 31 / +0.9 / +0.03 | 25 / -0.3 / -0.01 |
| BTC | 26 / -4.4 / -0.17 | 22 / +4.2 / +0.19 | 21 / +1.7 / +0.08 |
| ETH | 28 / +0.3 / +0.01 | 33 / +6.1 / +0.18 | 19 / -8.1 / -0.42 |
| ZEC | 31 / -11.5 / -0.37 | 50 / +0.5 / +0.01 | 52 / +8.2 / +0.16 |

### Nested 15m (4h trend)

| Coin | Trades | Win rate | Avg R (± 1 std error) | Total R | Max drawdown (R) | Worst losing streak |
|---|---|---|---|---|---|---|
| SOL | 124 | 35% | -0.096 (±0.11) | -11.9 | -15.5 | 7 |
| XRP | 102 | 41% | +0.042 (±0.13) | +4.3 | -10.4 | 6 |
| BTC | 62 | 40% | +0.020 (±0.17) | +1.2 | -8.9 | 4 |
| ETH | 88 | 33% | -0.154 (±0.13) | -13.5 | -15.3 | 9 |
| ZEC | 124 | 44% | +0.156 (±0.12) | +19.3 | -10.9 | 8 |

| Coin | Nov23-Oct24 trades / total R / avg R | Nov24-Oct25 trades / total R / avg R | Nov25-Nov26 trades / total R / avg R |
|---|---|---|---|
| SOL | 58 / -2.8 / -0.05 | 48 / -6.6 / -0.14 | 18 / -2.5 / -0.14 |
| XRP | 20 / -3.8 / -0.19 | 49 / +4.4 / +0.09 | 33 / +3.7 / +0.11 |
| BTC | 25 / +0.8 / +0.03 | 18 / +9.3 / +0.52 | 19 / -8.9 / -0.47 |
| ETH | 34 / -9.5 / -0.28 | 29 / +2.7 / +0.09 | 25 / -6.8 / -0.27 |
| ZEC | 28 / +7.7 / +0.27 | 46 / +8.3 / +0.18 | 50 / +3.3 / +0.07 |

### SFP 1h

| Coin | Trades | Win rate | Avg R (± 1 std error) | Total R | Max drawdown (R) | Worst losing streak |
|---|---|---|---|---|---|---|
| SOL | 224 | 39% | +0.001 (±0.09) | +0.2 | -19.1 | 10 |
| XRP | 190 | 36% | -0.076 (±0.09) | -14.4 | -27.4 | 10 |
| BTC | 108 | 43% | +0.144 (±0.13) | +15.5 | -14.0 | 8 |
| ETH | 156 | 34% | -0.085 (±0.11) | -13.3 | -26.9 | 11 |
| ZEC | 271 | 35% | -0.068 (±0.08) | -18.4 | -40.3 | 10 |

| Coin | Nov23-Oct24 trades / total R / avg R | Nov24-Oct25 trades / total R / avg R | Nov25-Nov26 trades / total R / avg R |
|---|---|---|---|
| SOL | 78 / +7.0 / +0.09 | 78 / +7.6 / +0.10 | 68 / -14.5 / -0.21 |
| XRP | 53 / -7.6 / -0.14 | 83 / -10.0 / -0.12 | 54 / +3.2 / +0.06 |
| BTC | 48 / -1.5 / -0.03 | 35 / +7.4 / +0.21 | 25 / +9.7 / +0.39 |
| ETH | 51 / -1.2 / -0.02 | 63 / -2.0 / -0.03 | 42 / -10.1 / -0.24 |
| ZEC | 75 / -0.8 / -0.01 | 99 / -12.1 / -0.12 | 97 / -5.6 / -0.06 |

History, not a promise: these are replays of past prices with a simulator that is simpler than the live bot (section 3). They say how the rules would have behaved, not how they will behave.

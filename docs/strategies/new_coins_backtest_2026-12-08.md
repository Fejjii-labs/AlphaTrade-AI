# Six candidate coins: how the live strategies would have done (8 Dec 2026)

Research only. Nothing in `backend/`, `frontend/`, settings, Render, BloFin or Telegram was touched.
This is history, not a promise. All numbers are in R (one R is what one trade risks), after BloFin
fees. The method, data window, filters, exits and verdict rule are the same as in the 7 Dec SOL/XRP
report (`sol_xrp_backtest_2026-12-07.md`). Only the coins are different.

Candidates (Binance USD-M perpetuals): BNBUSDT, DOGEUSDT, LINKUSDT, AVAXUSDT, ADAUSDT, SUIUSDT.

## 1. Short answer

Two coin and strategy pairs pass the "keep" rule. Four more are "watch". The other 24 are "weak".

- **LINK D-line 1h: keep.** +13.8R on 73 trades, +0.19R per trade. It lost in the first year and
  made money in the last two.
- **AVAX Nested 15m (4h trend): keep.** +25.4R on 146 trades, +0.17R per trade. It lost in the
  first year and made money in the last two. This is the best result in the screen.
- **Watch:** BNB Nested 1h (+5.2R, 61 trades), DOGE Nested 30m (+15.6R, 114 trades, but almost all
  of it from one year), ADA D-line 1h (+3.2R, 81 trades) and SUI SFP 1h (+3.6R, 172 trades). SUI
  SFP is "watch" only because of one trade that was still open when the data ended. Without that
  trade it is -23.6R, so treat it as weak (section 5).
- **SFP 1h is weak on every candidate.** It lost 22R to 54R on five of the six coins.
- **No candidate is positive with all five strategies on.** Summed over the five rows, every coin
  lost: BNB -45R, DOGE -57R, LINK -55R, AVAX -47R, ADA -30R, SUI -18R. Most of that is SFP.

Even the two "keep" results are thin. LINK D-line is less than one standard error above zero, and
AVAX Nested 15m is about 1.6 standard errors above zero. With 30 pairs screened, one or two results
this good are expected by luck alone (section 5).

How to read the verdicts. This is the 7 Dec rule, unchanged:

- **keep**: average R per trade at least +0.10, positive in at least 2 of the 3 yearly blocks,
  and at least 40 trades;
- **weak**: average R below +0.02 (negative, or too close to zero to matter after fees);
- **watch**: everything else.

## 2. Results per coin and strategy

Trades, win rate, net R, R per trade (± one standard error), net R per yearly block (trades in
brackets), worst drawdown, verdict. The yearly blocks run Nov 2023 to Oct 2024, Nov 2024 to
Oct 2025, and Nov 2025 to 25 Nov 2026.

| Coin | Strategy | Trades | Win | Net R | R/trade (±1 SE) | Nov23-Oct24 | Nov24-Oct25 | Nov25-Nov26 | Max DD | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| BNB | D-line 1h | 30 | 20% | -10.9 | -0.362 (±0.23) | -2.5 (12) | -4.0 (13) | -4.3 (5) | -10.9 | weak |
| BNB | Nested 1h | 61 | 48% | +5.2 | +0.085 (±0.16) | +4.1 (22) | +2.1 (23) | -1.1 (16) | -5.9 | watch |
| BNB | Nested 30m | 87 | 34% | -8.8 | -0.101 (±0.14) | -5.2 (30) | +4.9 (36) | -8.5 (21) | -14.6 | weak |
| BNB | Nested 15m (4h trend) | 89 | 37% | -8.9 | -0.100 (±0.13) | -3.4 (26) | -8.8 (40) | +3.3 (23) | -20.6 | weak |
| BNB | SFP 1h | 132 | 33% | -21.8 | -0.165 (±0.11) | +3.4 (46) | -18.3 (47) | -6.8 (39) | -30.7 | weak |
| DOGE | D-line 1h | 80 | 25% | -4.7 | -0.059 (±0.19) | +0.6 (31) | +7.7 (36) | -13.0 (13) | -13.0 | weak |
| DOGE | Nested 1h | 60 | 35% | -6.8 | -0.114 (±0.16) | +2.1 (20) | -5.4 (26) | -3.5 (14) | -13.3 | weak |
| DOGE | Nested 30m | 114 | 45% | +15.6 | +0.136 (±0.12) | -1.9 (39) | +19.3 (42) | -1.8 (33) | -10.1 | watch |
| DOGE | Nested 15m (4h trend) | 126 | 37% | -12.8 | -0.101 (±0.11) | -17.5 (39) | +1.4 (50) | +3.3 (37) | -21.2 | weak |
| DOGE | SFP 1h | 219 | 30% | -48.5 | -0.221 (±0.08) | -5.0 (64) | -29.6 (92) | -13.9 (63) | -51.7 | weak |
| LINK | D-line 1h | 73 | 33% | +13.8 | +0.189 (±0.21) | -4.6 (28) | +10.9 (29) | +7.6 (16) | -10.6 | **keep** |
| LINK | Nested 1h | 78 | 38% | -2.2 | -0.029 (±0.14) | -3.4 (24) | +3.5 (33) | -2.3 (21) | -9.8 | weak |
| LINK | Nested 30m | 120 | 40% | -0.9 | -0.007 (±0.11) | -1.4 (30) | +6.0 (56) | -5.5 (34) | -21.9 | weak |
| LINK | Nested 15m (4h trend) | 127 | 36% | -11.0 | -0.086 (±0.11) | -7.4 (37) | +3.8 (59) | -7.5 (31) | -18.2 | weak |
| LINK | SFP 1h | 231 | 31% | -54.4 | -0.235 (±0.08) | -17.3 (78) | -32.7 (101) | -4.4 (52) | -61.9 | weak |
| AVAX | D-line 1h | 90 | 22% | -23.1 | -0.256 (±0.15) | -16.3 (37) | -0.2 (35) | -6.6 (18) | -29.1 | weak |
| AVAX | Nested 1h | 69 | 35% | -7.5 | -0.108 (±0.15) | -5.4 (18) | -1.1 (30) | -1.0 (21) | -10.7 | weak |
| AVAX | Nested 30m | 135 | 36% | -17.1 | -0.127 (±0.10) | -12.4 (43) | +5.7 (56) | -10.5 (36) | -22.5 | weak |
| AVAX | Nested 15m (4h trend) | 146 | 45% | +25.4 | +0.174 (±0.11) | -4.2 (50) | +21.2 (65) | +8.4 (31) | -11.5 | **keep** |
| AVAX | SFP 1h | 254 | 34% | -24.4 | -0.096 (±0.09) | -21.6 (88) | +3.3 (93) | -6.1 (73) | -29.7 | weak |
| ADA | D-line 1h | 81 | 27% | +3.2 | +0.040 (±0.21) | -9.7 (26) | +16.3 (35) | -3.4 (20) | -12.6 | watch |
| ADA | Nested 1h | 78 | 44% | -0.2 | -0.002 (±0.14) | +0.5 (24) | +0.1 (33) | -0.8 (21) | -8.8 | weak |
| ADA | Nested 30m | 100 | 36% | -8.4 | -0.084 (±0.12) | -1.0 (26) | -7.3 (42) | -0.1 (32) | -14.7 | weak |
| ADA | Nested 15m (4h trend) | 115 | 39% | -1.6 | -0.014 (±0.12) | -4.9 (30) | -1.6 (63) | +4.9 (22) | -10.9 | weak |
| ADA | SFP 1h | 214 | 32% | -22.7 | -0.106 (±0.09) | +14.4 (68) | -28.1 (83) | -9.1 (63) | -40.5 | weak |
| SUI | D-line 1h | 111 | 28% | -3.7 | -0.034 (±0.16) | +4.9 (40) | -12.4 (43) | +3.8 (28) | -17.1 | weak |
| SUI | Nested 1h | 56 | 43% | -0.3 | -0.005 (±0.16) | +3.2 (19) | -1.8 (22) | -1.7 (15) | -7.7 | weak |
| SUI | Nested 30m | 135 | 39% | -8.3 | -0.062 (±0.11) | -5.5 (44) | +2.1 (51) | -4.9 (40) | -22.8 | weak |
| SUI | Nested 15m (4h trend) | 135 | 36% | -9.6 | -0.071 (±0.11) | -1.7 (51) | -0.9 (50) | -7.1 (34) | -11.9 | weak |
| SUI | SFP 1h | 172 | 38% | +3.6 | +0.021 (±0.11) | +3.3 (87) | +0.3 (85) | 0 trades | -17.1 | watch (see 5) |

The per-strategy tables printed by `solxrp_analyze.py`, with worst losing streaks, are in section 8.

## 3. Next to the coins already on the demo (cited, not recomputed)

Net R / R per trade (trades). BTC, ETH, ZEC, SOL and XRP are from section 6 of
`sol_xrp_backtest_2026-12-07.md`, made with the same scripts, window and filters. TAO and HYPE
come only from the Nested 1h table of `backtest_report_2026-11-26.md` (section 4, "chosen setting
by group"), as the sum of its "earlier" and "blind" columns. That report's chosen Nested 1h setting
uses the same filters and exits as here. The 7 Dec report showed that this sum reproduces its own BTC,
ETH and ZEC numbers exactly. TAO's history starts on 11 Apr 2024 and HYPE's on 30 May 2025, so they
cover less time. No like-for-like TAO or HYPE numbers exist for the other four rows: the 26 Nov
D-line pick used a retest entry, not the live market entry. The verdict words for the existing coins
are the 7 Dec rule applied to the cited numbers. The 7 Dec report only gave verdicts for SOL and
XRP.

| Strategy | BTC | ETH | ZEC | SOL | XRP | TAO | HYPE |
|---|---|---|---|---|---|---|---|
| D-line 1h | +0.8 / +0.03 (25) watch | +27.1 / +0.51 (53) keep | +13.9 / +0.13 (107) keep | -9.3 / -0.10 (90) weak | -2.4 / -0.03 (74) weak | n/a | n/a |
| Nested 1h | +3.6 / +0.08 (43) watch | 0.0 / 0.00 (53) weak | +11.7 / +0.17 (69) keep | +4.6 / +0.07 (69) watch | +2.7 / +0.06 (46) watch | +22.6 / +0.31 (73) keep* | +7.5 / +0.21 (35) watch (under 40 trades) |
| Nested 30m | +1.5 / +0.02 (69) watch | -1.7 / -0.02 (80) weak | -2.8 / -0.02 (133) weak | -13.9 / -0.10 (135) weak | -8.8 / -0.11 (80) weak | n/a | n/a |
| Nested 15m (4h trend) | +1.2 / +0.02 (62) watch | -13.5 / -0.15 (88) weak | +19.3 / +0.16 (124) keep | -11.9 / -0.10 (124) weak | +4.3 / +0.04 (102) watch | n/a | n/a |
| SFP 1h | +15.5 / +0.14 (108) keep | -13.3 / -0.09 (156) weak | -18.4 / -0.07 (271) weak | +0.2 / +0.00 (224) weak | -14.4 / -0.08 (190) weak | n/a | n/a |

\* TAO is positive in both of the 26 Nov periods (+14.7R on 42 trades, then +7.9R on 31). It is not
split into the three yearly blocks used here.

Read side by side:

- **LINK D-line (+0.19R per trade)** sits between ZEC (+0.13) and ETH (+0.51). It is the only
  candidate where D-line looks like the older coins that make money on it. AVAX D-line
  (-0.26R per trade, 18 losses in a row at worst) and BNB D-line are the worst D-line rows of any
  coin run through these scripts.
- **AVAX Nested 15m (+0.17R per trade)** is about the same as ZEC (+0.16), the only older coin where
  15m works. On the other nine coins it makes at most +0.04R per trade (XRP).
- **Nested 1h**, which is "watch" on most older coins, does not carry over. Only BNB is positive
  (+0.09). The other five candidates are at zero or below.
- **SFP 1h** does worse per trade on five of the six candidates than on any older coin. Only BTC
  has made clear money on it.

## 4. Recommendation

Worth adding, on the demo and watched closely, only as single coin and strategy pairs:

1. **LINK with D-line 1h only.** "keep", +13.8R on 73 trades, last two years positive (+10.9R,
   +7.6R).
2. **AVAX with Nested 15m (4h trend) only.** "keep", +25.4R on 146 trades, last two years positive
   (+21.2R, +8.4R), drawdown 11.5R.

Optional, if the owner wants more sample: **BNB Nested 1h** ("watch", +5.2R on 61 trades, similar
to SOL, XRP and BTC Nested 1h). DOGE Nested 30m is also "watch", but one year made +19.3R and the
other two lost. Nested 30m was flat or negative on every other coin. I would not add it.

Not worth adding:

- SFP 1h on any candidate.
- SUI on any strategy: nothing is positive except one SFP trade that never closed.
- Every other pair in the table marked "weak".
- **Any candidate with all strategies switched on.** Every coin lost in total, mostly from SFP.
  Without SFP: BNB -23.4R, DOGE -8.7R, LINK -0.3R, AVAX -22.3R, ADA -7.0R, SUI -21.9R. If the bot can
  only switch a coin on for every strategy at once, none of the six is worth adding on this history.
  These sums ignore the live "one position per coin across strategies" rule, so they are rough.

The decision stays with the owner. These are verdicts about history.

## 5. Caveats, said plainly

- **This is a screen, not a test.** All three years were used to pick these winners, and no locked
  holdout was kept back. The 2 Dec check on unseen 2020-2023 data found that Nested on 15m and 30m
  did not repeat on BTC, ETH and ZEC (`nested_fresh_check_2026-12-02.md`). A "keep" here is a reason
  to watch, not proof of an edge.
- **Thirty pairs were screened.** At these sample sizes, one standard error is 0.08R to 0.23R per
  trade. If none of the 30 pairs had any edge, luck alone would still put about one or two of them
  at 1.6 standard errors above zero. AVAX Nested 15m is at about 1.6, and LINK D-line at about 0.9.
- **Wide ranges.** LINK D-line: +0.19 ± 0.21R per trade, so the 95% range is roughly -0.22 to +0.60.
  AVAX Nested 15m: +0.17 ± 0.11, roughly -0.04 to +0.39. Both ranges include zero.
- **Years flip.** Both "keep" pairs lost in the first year. AVAX Nested 15m made 21.2R of its 25.4R
  in one year. DOGE Nested 30m and ADA D-line each depend on one good year.
- **Small samples.** BNB D-line has only 30 trades. BNB moves less than the other coins, so the
  1.5% minimum stop removes most of its D-line signals: 38 of 115 that could be simulated passed.
- **Very long trades.** With these exits the remaining position only starts to trail once every
  target is filled, and the stop does not move after TP1. A trade whose TP2 or TP3 sits far away
  can stay open for weeks. The 7 Dec runs had the same behaviour (BTC SFP held one trade 140 days).
  Here:
  - **SUI SFP:** a short entered on 16 Oct 2025 aimed TP2 at the 10 Oct crash low. Price never got
    there and never got back to the stop, so the trade was still open at the end of the data (405
    days, +8.3R at the last close). Under the one-position rule it also blocked every later SUI SFP
    signal, which is why the last year shows 0 trades. Without that trade, SUI SFP is -23.6R on 242
    trades (-0.10R per trade; -18.1R in the last year), which is clearly weak.
  - **LINK D-line** has one 113-day trade worth +3.9R. Without it, LINK is +9.9R on 72 trades
    (+0.14R per trade), still above the "keep" line.
  - **DOGE D-line** has one 114-day trade worth +6.6R. Without it, DOGE D-line is -11.3R.
- **The same simulator gaps as on 7 Dec** (section 3 of that report): Nested TP2/TP3 look back
  120 higher-chart candles where live looks back about 64; SFP is run with the stepped ladder; one
  position per coin is applied inside each strategy and chart only; small legs are not merged;
  entry is the next candle's open; no slippage or funding; Binance prices stand in for BloFin.
- **Different markets.** Over the window, BNB went from 226 to 554 and SUI from 0.44 to 0.67.
  DOGE, LINK, AVAX and ADA fell: DOGE 0.068 to 0.056, LINK 11.4 to 9.1, AVAX 11.3 to 6.6, ADA 0.29
  to 0.15. The results mix trend and strategy.

## 6. What was run

**Data.** Binance USD-M perpetual candles from `data.binance.vision`: 15m, 30m, 1h, 2h, 4h, 1d,
1-minute candles and funding rates for the six coins, 1 Nov 2023 to 25 Nov 2026. This is the same
window as the 7 Dec and 26 Nov reports. **Every candidate has the full window.** All six have the November 2023 archives, so no coin is
short of early years. No monthly or daily archive was missing,
and no 1-minute candle is missing for any coin. Raw data stayed in a scratch folder outside the repo.

**Signals, filters, exits, years.** Identical to the 7 Dec report, sections 2 and 3: the bot's own
detectors (`detect_dline_live` on yearly chunks, `detect_nested` on a rolling 256-candle window,
`detect_sfp` with a 0.3% minimum sweep). Market entry at the next candle's open. Live pre-trade
checks. D-line 1h with stop at least 1.5% away and the detector's ladder. Nested at stage N2 or
later with TP1 0.75R and the stepped ladder, and on 15m only with the 4h trend. SFP 1h with the
same ladder. No break-even after TP1, and a 5-candle runner trail. One position per coin within
each strategy and chart. Stop first inside the same minute. Fees 0.06% on the market entry and
every exit.

**Script changes** (research/ only): `solxrp_signals.py` and `solxrp_simulate.py` now know the
Binance price ticks of the six candidates: BNB 0.01, DOGE 0.00001, LINK 0.001, AVAX 0.001,
ADA 0.0001, SUI 0.0001. These match the decimals in the downloaded candles. Nothing else changed,
so the SOL/XRP outputs stay reproducible. As a check, the verdict table built from the 7 Dec data
folder reproduces every SOL and XRP number of the 7 Dec report.

## 7. How to reproduce

```bash
B=/path/outside/the/repo/bt-data-coins     # klines/ klines1m/ funding/ kl_A/ kl_B/ kl_C/ out/
C=BNBUSDT,DOGEUSDT,LINKUSDT,AVAXUSDT,ADAUSDT,SUIUSDT
python3 research/backtests/download_klines.py $B/klines $C 15m,30m,1h,2h,4h,1d 2023-11 2026-11-25
python3 research/backtests/download_klines.py $B/klines1m $C 1m 2023-11 2026-11-25
python3 research/backtests/download_klines.py $B/funding $C funding 2023-11 2026-10-31
# D-line yearly folders (1h and 4h files only, links into klines/):
#   kl_A months 2023-11..2024-11, kl_B 2024-10..2025-11, kl_C 2025-10 on (with the Nov 2026 daily files)
cd backend   # backend venv, PYTHONPATH=src; per coin S:
python ../research/backtests/solxrp_signals.py dline $B/kl_A $B/out/dline_${S}_A.json $S 1h   # and B, C
python ../research/backtests/solxrp_signals.py nested $B/klines $B/klines1m $B/out/sn_nested_${S}_all.json $S 15m,30m,1h
SFP_MIN_SWEEP=0.003 python ../research/backtests/solxrp_signals.py sfp $B/klines $B/klines1m $B/out/sn_sfp_${S}.json $S 1h
cd ..
python3 -I research/backtests/solxrp_simulate.py $B $S
python3 -I research/backtests/solxrp_analyze.py $B $C > tables.md
```

## 8. Tables from `solxrp_analyze.py`

### D-line 1h

| Coin | Trades | Win rate | Avg R (± 1 std error) | Total R | Max drawdown (R) | Worst losing streak |
|---|---|---|---|---|---|---|
| BNB | 30 | 20% | -0.362 (±0.23) | -10.9 | -10.9 | 8 |
| DOGE | 80 | 25% | -0.059 (±0.19) | -4.7 | -13.0 | 13 |
| LINK | 73 | 33% | +0.189 (±0.21) | +13.8 | -10.6 | 7 |
| AVAX | 90 | 22% | -0.256 (±0.15) | -23.1 | -29.1 | 18 |
| ADA | 81 | 27% | +0.040 (±0.21) | +3.2 | -12.6 | 9 |
| SUI | 111 | 28% | -0.034 (±0.16) | -3.7 | -17.1 | 11 |

### Nested 1h

| Coin | Trades | Win rate | Avg R (± 1 std error) | Total R | Max drawdown (R) | Worst losing streak |
|---|---|---|---|---|---|---|
| BNB | 61 | 48% | +0.085 (±0.16) | +5.2 | -5.9 | 5 |
| DOGE | 60 | 35% | -0.114 (±0.16) | -6.8 | -13.3 | 7 |
| LINK | 78 | 38% | -0.029 (±0.14) | -2.2 | -9.8 | 9 |
| AVAX | 69 | 35% | -0.108 (±0.15) | -7.5 | -10.7 | 9 |
| ADA | 78 | 44% | -0.002 (±0.14) | -0.2 | -8.8 | 7 |
| SUI | 56 | 43% | -0.005 (±0.16) | -0.3 | -7.7 | 7 |

### Nested 30m

| Coin | Trades | Win rate | Avg R (± 1 std error) | Total R | Max drawdown (R) | Worst losing streak |
|---|---|---|---|---|---|---|
| BNB | 87 | 34% | -0.101 (±0.14) | -8.8 | -14.6 | 7 |
| DOGE | 114 | 45% | +0.136 (±0.12) | +15.6 | -10.1 | 7 |
| LINK | 120 | 40% | -0.007 (±0.11) | -0.9 | -21.9 | 6 |
| AVAX | 135 | 36% | -0.127 (±0.10) | -17.1 | -22.5 | 7 |
| ADA | 100 | 36% | -0.084 (±0.12) | -8.4 | -14.7 | 9 |
| SUI | 135 | 39% | -0.062 (±0.11) | -8.3 | -22.8 | 8 |

### Nested 15m (4h trend)

| Coin | Trades | Win rate | Avg R (± 1 std error) | Total R | Max drawdown (R) | Worst losing streak |
|---|---|---|---|---|---|---|
| BNB | 89 | 37% | -0.100 (±0.13) | -8.9 | -20.6 | 9 |
| DOGE | 126 | 37% | -0.101 (±0.11) | -12.8 | -21.2 | 9 |
| LINK | 127 | 36% | -0.086 (±0.11) | -11.0 | -18.2 | 11 |
| AVAX | 146 | 45% | +0.174 (±0.11) | +25.4 | -11.5 | 7 |
| ADA | 115 | 39% | -0.014 (±0.12) | -1.6 | -10.9 | 5 |
| SUI | 135 | 36% | -0.071 (±0.11) | -9.6 | -11.9 | 8 |

### SFP 1h

| Coin | Trades | Win rate | Avg R (± 1 std error) | Total R | Max drawdown (R) | Worst losing streak |
|---|---|---|---|---|---|---|
| BNB | 132 | 33% | -0.165 (±0.11) | -21.8 | -30.7 | 10 |
| DOGE | 219 | 30% | -0.221 (±0.08) | -48.5 | -51.7 | 22 |
| LINK | 231 | 31% | -0.235 (±0.08) | -54.4 | -61.9 | 14 |
| AVAX | 254 | 34% | -0.096 (±0.09) | -24.4 | -29.7 | 15 |
| ADA | 214 | 32% | -0.106 (±0.09) | -22.7 | -40.5 | 16 |
| SUI | 172 | 38% | +0.021 (±0.11) | +3.6 | -17.1 | 7 |

The per-year splits of these tables are the yearly columns of section 2.

History, not a promise: these are replays of past prices with a simulator that is simpler than the
live bot. They say how the rules would have behaved, not how they will behave.

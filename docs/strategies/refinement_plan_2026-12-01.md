---
title: "AlphaTrade: strategy refinement plan for 1 December 2026"
subtitle: "D-line, Nested and SFP: what they do, where they lose, what to test next"
date: "30 November 2026 (written overnight, for the 1 December session)"
---

# 0. How this was made, and what it is not

- **Research and writing only.** No production code was changed. No order, deploy, Render, BloFin, Telegram or staging call was made. No secret was read.
- **No backtest was run.** The repo holds the scripts but not the signal files they produce. A rerun needs three years of 1-minute data for five coins plus hours of detector time. So every number below comes from the committed reports (26 Nov three-year report, SFP rounds 1 to 3, the strategy spec) and from reading the live code.
- **Render settings were not read.** Where I say what is live, it comes from the code defaults, `render.yaml` (keys only, no values), and `docs/current_status.md` (30 Nov). Check the real values before you act on section 6.
- **Evidence is weak.** Almost every edge in the reports is between zero and +0.3R per trade, with standard errors of 0.1R to 0.3R. I say so where it matters.

# 1. Read this first: the "blind year" is no longer blind

The rule for this task says to tune on the train years and judge once on the blind year. That is still the right habit. But the blind year (Nov 2025 to Nov 2026) has been looked at many times:

- The 26 Nov report prints blind-year numbers for every scenario, and says those tables "explain, not choose".
- SFP rounds 1 to 3 used it as a seen period.
- The 30 Nov Nested 15m research dropped BTC and HYPE and added the 4h-trend filter **after** seeing that the blind year was negative on every coin. The 4h-trend effect on 1h was also "noticed after the fact" (report section 4).

So a result on the blind year can no longer confirm a choice. It can only describe it. For the next round I propose a different fair test (section 2).

**Two numbers to reconcile before anyone relies on them**

1. The 30 Nov note says Nested 15m made "−39.7R" over three years. In the 26 Nov report, −39.7R (313 trades) is the **blind-year-only** figure for Nested 15m. The first two years were +1.0R (474 trades), so three years is about −38.7R. Please check which is meant.
2. The "+11.9R over three years" for ETH, ZEC and TAO with the 4h trend is not in the repo. No script or output for the 30 Nov research is committed. I cannot check the trade count, the standard error or how many variants were tried. It also uses two choices (coins and trend) made after seeing the blind year, so treat it as a lead, not a result.

# 2. The test protocol for every idea below

1. **Write the idea down first.** One rule, fixed numbers, in a short note committed before any run. At most 5 variants per strategy, and every variant is reported.
2. **Tune only on entries from 1 Nov 2023 to 31 Oct 2025** ("train").
3. **Fresh check: 2020-01 to 2023-10, BTC, ETH and ZEC.** Binance USD-M data exists from Dec 2019 (BTC, ETH) and Feb 2020 (ZEC). As far as the repo shows, only SFP round 3 used it (and only for one SFP filter). Nested and D-line have never seen it. It is the only honest out-of-sample period left for them. TAO and HYPE have no data there.
4. **Blind year: describe, do not gate.** Report it, but do not accept or reject on it.
5. **Pass rule (set before running).** The change must (a) have the same sign in both train years, (b) have the same sign on the fresh check, (c) improve R per trade by at least +0.10R against the unchanged version with the 95% range above zero, or clearly cut drawdown at equal R, and (d) leave at least 100 trades. Fail any one and the idea stays off.
6. **Live demo is the last gate.** Section 9 lists how many trades each idea needs.
7. **Model costs honestly.** Add 2 to 5 bps of slippage per side on market orders and stops. The 26 Nov report estimates 2 bps costs about 0.03R per trade, which is as big as some edges here. Report the Nov 2023 to Oct 2025 numbers with and without it.
8. **Compare like with like.** In the 26 Nov report, TP1 at 0.75R, 1R and 1.5R give different **trade counts** for Nested (148, 232, 330). The live reward-to-risk check refuses different trades at each TP1. So "TP1 0.75R beats 1R" mixes an exit change with a trade-selection change. Hold the trade set fixed when comparing exits.

# 3. D-line

## 3.1 What it does

It looks for a descending (for longs) or ascending (for shorts) trendline through at least two earlier swing points. When a candle closes through the line, in the direction of the bigger trend (1h checks 4h), it enters. The stop sits just beyond the structure low or high between the line's start and the breakout. A stepped exit follows: 15% at TP1 (halfway to the structure), 50% at the structure level, 20% at the higher-timeframe swing, and a 15% runner on a 5-candle trail. Live, it enters at market on the 1h chart and skips a trade whose stop is under the configured minimum (1.5% per the 30 Nov status).

## 3.2 Backtest results

| Setting | Train: trades, net, per trade | Blind year (seen): trades, net, per trade |
|---|---|---|
| Old live (30m + 1h, stop ≥ 1%, market) | 610, −29.1R, −0.048R | 452, −16.8R, −0.037R |
| 1h, stop ≥ 1.5%, **retest limit entry** (the "chosen") | 127, +40.3R, +0.317R | 90, +3.7R, +0.041R |
| Same, **market entry at the breakout** | 190, +38.5R, +0.203R | 141, −6.8R, −0.048R |

Per year for the chosen setting: +0.43 ± 0.33R, +0.25 ± 0.21R, then +0.04 ± 0.20R in the blind year. The trend is down, and the last year is indistinguishable from zero.

## 3.3 Where it loses

| Cut | What the reports show | How much to trust it |
|---|---|---|
| Timeframe | 1h positive in both periods. 15m negative in both. 30m −27R on train. | Fairly good. This is the one repeated finding. |
| Coin | ETH carries it (+17R train, +11R blind). BTC (−2.9R, −0.6R) and HYPE (−4.5R, −5.3R) lose in both. ZEC and TAO fade to flat in the blind year. | Weak. BTC has 16 trades and HYPE 34 in all. |
| Direction | Shorts +23.5R on train, −11.6R blind. Longs +16.8R then +15.3R. | Flipped. Do not filter on it. |
| Market regime (30-day move) | Rising +37.5R on train, −1.8R blind. Falling −8.4R then +13.1R. Sideways +4.1R then −7.6R. | Flipped. Do not filter on it. |
| 4h trend | With: +15.1R, +2.3R. Against: +20.3R, +1.4R. | No signal. |
| Stop distance (1-year study, all timeframes) | Under 0.5%: −0.41R per trade. 0.5 to 1%: −0.08R. 1 to 2%: +0.06R. Over 2%: −0.05R. | Fees explain the first two. A sweet spot at 1 to 2% is one year of data. |
| Exit type | Retest beats market on both periods but with a third fewer trades. Break-even on cost about 0.07R per trade on train and 0.03R in the blind year. TP1 level and trail length: no difference. | Entry type is the only exit-side lever with a repeated sign. |
| Hour of day, volatility | **No report cuts the data this way.** | Unknown. A cheap train-only breakdown is in the plan. |

## 3.4 Refinement ideas, ranked

**D1. Make the live entry match the backtest (retest limit at the line).** Highest value and strongest evidence, but it is engineering, not tuning.

- *Why:* the chosen setting depends on the retest entry, and live refuses it (`dline_retest_entry_unsupported_on_demo`, `governed_blofin_demo.py`). The market-entry version made −6.8R on the blind year. The live D-line is therefore running the weaker of the two.
- *Caution:* retest entries get a lower fee (0.02% vs 0.06%, about 0.03R at a 1.5% stop) and skip about a third of signals. Your brief notes that limit orders fill more often on the losers. The simulation fills a limit only when price trades through it, which is the right rule, but it must be checked with a non-fill and partial-fill log.
- *Test:* re-run with limit validity of 3, 6 and 12 candles (pick on train), taker-style slippage when the limit fills on a gap, and a "price ran away without filling" count. Compare to market entry on the same signals.
- *Live proof:* needs a resting-limit path on BloFin demo. That touches a single-owner hot file (BloFin client and safety), so it needs its own PR and Sofien's OK. Until it exists, a **shadow log** (record every signal, its would-be limit, whether it would fill, and the simulated outcome, as the SFP spotter does) gives the same evidence without orders. About 50 filled retests are needed, which is 7 months at 7 trades a month. The shadow log can also run on 30m and 15m at no cost.

**D2. Coin scope: drop BTC and HYPE from D-line, or reduce their risk.**

- *Why:* both lost in both periods. But BTC has 16 trades, and HYPE has 34 trades from 18 months of history. This is a small-number story.
- *Test:* leave-one-coin-out on train, then the fresh 2020–2023 set for BTC (about 3.7 years, the best test this idea can get). HYPE cannot be tested outside its own history. If BTC is not negative on the fresh set, keep it.
- *Live proof:* 30 BTC trades would be needed. BTC made 16 D-line trades in three years (about one every two months), so 30 would take years. So decide on the fresh data, not on demo.

**D3. Express the minimum stop in ATR, not percent.**

- *Why:* 1% vs 1.5% cannot be separated by the evidence (train favours 1.5%, blind favours 1%). A fixed percent means different things on BTC and TAO. A stop of 1.5 to 3 ATR14 on the trigger chart might hold across coins.
- *Test:* on train, compare stop buckets in R per trade and by coin using ATR multiples, three buckets only. Check the fresh set.
- *Live proof:* the stop distribution of every live trade and every refused signal.

**D4. Train-only breakdown by hour of day and ATR percentile (exploratory).**

- *Why:* nothing is known. Prior is low. Do it only to decide whether any rule is worth pre-registering.
- *Test:* two cuts only (hour block of 8h UTC, ATR percentile tercile). A cut is promoted only if it passes the section 2 rule.

**Not recommended:** direction or regime filters (flipped), moving TP1 or the trail (no difference), TP2/TP3 placement (flips), break-even on (it costs; turn it off, per the report).

# 4. Nested Continuation

## 4.1 What it does

A trend makes an impulse, pulls back, then breaks the impulse extreme again. Each continuation is a stage: N1, N2, N3, N4+. The bot enters at market on a close beyond the impulse extreme. The stop is the pullback extreme. Live trades N2 and later only, with stepped exits (TP1, TP2 at the measured move or first higher-timeframe swing, TP3, runner) and 1% risk.

## 4.2 Backtest results, by timeframe (N2+, one change at a time from the chosen 1h setting)

| Chart | Train: trades, net, per trade | Blind year (seen) | Live now? |
|---|---|---|---|
| 1h | 148, +13.0R, +0.088R | 125, +32.5R, +0.260R | Yes, all 5 coins |
| 30m | 291, −10.5R, −0.036R | 206, −0.2R, −0.001R | **Yes, all 5 coins** |
| 15m | 474, +1.0R, +0.002R | 313, −39.7R, −0.127R | **Yes, ETH, ZEC, TAO, with the new 4h-trend option** |
| 4h | 56, −14.5R, −0.259R | 38, −9.9R, −0.261R | No |

Per year on 1h: +0.17 ± 0.18R, +0.02 ± 0.14R, then +0.26 ± 0.11R. The report puts the blind-year result at about 2.3 standard errors above zero and says to expect something between +0.09R and +0.26R per trade.

**The 26 Nov report recommended 1h only and dropping 15m and 30m. Live now runs all three.** That is a decision of the 30 Nov session, not an error, but the report's evidence does not support 30m. Section 6 lists it.

## 4.3 Where it loses

| Cut | What the reports show | How much to trust it |
|---|---|---|
| Timeframe | 1h is the only chart positive in both periods. 30m is flat. 15m is flat then −40R. 4h loses in both. | Fairly good for 1h and 4h. |
| Stage (1h) | N1 −64R on train. N2 +2.7R then +33.4R. N3 +9.1R then −2.2R (17 and 18 trades). | N1 loses everywhere. N3 is too thin to judge. |
| Coin (1h) | ZEC −3.9R train, +15.7R blind. TAO +14.7R, +7.9R. BTC and ETH about flat. HYPE +2.4R, +5.1R. | Only TAO is steady. Nothing here is solid. |
| 4h trend (1h) | With the trend: +25.3R, +23.9R. Against: −12.2R, +8.6R. | **One-period signal.** Against the trend is bad on train and fine on blind. Found after the fact. |
| Market regime | Rising −8.2R then +9.2R. Sideways +17.5R, +11.1R. Falling +0.6R, +12.2R. | Sideways is positive twice. Rising flipped. |
| Direction | Long +3.6R, +16.0R. Short +9.4R, +16.4R. | Fine both ways. |
| Exit type | Break-even costs about 0.12R per trade in both periods. TP2 at the measured move: +4.3R train, +58.9R blind. TP1 and trail choices: no clear difference. | BE off is repeated. TP2 placement flips. |
| 15m by coin, with and without the 4h filter | In the 30 Nov note only. Not in the repo. | Cannot check. |
| Hour of day, volatility | **No report cuts the data this way.** | Unknown. |

## 4.4 Refinement ideas, ranked

**N1. Decide whether 15m and 30m stay on, using data the choice never saw.** This is a "remove" idea. It has the best evidence.

- *Why:* on train, 15m and 30m made +1.0R and −10.5R over 765 trades. That is nothing, before any slippage. The 26 Nov report says to drop both. The 4h-trend filter was built in part to rescue 15m.
- *Test:* run 15m and 30m on the **fresh 2020–2023 set** (BTC, ETH, ZEC), with and without the 4h-trend filter, with 3 and 5 bps of slippage. The 4h rule is the exact one the code uses: last closed 4h close vs EMA-50 of 4h closes. Fix it, do not tune the EMA length. Report the coin list as "all coins" and "ETH, ZEC only" (TAO has no fresh data).
- *Live proof:* 15m on ETH, ZEC and TAO: the live 15m trade rate is not in the repo; measure it first, then divide. Compare live R per trade to the simulated figure for the same signals, and look at the slippage gap.
- *Decision rule:* if 15m and 30m do not beat zero by 0.10R with the section 2 rule, switch them off. The cost of being wrong is small (flat expectancy at best); the cost of keeping them is slippage and fees.

**N2. The 4h-trend filter on 1h (and 30m).**

- *Why:* on 1h train, against-the-trend trades were 39 trades and −12.2R. The blind year showed no difference (+8.6R vs +23.9R). One period carries it.
- *Test:* the one pre-stated rule on train (both years separately), then the fresh set. Report trades kept, R per trade kept vs removed, and the standard error of the difference. If the difference is under one standard error, leave it off.
- *Live proof:* log the verdict of the filter on every live setup (the skip code `nested_against_4h_trend` already exists), then compare the simulated outcome of skipped setups to taken ones. About 40 skipped setups are needed for a rough read.

**N3. Test a minimum target distance directly, instead of through TP1.**

- *Why:* TP1 at 0.75R admits 148 trades and TP1 at 1R admits 232. The reward-to-risk check is acting as a filter, and the filtered set did better in both periods. If that is real, a plain "TP2 at least X R" rule is cleaner than a TP1 side effect.
- *Test:* on train only, three values of X (for example 1.5R, 2R, 3R) on the full N2+ set with TP1 fixed. Check the fresh set.
- *Live proof:* the planned R of every live setup is already stored; compare outcome by planned-R tercile.

**N4. Pullback depth and impulse size as quality measures (exploratory).**

- *Why:* nothing in the reports looks at the geometry of winners vs losers. The stop is the pullback extreme, so a deep pullback is a wide stop and a small R per move.
- *Test:* two measures only (pullback depth as a share of the impulse; impulse size in ATR), terciles, train only. Promote one if it passes the section 2 rule.

**N5. Per-coin risk weighting.** Lowest priority. TAO is the only steady coin, but this is a four-coin story with tiny samples. Do not do this until N1 to N3 are settled.

**Not recommended:** N1 stage, break-even on, 4h chart, TP2 placement tuning, regime or direction filters (flipped).

# 5. SFP

## 5.1 What it does

Price sweeps a level (a swing high or low, equal highs or lows, or the range of the last 6 candles), goes 0.3% to 5% beyond it, closes back inside, and a confirmation candle follows. The bot then trades the reversal: stop beyond the sweep wick plus a buffer (the larger of 0.1% and half an ATR), one target at the nearest opposite level. The forward test runs on the 1h chart at 0.25% risk since 28 Nov. It stops itself at −8R, or if the total is negative after 50 trades, or at 100 trades. The SFP spotter also sends every confirmed setup to Telegram for a Take or Skip, and records a simulated outcome for each, taken or skipped.

Note that on 1h the "last 6 candles" level is a 6-hour range. The spec describes the 15m version (1.5 hours). Behaviour on 1h was not studied under the same live exits.

## 5.2 Backtest results

| Test | Train | Blind year (seen) |
|---|---|---|
| Live-style 15m SFP, single target (26 Nov, five coins) | 100 trades, −30.2R, −0.302R | 89 trades, +11.4R, +0.128R |
| Bot SFP, 570 settings, best "least bad" (4h, stepped exits) | 251 trades, −1.4R | 144 trades, +5.7R |
| Bot SFP on 1h only, stepped exits (the least-bad settings) | 769 trades, −85.8R, −0.112R | 467 trades, −10.8R, −0.023R |
| Previous 4h/8h/daily/weekly level SFP, spec design, all 15 combinations | All lost, −0.08R to −0.31R | All lost, −0.13R to −0.49R |
| Best in-sample "levels" design, all coins | 120 trades, +30.6R | 89 trades, −45.8R |
| Round 1 V05 on BTC (1h, daily and weekly levels, confluence, retest, wide stop) | 121 trades, +0.29R | 53 trades, −0.18R |
| V05 on **2020–2023 BTC** (round 3, fresh) | 169 trades, **−0.14R** (t −1.17) | |
| Round 3 anchored-VWAP filter on V05 | Removes about 89% of signals, no effect against noise | |

None of 570 bot-SFP settings was profitable on train with 50 or more trades. V05's +0.29R is a selection effect: it did not hold on 2020–2023 or the blind year.

**Which of these is the live configuration?** None exactly. Live is 1h, 6-candle levels, single target, 0.25% risk. The closest rows are the 1h-only line (−0.11R then −0.02R, with stepped exits) and the 15m live line. Neither supports it.

## 5.3 Where it loses

From round 1 (BTC, HTF default, 177 losses): the level broke for real 45%; reached +1R and came back 32%; stop hunted then reversed 14%; chop 10%; fees 0%. Round 2 fixed the "came back" group with a bigger TP1 and break-even, and BTC got worse (−0.18R to −0.23R per trade against round 1's exit). Round 3 found the "level broke" share did not fall with a trend filter.

By coin and timeframe: BTC lost on all 15 level combinations on train and 14 of 15 in the blind year. 1h and 4h charts lose less than 15m and 30m (mean −0.11R/−0.06R vs −0.14R/−0.07R on train). Hour of day and volatility are not cut anywhere. Weekly levels were the worst in the blind year (−0.19R to −0.49R).

Also from round 1: on BTC, 97% of the live detector's signals were refused by the reward-to-risk check because the nearest opposite level is closer than the stop. **Expect the live forward test to trade rarely.** Check how many 1h setups were confirmed against how many were traded since 28 Nov.

## 5.4 Refinement ideas, ranked

All evidence so far says there is no tradeable SFP. The aim is to learn cheaply and not to tune.

**S1. Turn Sofien's Take and Skip ratings into a test. Strongest idea, because it uses information the backtests lack.**

- *Why:* every confirmed setup gets a Take or Skip, a reason list and a note (`sfp_spotter_decisions`), plus a simulated outcome (stop, target, timed out, no fill, MFE and MAE) whether or not it was taken. If his Takes beat his Skips on simulated R, there is a discretionary edge to write down. If they do not, SFP has no known edge.
- *Test:* after about 60 rated setups, compare mean simulated R of Take vs Skip with a standard error. Group Skip reasons into 4 or 5 buckets. Then write the best Skip reason as a rule, and check it on the 2020–2023 BTC data before any demo use.
- *Caveat:* the simulated outcome uses a single target and a 3-candle fill window, a simpler model than the research one.

**S2. Do not touch the forward test while it runs.** It is capped at −8R (2% of the account at 0.25% risk). Changing settings restarts the evidence. Review at 25 and 50 trades against the rules already written.

**S3. Measure the forward test's trade rate.** If it makes fewer than 8 trades a month, 100 trades take a year. Then lower the bar for what is logged (shadow-log refused setups with simulated outcomes) so evidence grows faster than trades.

**S4. A fresh data set for BTC SFP.** Spot BTC history from 2015 to 2019 (Bitstamp, Coinbase) is out of time for every round so far. It is spot, with other fees and a thinner market, so it is a sanity check and not proof. I did not check that the data is reachable.

**S5. Untested ideas with a low prior:** session-based sweeps (Asia high swept in London), sweeps of the weekly open or previous-week close, and a minimum wick-to-body ratio on the sweep candle. Round 1's volume filter did nothing. Try these only if S1 shows what Sofien actually skips on.

**Not recommended:** more levels, anchored VWAP variants, exit tuning (rounds 1 to 3 covered these).

# 6. Places where live code differs from what was backtested

I checked the code defaults and `docs/current_status.md`. **I did not read the Render values.** Items marked "verify" depend on them.

| # | Live | Backtest | Impact | Action |
|---|---|---|---|---|
| 1 | **D-line enters at market** (retest is refused on demo) | The chosen setting used a retest limit at the line. Market entry on the same setting: blind −6.8R | High. The live version is the weaker one | D1 |
| 2 | **Nested runs 30m (5 coins) and 15m (ETH, ZEC, TAO)** | The report recommends 1h only | Medium. 30m flat, 15m −40R blind. Adds slippage the backtest does not model | N1 |
| 3 | **15m coin list (ETH, ZEC, TAO) and 4h filter** came from the 30 Nov research after seeing the blind year, and that research is not in the repo | None | Medium. Overfit risk and unverifiable | Section 1, N1 |
| 4 | **Break-even after TP1:** code default `GOVERNED_DEMO_LADDER_BREAKEVEN=true` | Chosen setting: off, in all three strategies | Medium (about 0.07 to 0.12R per trade). Verify the staging value; the 27 Nov status says Nested had it off | Verify |
| 5 | **TP1:** code default 1R | Chosen setting for Nested: 0.75R. D-line: halfway to the structure | Medium, and it changes the trades that pass the reward check (section 2, item 8). Verify | Verify |
| 6 | **Nested TP2/TP3:** code default `measured_move` | Chosen: `first_level` (first of measured move and the 4x higher-timeframe swing) | Medium. Blind year favoured measured move (+59R vs +31R), train favoured first-level (+11.8R vs +4.3R). Neither is proven. Verify | Verify |
| 7 | **D-line minimum stop:** code default 1%, status says 1.5% | 1.5% chosen on train; 1% best on blind; indistinguishable | Low | D3 |
| 8 | **SFP is on 1h with single-target exits**, 6-candle levels | The studies covered 15m for live-style SFP, and 1h only with stepped exits. HTF-level designs lost | Medium. The live version is not what any report tested. Risk is capped (0.25%, −8R stop) | S2 |
| 9 | **Slippage and spread** | Not modelled (about 0.03R per 2 bps); Binance prices stand in for BloFin | Low to medium, higher on 15m and 30m | Section 2 |
| 10 | **Funding** | Estimated only | Low | None |
| 11 | **One position per coin across strategies** | Modelled (first signal wins) | None, matches | None |
| 12 | **The 4h trend** is read from the last 150 4h bars, EMA seeded with the first close. The backtest runs it over the full series | Same formula | Seed difference about 0.25%. Matches in practice. Confirmed identical definition in `nested_htf_trend.py` and `bt3y_common.context()` | None |
| 13 | **Nested signal window:** live passes the bar bundle (the name is `bars_15m`) to `detect_nested` | Backtest used a rolling 256-bar window on the trigger chart | I did not confirm the live bar count and window per timeframe. A different window can change which stage a setup counts as | Check once |

Items 1 and 2 matter most. Everything else is a settings check.

# 7. Questions for the trader about his hand-marked charts

Ask for 15 to 20 charts: 10 winners, 5 to 10 losers, and 5 trades he **skipped** and then watched. Ask for the date, coin, timeframe and screenshot of each.

**What he looks at first**

1. What is the first thing you check on a coin each day: the bigger trend, a key level, or volume? In what order?
2. Which timeframes do you mark levels on, and which one do you enter on? Are they always the same pair?
3. How do you define "the trend"? Is it a moving average, a break of structure, or simply how it looks? What would make you call it sideways?
4. Which levels do you mark: previous day, week, month, equal highs and lows, a high-volume area? Which do you trust most? Which do you ignore?
5. How many touches make a line or level real? How old can it be?

**D-line and Nested**

6. When you draw a D-line, which two points do you pick, wicks or closes? How steep is too steep?
7. Do you enter at the break, on the retest, or on the second break? What makes you wait?
8. What makes a Nested continuation "good": a shallow pullback, low volume on the pullback, a clean impulse? What makes you call it N2 and not N1?
9. In which cases do you take a counter-trend setup, if ever?

**What makes him skip**

10. Show a setup that met your rules and you skipped. What did you see?
11. Do you skip at certain hours (Asia, London open, US open), before news, on weekends, or after a big move?
12. Do you skip after losses, near the end of the day, or when you already have a position?
13. What is too volatile? What is too quiet?
14. Which coins do you refuse to trade and why? Which do you favour?

**Stops and targets**

15. Where exactly do you put the stop: beyond the wick, beyond the candle body, beyond a structure low? How much room do you add, in percent or in ATR?
16. What is the smallest stop you accept? What is too wide?
17. How do you choose TP1, TP2 and TP3? Previous highs, round numbers, POC, a fixed R? Do you ever pick the target before the stop?
18. When do you move to break-even? When do you take profit early? When do you let a runner go?
19. When do you close a trade early even though the stop is not hit?

**SFP specifically**

20. What makes an SFP "clean": the wick size, close back inside in one candle, volume, a quick return? What makes you say "this level will break"?
21. Which level types do you trust (daily, weekly, 4h, equal highs)? Do you demand two levels together?
22. On which coins does it work, and why BTC?
23. Do you take it as a limit at the level or at market after the close? How long do you wait?

**Calibration**

24. In your own records, how many trades do you take a week, and what is your win rate and average R? (We can compare these to the bot's numbers.)
25. If you had to give the bot one rule to follow strictly and one to never break, what would they be?

# 8. Recommended order of work for the week (1 to 7 December)

| Day | Work | Output |
|---|---|---|
| **Tue 1 Dec** | Read the real staging values of the nine settings in section 6 (read-only, by Sofien or an approved agent). Reconcile the −39.7R and +11.9R numbers with the 30 Nov research. Commit that research's script and output if it exists. Pre-register the protocol in section 2 as a short note. | A verified live-vs-backtest table and a frozen protocol |
| **Wed 2 Dec** | Build the fresh 2020–2023 data set and a train-only baseline for Nested and D-line on BTC, ETH, ZEC. Download only. | Data and a baseline that matches the 26 Nov report on the overlapping period |
| **Thu 3 Dec** | N1 and N2: Nested 15m and 30m, then the 4h filter, on train, then the fresh set, with slippage. | A keep or switch-off decision for 15m and 30m, and a verdict on the 4h filter |
| **Fri 4 Dec** | D1 and D2: retest vs market, and BTC and HYPE, on train and fresh. Write the engineering ticket for a resting-limit path, flagged for Sofien's approval (BloFin hot file). Start the shadow log idea for D-line. | Retest evidence and a ticket |
| **Sat 5 Dec** | Session with the trader on the section 7 questions, with his charts. | Notes, and a list of candidate rules (at most 5) |
| **Sun 6 Dec** | Turn the strongest 2 to 3 of his rules into testable definitions. Pull the first Take/Skip comparison from the spotter (S1). | Pre-registered rules |
| **Mon 7 Dec** | Write the second report. List what moves to demo and what is dropped, with the evidence level for each. | Report for review |

**Do not change live settings during the week unless the check on Tuesday shows a real mismatch (section 6, items 1 and 2) and Sofien approves.** The cheapest high-value moves are to switch break-even off if it is on, and to decide about 30m.

# 9. What live demo data would confirm each idea

| Idea | Live trades or setups needed | Rough time | What counts as confirmed |
|---|---|---|---|
| D1 retest entry | About 50 filled retests (shadow log or live) | 7 months at 1h | R per trade at or above the simulated figure, and a fill rate near the simulated one |
| D2 BTC and HYPE | Not reachable on demo (too few trades) | Years | Decide on the fresh data |
| D3 ATR stop | Stop distribution of 100 setups | Depends on rate | Same R by stop bucket in live as in the backtest |
| N1 15m and 30m | 100 live trades per timeframe | Measure the rate first | R per trade above zero after real fills; slippage gap under 0.05R |
| N2 4h trend | About 40 skipped setups with simulated outcomes | Depends on rate | Skipped setups do worse than taken ones by more than one standard error |
| N3 target distance | 100 setups with planned R | Depends on rate | Higher planned-R tercile does better |
| S1 Take vs Skip | About 60 rated setups | Depends on SFP count | Take beats Skip by more than one standard error |
| S2/S3 forward test | 25, 50, 100 trades | Depends on rate | Per the written stop rules |

These horizons are slow. The bot had 7 trades between 25 and 27 Nov and none after. Shadow logs (setups with simulated outcomes) are the fastest way to add evidence without adding risk.

# 10. Limits of this plan

- It rests on reports whose raw signal files are not in the repo. I did not reproduce a single figure.
- The 30 Nov research is cited from the status page only.
- Binance prices stand in for BloFin. Slippage is not modelled in the reports.
- Many settings were compared in every report. In-sample ranks have almost no link to out-of-sample ranks (+0.07 for D-line, +0.14 for Nested). Coarse findings (which strategy, which chart, which stage) are the ones that repeat. Fine exit tuning is noise.
- The fresh 2020–2023 set covers a different market (a rising and then falling cycle with only three coins). It checks a rule's sign and size. It does not prove it will work next year.

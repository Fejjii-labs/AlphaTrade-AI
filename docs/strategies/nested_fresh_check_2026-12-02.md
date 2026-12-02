---
title: "Nested 15m and 30m: fresh check on 2020-2023 (pre-registered plan)"
subtitle: "Idea N1 of the 1 Dec refinement plan. Plan committed before any result exists."
date: "2 December 2026"
---

# Part 1. Pre-registered plan (written before any data was downloaded or any result seen)

## 1.1 Question

Should Nested continuation stay on at 15m (ETH, ZEC, TAO, with the 4h-trend filter) and at 30m (all coins, no filter)? The choice so far rests on 2023-11 to 2026-11, which every earlier choice has seen (refinement plan section 1). This check uses 2020-01 to 2023-10, which no Nested choice has seen.

Research only. No production code, settings or env are changed. No Render, BloFin, Telegram or staging call is made.

## 1.2 Data (fixed)

- Binance USD-M perpetuals from `data.binance.vision`, via `research/backtests/download_klines.py`. Symbols: BTCUSDT, ETHUSDT, ZECUSDT. TAO and HYPE have no history in this period.
- Intervals: 15m, 30m, 1h, 2h, 4h, 1d; 1m for exits; funding rates.
- **Entries from 2020-01-01 to 2023-10-31 (UTC).** ZEC starts about Feb 2020; whatever exists is used. Candles are downloaded through 2023-11 so that trades opened in late October can finish; no entry after 31 Oct 2023 is taken.
- Data is stored outside the repo (`/tmp/claude-0/.../scratchpad/nfc-data`) and never committed.
- No other data source is substituted. If `data.binance.vision` is blocked, the run stops.

## 1.3 Signals and simulation (nothing tuned)

- Signals: the bot's own `detect_nested` on a rolling 256-bar window, with the live Nested parameters used in `sfp_nested_study.py`, all live demo pre-trade checks (zone, reward-to-risk, fee gate), market entry at the next candle's open. Stage **N2 and later** only.
- Exits: the live stepped ladder as the brief states it, replayed minute by minute by `bt3y_common.simulate`: **TP1 at 0.75R (15%), TP2 (50%) and TP3 (20%) at the first level (first of the measured move and the 4x higher-timeframe swing), break-even after TP1 off, 15% runner trailing the last 5 closed candles.** In `bt3y_simulate.py` this is the key `B|0.75|0|5|first`.
  - *Assumption to flag:* I cannot read the Render values. The brief gives this key as the live one. The code defaults differ (TP1 1R, break-even on, measured move). One descriptive sensitivity is reported with the code-default-like ladder `B|0.75|1|5|struct`. It does **not** enter any decision.
- Fees: BloFin taker 0.06% per side on market entry and on every exit. Funding is estimated from Binance funding rates and included in net R.
- Slippage: 0, 3 and 5 bps per side on the market entry and on stop fills (target fills are limit orders: no slippage).
- One position per coin: signals are taken in time order and a signal that arrives while that coin's position is open is skipped. The trade set is fixed from the 0 bps run and reused at 3 and 5 bps, so the three cost levels compare the same trades.
- 4h-trend filter (the live definition, `nested_htf_trend.py`): last **closed** 4h close above the EMA-50 of the 4h closes (EMA seeded with the first close) means only longs; below means only shorts; unknown (fewer than 51 4h candles) means skip. EMA length is not tuned.

## 1.4 Variants (no more than these five; all are reported)

| Id | Trigger chart | 4h-trend filter | Coins |
|---|---|---|---|
| (a) | 15m | yes | ETH, ZEC |
| (b) | 15m | no | BTC, ETH, ZEC |
| (c) | 30m | no | BTC, ETH, ZEC |
| (d) | 30m | yes | BTC, ETH, ZEC |
| (e) | 1h | no | BTC, ETH, ZEC (reference: live and expected positive) |

Coins are pooled inside a variant. Per-coin and per-year tables are also given.

## 1.5 Pass rule (from section 2 of the refinement plan; judged at **3 bps**)

A variant passes only if all three hold:

1. R per trade (net of fees, funding and 3 bps slippage) is **at least +0.10R**, and the 95% interval (mean plus or minus 1.96 standard errors of the per-trade R) lies **above zero**;
2. **at least 100 trades**;
3. the sign is positive in **at least 3 of the 4 calendar periods**: 2020, 2021, 2022 and 2023 (Jan to Oct). A period with no trades does not count as positive.

Max drawdown in R is the largest peak-to-trough fall of cumulative net R with trades ordered by exit time, coins pooled. It is reported, not part of the rule.

## 1.6 Decision rule (fixed now)

- If **(a) fails**: recommend switching Nested 15m off.
- If **(c) fails**: recommend switching Nested 30m off.
- If **(d) passes and (c) fails**: recommend 30m with the 4h-trend filter instead of off.
- If (a) passes, 15m stays on with the filter; if (c) passes, 30m stays on.
- (b) and (e) do not decide anything. (e) is a sanity check: if the 1h reference is not positive here, the period is a hostile one for Nested and every verdict is weaker, and the write-up says so.
- TAO (live on 15m) has no data in this period. The check says nothing about TAO.

## 1.7 What would make the result weak (stated in advance)

- Edges here are 0 to +0.3R per trade with standard errors of 0.1R or more; a pass or fail near the thresholds is not strong evidence.
- 2020 to 2023 had a different market (a bull run, then a bear market, fewer large coins, lower liquidity at 15m). Binance candles stand in for BloFin prices.
- Four variants share the same detector and overlapping trades, so they are not independent tests.

---

# Part 2. Results (run after the plan above was committed as `0f8e4d6`; nothing was changed after seeing them)

## 2.1 Short answer

**All five variants fail the pass rule at 3 bps, including the 1h reference.** By the decision rule fixed in Part 1:

- (a) 15m with the 4h trend fails, so **switch Nested 15m off**.
- (c) 30m without the filter fails, so **switch Nested 30m off**.
- (d) 30m with the filter also fails, so the "30m with the filter" option does not apply.

No variant is even close to the +0.10R bar: the best point estimate at 3 bps is (d) at -0.045R. The 1h reference (e) is also negative here (-0.125R, interval -0.29 to +0.04), so this period is a hostile one for Nested as a whole. That weakens what the check says about 15m and 30m specifically, but it does not give any reason to keep them.

## 2.2 How it was run

- Data: Binance USD-M from `data.binance.vision`, BTCUSDT, ETHUSDT, ZECUSDT, candles 2020-01 to 2023-11 (ZEC from 2020-02-05; entries stop at 31 Oct 2023). Kept outside the repo.
- Signals: `sfp_nested_study.py` (the bot's `detect_nested`, rolling 256 bars, live demo checks), one process per coin and timeframe. Then `research/backtests/nfc_simulate.py` (two exit ladders x 0/3/5 bps, built on `bt3y_common.simulate`) and `nfc_analyze.py` (tables and pass rule). Exit ladder `B|0.75|0|5|first` is the setting the 26 Nov report chose for Nested (TP1 0.75R, no break-even, 5-candle trail, first-level targets). I could not read Render, so I have not confirmed that live runs exactly this.
- Check of the new glue code: on ETH, `nfc_simulate.py` and the committed `bt3y_simulate.py` give identical net R for the same ladder (524 trades compared, largest difference 0.0).
- Net R includes BloFin taker fees (0.06% per side) and estimated funding. Slippage applies to market entries and stop fills only.

## 2.3 Tables

### Per variant, primary exits (`B|0.75|0|5|first`), at 0, 3 and 5 bps

| | Trades | Win rate | Net R | R / trade | 95% interval | Max DD (R) |
|---|---|---|---|---|---|---|
| (a) 15m +4h trend, ETH+ZEC @ 0 bps | 279 | 37% | -12.0 | -0.043 | -0.195 to +0.109 | 24.8 |
| (a) 15m +4h trend, ETH+ZEC @ 3 bps | 279 | 37% | -20.5 | -0.073 | -0.226 to +0.079 | 31.5 |
| (a) 15m +4h trend, ETH+ZEC @ 5 bps | 279 | 37% | -26.1 | -0.093 | -0.247 to +0.060 | 36.1 |
| (b) 15m, BTC+ETH+ZEC @ 0 bps | 586 | 36% | -65.9 | -0.113 | -0.216 to -0.009 | 71.1 |
| (b) 15m, BTC+ETH+ZEC @ 3 bps | 586 | 36% | -85.9 | -0.147 | -0.250 to -0.043 | 89.2 |
| (b) 15m, BTC+ETH+ZEC @ 5 bps | 586 | 36% | -99.3 | -0.169 | -0.274 to -0.065 | 102.3 |
| (c) 30m, BTC+ETH+ZEC @ 0 bps | 335 | 37% | -19.8 | -0.059 | -0.195 to +0.077 | 31.4 |
| (c) 30m, BTC+ETH+ZEC @ 3 bps | 335 | 37% | -28.5 | -0.085 | -0.222 to +0.052 | 35.5 |
| (c) 30m, BTC+ETH+ZEC @ 5 bps | 335 | 37% | -34.3 | -0.102 | -0.239 to +0.035 | 38.9 |
| (d) 30m +4h trend, BTC+ETH+ZEC @ 0 bps | 229 | 38% | -4.8 | -0.021 | -0.185 to +0.143 | 21.0 |
| (d) 30m +4h trend, BTC+ETH+ZEC @ 3 bps | 229 | 38% | -10.3 | -0.045 | -0.210 to +0.120 | 23.6 |
| (d) 30m +4h trend, BTC+ETH+ZEC @ 5 bps | 229 | 38% | -13.9 | -0.061 | -0.226 to +0.105 | 25.3 |
| (e) 1h, BTC+ETH+ZEC @ 0 bps | 214 | 37% | -22.5 | -0.105 | -0.265 to +0.055 | 47.5 |
| (e) 1h, BTC+ETH+ZEC @ 3 bps | 214 | 37% | -26.7 | -0.125 | -0.286 to +0.036 | 50.2 |
| (e) 1h, BTC+ETH+ZEC @ 5 bps | 214 | 37% | -29.5 | -0.138 | -0.299 to +0.024 | 52.1 |

### Pass rule at 3 bps

| Variant | R / trade >= +0.10 | Interval above 0 | Trades >= 100 | Positive periods (of 4) | Verdict |
|---|---|---|---|---|---|
| (a) | no (-0.073) | no (-0.226) | yes (279) | 1 | **FAIL** |
| (b) | no (-0.147) | no (-0.250) | yes (586) | 0 | **FAIL** |
| (c) | no (-0.085) | no (-0.222) | yes (335) | 2 | **FAIL** |
| (d) | no (-0.045) | no (-0.210) | yes (229) | 1 | **FAIL** |
| (e) | no (-0.125) | no (-0.286) | yes (214) | 2 | **FAIL** |

### Per calendar period at 3 bps (trades, net R, R / trade)

| Variant | 2020 | 2021 | 2022 | 2023 (Jan-Oct) |
|---|---|---|---|---|
| (a) | 88, -2.4, -0.028 | 98, -10.1, -0.103 | 67, +2.0, +0.030 | 26, -10.0, -0.383 |
| (b) | 154, -14.0, -0.091 | 219, -34.8, -0.159 | 152, -19.9, -0.131 | 61, -17.2, -0.283 |
| (c) | 83, -19.3, -0.233 | 118, -10.5, -0.089 | 106, +1.1, +0.010 | 28, +0.3, +0.009 |
| (d) | 55, -8.2, -0.149 | 84, -6.3, -0.075 | 65, +7.7, +0.119 | 25, -3.5, -0.138 |
| (e) | 53, +13.1, +0.248 | 80, -10.9, -0.136 | 60, -29.1, -0.484 | 21, +0.1, +0.007 |

### Per coin at 3 bps

| | Trades | Win rate | Net R | R / trade | 95% interval | Max DD (R) |
|---|---|---|---|---|---|---|
| (a) ETH | 156 | 39% | -5.0 | -0.032 | -0.239 to +0.174 | 16.9 |
| (a) ZEC | 123 | 35% | -15.4 | -0.125 | -0.352 to +0.101 | 17.5 |
| (b) BTC | 131 | 34% | -22.9 | -0.175 | -0.406 to +0.056 | 37.7 |
| (b) ETH | 245 | 36% | -35.3 | -0.144 | -0.303 to +0.015 | 41.7 |
| (b) ZEC | 210 | 37% | -27.7 | -0.132 | -0.302 to +0.038 | 27.7 |
| (c) BTC | 93 | 32% | -22.3 | -0.240 | -0.496 to +0.016 | 27.4 |
| (c) ETH | 118 | 37% | -11.6 | -0.098 | -0.322 to +0.125 | 15.8 |
| (c) ZEC | 124 | 40% | +5.4 | +0.043 | -0.188 to +0.275 | 9.9 |
| (d) BTC | 57 | 35% | -12.1 | -0.212 | -0.522 to +0.099 | 14.9 |
| (d) ETH | 86 | 36% | -8.6 | -0.100 | -0.366 to +0.165 | 16.6 |
| (d) ZEC | 86 | 43% | +10.4 | +0.121 | -0.161 to +0.404 | 9.4 |
| (e) BTC | 61 | 39% | -3.9 | -0.064 | -0.377 to +0.249 | 10.2 |
| (e) ETH | 76 | 37% | -13.2 | -0.173 | -0.435 to +0.089 | 23.2 |
| (e) ZEC | 77 | 36% | -9.6 | -0.125 | -0.396 to +0.146 | 27.4 |

### Descriptive sensitivity: break-even on, measured-move targets (`B|0.75|1|5|struct`), 3 bps

| | Trades | Win rate | Net R | R / trade | 95% interval | Max DD (R) |
|---|---|---|---|---|---|---|
| (a) 15m +4h | 416 | 55% | -53.2 | -0.128 | -0.230 to -0.026 | 55.5 |
| (b) 15m | 965 | 55% | -161.9 | -0.168 | -0.234 to -0.102 | 162.0 |
| (c) 30m | 564 | 53% | -84.4 | -0.150 | -0.238 to -0.062 | 84.6 |
| (d) 30m +4h | 360 | 53% | -47.2 | -0.131 | -0.242 to -0.020 | 49.6 |
| (e) 1h | 328 | 55% | -43.4 | -0.132 | -0.242 to -0.022 | 54.0 |

### Context: signal counts (N2+, live checks passed, before one-position rule)

- BTCUSDT: 15m 749, 30m 374, 1h 198
- ETHUSDT: 15m 891, 30m 400, 1h 209
- ZECUSDT: 15m 708, 30m 374, 1h 208

## 2.4 Does this agree with the 26 Nov report (2023-2026)?

Same ladder, same detector. Slippage is the main difference: the 26 Nov figures are at 0 bps, so compare them with the 0 bps rows here.

| Chart | 26 Nov: Nov 2023 to Oct 2025 | 26 Nov: blind year to Nov 2026 | This check, 2020 to Oct 2023, 0 bps |
|---|---|---|---|
| 15m, no filter | +0.002R (474 trades, 5 coins) | -0.127R (313 trades) | **-0.113R** (586 trades, 3 coins), interval -0.216 to -0.009 |
| 30m, no filter | -0.036R (291) | -0.001R (206) | **-0.059R** (335) |
| 1h, no filter | +0.088R (148) | +0.260R (125) | **-0.105R** (214) |

- **15m and 30m: agrees.** Flat to negative in every period. Nothing here supports keeping them. At 3 bps unfiltered 15m is clearly negative (-0.147R, interval -0.25 to -0.04).
- **1h: does not agree.** The 1h edge in 2023-2026 (+0.09R to +0.26R) is not there in 2020-2023. It is negative on average and positive in only 2 of 4 periods (+0.25R in 2020, -0.49R in 2022). The interval still includes zero, so this does not prove 1h loses, but it means the 2023-2026 1h result did not carry over. That is a separate question from this task and worth its own note. Possible reasons, none tested: a different market regime, thinner liquidity, and a detector tuned (in spirit) on recent markets.
- **4h-trend filter: no rescue.** Filtering improves (a) and (d) slightly against their unfiltered versions (15m, on the same ETH and ZEC trades: about -0.139R unfiltered, from the per-coin rows, to -0.073R; 30m -0.085R to -0.045R at 3 bps), but both stay negative and the changes are well inside the noise. The 4h-trend lead for ETH, ZEC and TAO from 30 Nov is not confirmed on the two coins that can be tested.
- **Descriptive sensitivity (break-even on, measured-move targets):** every chart is clearly negative (-0.13R to -0.17R per trade at 3 bps, intervals below zero). It does not decide anything, but if the live settings are the code defaults and not the report's ladder, the case against 15m and 30m is stronger.

## 2.5 Caveats and how strong the evidence is

- **The decision rests on a clear failure of the pass rule, not on a proven loss.** Only unfiltered 15m (b) has an interval wholly below zero. (a), (c), (d) and (e) have intervals that include zero, so each could be a small positive edge with bad luck. What the data does rule out is an edge as large as +0.10R in any of them: no interval reaches it for (a), (b), (c) or (e), and (d)'s upper bound is +0.12R at 3 bps.
- **The 1h reference also failed.** The pre-registered reading is that every verdict is then weaker. A sceptic can say 2020-2023 is simply a bad period for Nested. The answer is that 15m and 30m were not good in 2023-2026 either, so there is no period where they showed an edge.
- **Intervals are rough.** They treat trades as independent. Trades on different coins at the same time are correlated, so the true intervals are somewhat wider.
- **Period and market.** 2020-2023 had a bull run and a bear market, lower volume and thinner books at 15m. Binance candles stand in for BloFin prices. 2023 is 10 months, so its sign counts as one of the four periods on less data.
- **ZEC history.** It starts on 5 Feb 2020. The 1-minute history has about 7,200 missing minutes (5 days) between Feb and Apr 2022. Missing minutes touch nothing in the simulator, so a few exits there may be slightly late.
- **TAO is untested.** Live 15m includes TAO. This check says nothing about it.
- **Slippage numbers are assumptions** (0, 3 and 5 bps). Real BloFin slippage at 15m on ZEC may be higher.
- **Not verified:** the Render values (TP1, break-even, target mode). If they differ from the ladder above, the result changes (see the sensitivity table, which is worse).
- No production code, setting or env was changed. This is a recommendation. Switching Nested off is Sofien's decision.

## 2.6 Recommendation in plain words

Switch Nested **off on 15m and on 30m**. On data no earlier choice saw, neither made money after fees and slippage, the 4h-trend filter did not rescue either, and their earlier results on 2023-2026 were already flat to negative. Keep 1h running for now as the demo evidence continues, but treat its edge as unproven: it did not repeat on 2020-2023. If Sofien wants to keep 15m on TAO anyway, that rests on nothing this check could test.

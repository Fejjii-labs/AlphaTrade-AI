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

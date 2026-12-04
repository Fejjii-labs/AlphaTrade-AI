# Pre-registration: four Nested runner / exit ideas (2026-12-03)

Written, committed and pushed **before any code change or run**. Nothing below changes after a
result is seen; any deviation is reported as a deviation in
`docs/strategies/exit_ideas_check_2026-12-03.md`. Owner-approved list (3 Dec): exactly these four
ideas, no others, no second variants.

## Fixed setting

- Harness `research/lab` (`run.py`, fixed `config.json`, pass rule judged at **3 bps**). Trade set
  `dev` (entries 2023-11 to 2025-10), rebuilt from the README recipe; it must match SHA-256
  `ef7c37ad19a1`, otherwise nothing is run. The holdout (2020-01 to 2023-10) is built and run only
  for an idea that passes the dev bar, once per idea.
- **Reference = the harness baseline**, which is now the live setting: Nested with **break-even
  OFF**, TP1 0.75R 15%, TP2 50%, TP3 20% (first of measured move / 4x higher-timeframe swing), 15%
  runner trailing the lowest low / highest high of the last 5 closed trigger candles after the last
  target. Every idea keeps break-even OFF.
- **Scope: Nested trades only** (`stop.families = ["nested"]`). D-line trades replay their own
  baseline exits unchanged (paired difference 0). The pass rule averages over all 1,128 slots
  (harness rule, unchanged); +0.05 per slot needs about +0.075 R per Nested trade.
- Everything not named in an idea is the baseline: same entries, stops, target prices, costs
  (BloFin taker 0.06% per side, funding estimate, slippage on market entries and stop/market exits).

## The four ideas (one candidate each, one dev run each)

| Id | Candidate file | Rule (fixed numbers) |
|---|---|---|
| A | `candidates/runner-legs-bigger.json` | **Bigger runner.** Nested leg fractions TP1 **15%** / TP2 **35%** / TP3 **20%** / runner **30%** (was 15/50/20/15). Same target prices, same runner rule (5-candle trail after the last target). On a Nested ladder with only two targets (no TP3 level; baseline 15/70/15) the tail is merged as the harness does: TP1 15% / TP2 55% / runner 30%. The live pre-trade checks are enforced on the new ladder (harness default); a trade they refuse is skipped (0 R) and counted. |
| B | `candidates/runner-atr-trail.json` | **Volatility trail.** After the last target, the runner's stop = best price since entry (best 1-minute high for a long / low for a short, from the entry minute up to the evaluation moment) minus (long) / plus (short) **3 x Wilder ATR(14)** of the trigger chart at its last closed candle. Evaluated when the runner starts and at every trigger-candle close (the same cadence as the 5-candle trail it replaces). **Never loosens.** If the level is already beyond the price, the runner exits at the next minute's open (the harness's gap rule). Before the last target: baseline. |
| C | `candidates/runner-ext-half.json` | **Extension exit.** Half of the runner (7.5% of the position) gets a limit exit at the **1.618 extension of the Nested impulse**, the live `nested_extension_target` formula: long = impulse high + 1.618 x (impulse high - anchor low); short = impulse low - 1.618 x (anchor high - impulse low), using the bars of the detection window at the signal (the trigger chart), rounded to the coin's tick. The order is active from the minute after the last target fills. It is placed only when the price is strictly beyond the last target price; otherwise (or when the impulse cannot be reproduced) the whole runner trails as the baseline. The rest of the runner keeps the 5-candle trail. Inside one minute: stop first, then the limit (harness rule). |
| D | `candidates/runner-time-stop.json` | **Time stop.** After the last target, at every trigger-candle close, the runner is closed at market (next minute's open, with slippage like a stop fill) if **12** closed trigger candles have passed since the candle in which the best price since entry was made (no new best for 12 closed candles). A new best = a 1-minute high (long) / low (short) strictly beyond every earlier one since entry. The 5-candle trail stays in force as well; whichever exits first. |

Hypotheses (one sentence each):
- A: big Nested moves are rare but large, so a runner twice as big keeps more of them, and the cost
  (15% less banked at TP2) is smaller than what the runner gains.
- B: the 5-candle trail is noise-sized on fast charts, so a volatility-sized trail from the best
  price lets runners stay in trends without giving back more than about 3 ATR.
- C: the 1.618 extension is where Nested impulses often stall, so banking half the runner there
  keeps profit the trail would give back, while the other half still runs.
- D: a runner that has not made a new best for 12 candles is usually in a reversal or a range, so
  closing it then gives back less than waiting for the 5-candle trail.

## Harness extension (owner-authorised for these four only)

The schema cannot express B, C, D, nor A for Nested only. In a separate, clearly labelled commit with
unit tests, `stop.mode = "runner"` gains: `fractions` (1-3 leg fractions for the families in scope,
merged on shorter ladders), `trail = "atr"`, `ext_half` (bool) and `time_stop` (bool). The fixed
numbers (3 x ATR(14), 1.618 is precomputed, half of the runner, 12 candles) live in `replay.py`, not
in the candidate (no sweeping). New keys appear in the normalised candidate only when used, so every
existing candidate hash and every baseline replay stays unchanged (tested over every logged
candidate). The impulse / anchor of each Nested trade is not in the trade set, so a separate script
(`research/lab/nested_ext.py`, needs the backend) re-runs the bot's `detect_nested` on the same
256-bar window at each Nested trade's signal time and writes `<data>/trades/nested_ext.json`
(trade id -> extension price); its SHA-256 is reported. The trade sets, manifest, `config.json`, the
pass rule and existing leaderboard rows are not touched.

## Pass rule (fixed, unchanged)

`config.json` at 3 bps, against the harness baseline. **Dev**: >= +0.05 R per trade over all slots
and better in both historical periods. **Holdout** (dev passers only, once each): >= +0.05 R per
trade, paired 95% interval above zero, better in >= 3 of 4 periods. With four more candidates (21
distinct dev candidates so far) a single holdout pass is a lead for the live demo, not proof.

## Reported per idea (dev, 3 bps)

From the harness report: R per trade vs baseline with the 95% interval, losers fixed / winners
broken, max drawdown, by period and by coin, PASS/FAIL. From a read-only script
(`research/lab/exit_ideas_report.py`, dev only, never reads the holdout, writes no leaderboard row):
1. R per trade with its 95% interval, and the paired difference vs the baseline with its 95%
   interval (mean +/- 1.96 standard errors), **all slots and Nested only**.
2. The Nested difference **by period** (2023-11..2024-10, 2024-11..2025-10) and **by coin**.
3. **Give-back on trades that reached TP2** (Nested, in that idea's own replay): count, average
   best open profit, average net R kept, average give-back = best - net R.
4. **Big moves**: the fixed set of Nested trades whose best open profit reached **>= 5R** in the
   baseline replay (same trades for every idea): count, average net R baseline vs idea, and the
   capture = sum of net R / sum of baseline best open profit. Also the count of Nested trades
   reaching >= 5R in the idea's own replay and their capture (net R / own best).
5. Counts of how often the rule acted (A: trades skipped by the live checks, two-target ladders;
   B/D: runners closed by the new rule; C: extension orders placed and filled).

Best open profit = best 1-minute high (long) / low (short) between entry and exit, in R of the
initial risk from the entry price (the harness's `mfe_r`).

## Recommendation rule (fixed now)

Recommend an idea for a live-demo trial only if it passes dev **and** holdout. If none passes: keep
the current runner, and say which direction (if any) the dev numbers point to, labelled unproven.

# Pre-registration: five stop-after-TP1 variants (2026-12-04)

Written, committed and pushed **before any code change or run**. Nothing below changes after a
result is seen; any deviation is reported as a deviation in
`docs/strategies/stop_after_tp1_check_2026-12-04.md`.

Owner request (4 Dec): "I don't want a winning trade to turn into a losing trade." Owner-approved
list for tonight: exactly the five variants V1-V5 below, in this order, on **all slots** (Nested
and D-line). No other candidates, no second variants, no number sweeps. No owner ideas from the app
tonight (the export holds none), so N = 5 is all five variants.

## Fixed setting

- Harness `research/lab` (`run.py`, fixed `config.json`, pass rule judged at **3 bps**). Trade set
  `dev` (entries 2023-11 to 2025-10, 1,128 slots: 749 Nested, 379 D-line) as built from the README
  recipe; it must match the manifest SHA-256 `ef7c37ad19a1...`, otherwise nothing is run. The
  holdout (2020-01 to 2023-10) is built and run only for a variant that passes the dev bar, once.
- **Data condition.** The data folder (`klines/`, `klines1m/`, `funding/`, `trades/`) lives outside
  the repository and is not committed. Tonight's network rule allows only `git fetch`/`git push` of
  this repository, so the set can be run only where the data folder already exists. If it does not
  exist, no variant is run, no leaderboard row is written, and the report says so. These
  definitions stay fixed for whichever session runs them.
- **Reference = the harness baseline, unchanged.** Nested: break-even **OFF** (as live), TP1 0.75R
  15%, TP2 50%, TP3 20% (two-target ladders: TP1 15% / TP2 70%), 15% runner trailing the last 5
  closed trigger candles after the last target. D-line: the detector's own ladder (TP1 15%, TP2 50%,
  TP3 20%, or TP2 70% when merged), 15% runner, and **break-even after TP1** - that is what the
  harness baseline stores for D-line (`build_trades.py`, `config.json`), and the baseline is not
  edited. The owner's "break-even OFF, as live" therefore holds for Nested; for D-line the harness
  baseline already moves to break-even after TP1. Flagged here so the D-line numbers are read
  against the right reference.
- V1 to V4 **replace** the after-TP1 stop rule of both families (on D-line they replace its
  break-even after TP1). V5 **keeps** each family's baseline stop rule and only adds the time exit.
- Everything not named in a variant is the baseline: same entries, initial stops, target prices,
  runner trail, costs (BloFin taker 0.06% per side, funding estimate, slippage on market entries and
  on stop / market exits). Inside one minute the stop is checked first; a stop move takes effect
  from the next minute (harness rules).
- "Break-even plus estimated round-trip fees" = the harness break-even level: entry fill x
  (1 + 2 x 0.06%) for a long, x (1 - 2 x 0.06%) for a short (`replay.simulate`, `be_level`).
- "Never loosen": every stop move is applied only if it is tighter than the current stop.

## The five variants (one candidate each, one dev run each)

| Id | Candidate file | Rule (fixed numbers) |
|---|---|---|
| V1 | `candidates/stop-minus-half-after-tp1.json` | In the minute after TP1 fills, the stop moves to **entry - 0.5R** (long; + for short), R = the initial risk. Never loosened. Existing mode `stop.mode = "minus_half_r_after_tp1"`; no harness change. |
| V2 | `candidates/stop-be-on-close-beyond-tp1.json` | After TP1 fills the original stop stays. At each **trigger-chart candle close** from the candle in which TP1 filled onward, if that candle's close is **strictly beyond the TP1 price** (above for a long, below for a short), the stop moves to break-even plus fees from the next minute. Checked only while targets remain (once the last target fills, the runner trail rules as in the baseline). New mode `stop.mode = "be_on_close_beyond_tp1"`. |
| V3 | `candidates/stop-be-after-tp2.json` | Nothing changes after TP1. In the minute after **TP2** fills, the stop moves to break-even plus fees. Every dev ladder has at least two targets. New mode `stop.mode = "be_after_tp2"`. |
| V4 | `candidates/tp1-30-minus-half.json` | Leg fractions: **TP1 +15 points, TP2 -15 points**, TP3 and runner unchanged, per trade: 15/50/20/15 -> **30/35/20/15**; two-target ladders 15/70/15 -> **30/55/15**. Same target prices. After TP1, stop to **entry - 0.5R** as in V1. The live pre-trade checks are enforced on the new ladder (harness default, as the live bot would); a refused trade is skipped (0 R) and counted. New top-level key `tp1_shift = 0.15`. |
| V5 | `candidates/tp2-time-exit-12.json` | Baseline stop rule of each family kept. After TP1 fills, if TP2 has not filled by the close of the **12th closed trigger-chart candle after the candle in which TP1 filled**, everything still open is closed at market at the **next candle's open** (with slippage, like a stop fill). The candle in which TP1 filled is not counted. A TP2 fill ends the rule. New mode `stop.mode = "tp2_time_exit"`. |

Hypotheses (one sentence each):
- V1: trades that reach TP1 and then reverse to the full stop are the main "winner turned loser"
  case, so halving the remaining loss on them should help more than the extra -0.5R stop-outs cost.
- V2: waiting for a candle to close beyond TP1 keeps trades that only wick to TP1 on their original
  stop (avoiding break-even noise) and still protects trades that have shown follow-through.
- V3: protecting only after TP2 leaves the trade its full room through the noisy TP1 zone, so fewer
  TP2/TP3 winners are cut, while trades that reached TP2 can no longer end as losers.
- V4: banking twice as much at TP1 plus a -0.5R stop makes a trade that reached TP1 close to
  break-even in the worst case, at the cost of 15% less exposure to TP2.
- V5: a trade that reached TP1 but stalls for 12 candles is more likely to reverse than to reach
  TP2, so closing it keeps the TP1 gain.

## Harness extension (owner-authorised for tonight's variants only)

The schema cannot express V2, V3, V4 or V5. In a separate, clearly labelled commit with unit tests:
`stop.mode` gains `"be_on_close_beyond_tp1"`, `"be_after_tp2"` and `"tp2_time_exit"`; the candidate
gains an optional top-level `tp1_shift` (0.01-0.5, moved from the TP2 leg to the TP1 leg). The fixed
number 12 lives in `replay.py`, not in the candidate (no sweeping). New keys appear in the normalised
candidate only when used, and the new modes run in their own code path, so every existing candidate
hash and every existing replay stays unchanged (tested over every logged candidate). The trade sets,
manifest, `config.json`, the pass rule and existing leaderboard rows are not touched.

## Pass rule (fixed, unchanged)

`config.json` at 3 bps, against the harness baseline. **Dev**: >= +0.05 R per trade over all slots
and better in both historical periods. **Holdout** (dev passers only, once each): >= +0.05 R per
trade, paired 95% interval above zero, better in >= 3 of 4 periods. With five more candidates (21
distinct dev candidates so far) a single holdout pass is a lead for the live demo, not proof.

## Reported per variant (dev, 3 bps)

From the harness report: R per trade vs baseline with the 95% interval, losers fixed / winners
broken, max drawdown, by period, by coin, by family, PASS/FAIL. From a read-only script
(`research/lab/stop_after_tp1_report.py`, dev only, never reads the holdout, writes no leaderboard
row):
1. R per trade with its 95% interval (mean +/- 1.96 standard errors) and the paired difference vs
   the baseline with its 95% interval, for **all slots, Nested only and D-line only**.
2. The paired difference **by period** and **by coin**, per family.
3. **KEY METRIC - winners turned losers**: of trades that reached TP1 (at least one target filled in
   that replay), how many ended with net R < 0 at 3 bps; baseline vs variant, all / Nested /
   D-line. Also, on the fixed set of trades that reached TP1 in the **baseline**, how many end net
   negative in the variant.
4. **Cut winners**: baseline trades that reached TP2 or TP3 (2+ targets filled) where the variant
   filled fewer targets than the baseline (stopped or closed early): count, and the sum and mean of
   (variant R - baseline R) on them.
5. How often the rule acted: V1/V4 stops moved to -0.5R and later hit; V2 trades whose stop moved
   to break-even; V3 the same after TP2; V4 trades skipped by the live checks; V5 trades closed by
   the time exit.

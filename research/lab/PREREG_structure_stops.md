# Pre-registration: structure stops after each Nested target (2026-12-03)

Written and committed **before any run**. Nothing below is changed after a result is seen; any
deviation is reported as a deviation in `docs/strategies/structure_stops_check_2026-12-03.md`.

## Question (from the owner)

After TP1/TP2/TP3 fill, should the stop move to market structure (the last swing low for a long /
swing high for a short, or the edge of the last consolidation) instead of sitting at break-even
until TP3 and then trailing the 5-candle low/high?

## Fixed setting

- Harness: `research/lab` (`run.py`, fixed `config.json`, pass rule judged at 3 bps). Trade set:
  `dev` (entries 2023-11 to 2025-10), rebuilt from the README recipe. Holdout (2020-01 to
  2023-10) is run only for a variant that passes dev, once per variant.
- Ladder unchanged (baseline TP prices and fractions). Only the stop changes.
- **Scope: Nested trades only** (`stop.families = ["nested"]`). D-line trades replay their own
  baseline exits unchanged in every variant, so they contribute 0 to the paired difference. The
  pass rule still averages over every slot of the set (it is the harness's fixed rule); the
  Nested-only rows are reported too.
- Baselines. The harness baseline for Nested is **no break-even** (its documented assumption about
  live). The owner describes the current live trial as **break-even plus costs after TP1**. That
  rule already exists on the leaderboard as `stop-be-after-tp1` (hash `0a89840ffd74`, dev
  -0.024 R per trade vs the harness baseline). So every variant is reported against both:
  1. **Harness baseline** (no break-even): this is the one the pass rule uses.
  2. **Live trial** (break-even after TP1): descriptive only, paired difference with a 95%
     interval, same slots, same costs. It does not decide pass/fail.

## Common rules for every structure move (fixed numbers)

- A move is evaluated only at the end of a 1-minute bar in which one or more targets filled
  (using the target count after that minute), and it takes effect from the next minute (the
  harness's existing rule for stop moves).
- Candles used: only those of the level timeframe whose close time is <= the end of that minute
  (no look-ahead). ATR = Wilder ATR(14) of the level timeframe at the last closed candle.
  Buffer = 0.1 x that ATR.
- "Beyond the entry": the structure price is strictly on the profit side of the trade's entry
  price (above it for a long, below it for a short).
- "Formed during the trade": every candle that defines the structure opened at or after the
  entry time.
- A new stop is used only when it is strictly on the protective side of the close of the minute
  in which the target filled (below it for a long). Otherwise that candidate level is not
  usable (for swings, the next older qualifying swing is tried; if none, no move).
- Never loosen: the stop only moves in the trade's favour.
- After the last target, the runner trail (lowest low / highest high of the last 5 closed trigger
  candles) works exactly as in the baseline, starting from whatever stop is then in force,
  never loosening.

## Variants (each one candidate, one run on dev)

| Id | Candidate file | Rule |
|---|---|---|
| S1 | `candidates/stop-struct-swing-trade.json` | Break-even plus costs after TP1 (as live). After each filled target (TP1, TP2, TP3): stop to the most recent confirmed swing low (long) / swing high (short) on the trigger timeframe (pivot width 2 = two candles each side, confirmed by closed candles, within the last 120 closed candles), formed during the trade, beyond the entry, minus (long) / plus (short) 0.1 ATR(14). |
| S2 | `candidates/stop-struct-swing-htf.json` | As S1, but the swings and ATR come from the next chart up, 4x the trigger timeframe (15m -> 1h, 30m -> 2h, 1h -> 4h). |
| S3 | `candidates/stop-struct-step-lock.json` | Break-even plus costs after TP1 (as live). After TP2: stop to the TP1 price. After TP3: stop to the TP2 price. No buffer. (A two-target ladder only gets the TP2 step.) |
| S4 | `candidates/stop-struct-range.json` | Break-even plus costs after TP1 (as live). After each filled target: stop just beyond the most recent consolidation on the trigger timeframe: the newest window of 6 consecutive closed candles, formed during the trade, whose high-low span is under 1.5 ATR(14), extended back one candle at a time while the span stays under 1.5 ATR and the candles were formed during the trade; stop = range low - 0.1 ATR (long) / range high + 0.1 ATR (short); the range edge must be beyond the entry. When no such range exists (or its stop is not usable), fall back to the S1 level. |
| S5 | `candidates/stop-struct-no-be-swing-from-tp2.json` | Control for the break-even trial: no break-even after TP1 (stop stays at the initial stop until TP2), then the S1 move after TP2 and after TP3. |

Hypothesis (one sentence, same for S1-S4): trailing the stop to structure formed during the trade
gives back less of the move on trades that reach TP2/TP3 and then reverse, while staying far enough
from price (one structure point plus a buffer) not to cut many winners short.
S5 hypothesis: the break-even after TP1 costs more winners than it saves losers on Nested (as the
existing `stop-be-after-tp1` row suggests), so a structure stop from TP2 on, without break-even,
should beat both the live trial and S1.

## Pass rule (the harness's fixed rule, unchanged)

`config.json` at 3 bps. **Dev**: >= +0.05 R per trade over all slots vs the harness baseline and
better in both historical periods. **Holdout** (only for dev passers, once each): >= +0.05 R per
trade, paired 95% interval above zero, better in >= 3 of 4 periods.
With five variants plus the six earlier candidates, the multiple-testing note from the runner
applies; a single holdout pass is a lead for the live demo, not proof.

## What is reported per variant

From the harness report (3 bps): R per trade vs baseline with the 95% interval, losers fixed vs
winners broken (counts and R), max drawdown, by period and by coin. From a separate read-only
analysis script on the dev set only (it never reads the holdout): the same paired difference vs
the live trial (break-even after TP1); Nested-only difference; and **average R given back from the
peak on winners** = mean over trades with net R > 0 of (best favourable excursion in R while the
trade was open - net R).

## Harness extension

The candidate schema cannot express these rules, so a new `stop.mode = "structure"` is added in a
separate commit with unit tests (authorised by the owner for this task only). It must leave every
existing candidate's hash and every baseline replay unchanged (checked by the existing tests and a
new test). The pass rule, `config.json`, the trade sets and existing leaderboard rows are not
touched.

## Recommendation rule (fixed now)

- Recommend a variant for a live-demo trial only if it passes dev **and** holdout.
- If none passes: recommend keeping the current stop logic, and say which direction (if any) the
  dev numbers point to, labelled as unproven.
- Separately, state whether S5 vs the live trial suggests the break-even after TP1 should end;
  this is descriptive (dev only) unless S5 passes the holdout.

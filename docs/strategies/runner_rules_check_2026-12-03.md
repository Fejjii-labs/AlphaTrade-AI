# Runner rules for Nested trades: a pre-registered check (2026-12-03)

Research only. No production code, setting, env value or deploy was changed, and nothing called
BloFin, Render or Telegram. Branch `claude/lab-runner-rules`. The pre-registration
(`research/lab/PREREG_runner_rules.md`) was committed and pushed (`8260e4a`) before any code change
or run. The runs followed it with no deviations.

## The question

Can the Nested runner keep more of its profit instead of letting a trade reverse on us? Three rules
were tested, each with and without the break-even after TP1:

| | Rule |
|---|---|
| R1 | After the last target, the 15% runner trails the last confirmed swing (2 candles each side) on the chart 4x up, 0.1 ATR(14) buffer, instead of the 5-candle low/high on the trigger chart |
| R2 | Trailing starts right after TP2 fills (not after the last target) for everything still open (TP3 leg + runner), using the same swing trail on the trigger chart. The TP3 order stays |
| R3 | Give-back lock: once the trade's best open profit reaches +2R, the stop never allows giving back more than 50% of it. Whichever is tighter, the lock or the current rule |

## Answer in plain words

**No. None of the three rules keeps more profit, and none passed the dev bar, so the holdout was not
used.**

- **R1 (swing on the bigger chart)** lets runners run further, but they give the extra back. Trades
  that reached TP2 saw a bigger best price (4.6R vs 3.3R), but kept the same (1.49R vs 1.50R).
  Result: no change (−0.002 R per Nested trade).
- **R2 (trail from TP2)** is no change too (+0.002 R per Nested trade). It was worse in the first
  year and better in the second, which is what noise looks like.
- **R3 (give-back lock)** does what it says, but it costs money. It cuts give-back on TP2 trades
  from 1.83R to 1.48R, yet keeps less in total (−0.013 R per Nested trade). It cut 55 winners
  short (−43.7R) to save 7 losers (+12.4R). Many good trades pull back more than half way after
  +2R and then go on to TP2/TP3. The lock throws those away.

The give-back is the price of letting winners run. On these trades, every rule that tightens the
stop after the trade is in profit cuts more winners than it saves.

The one thing that moves the result is again **the break-even after TP1**. Each "-BE" variant
lands within ±0.01 R of the live trial, and each version without break-even beats the live trial
by about +0.02 to +0.04 R per Nested trade. This is the third separate dev measurement pointing
the same way. All the intervals still include zero, so it is **unproven**.

## Setup

- Harness `research/lab`. The dev set was rebuilt from the README recipe from `data.binance.vision`
  candles and matched the recorded one exactly: **1,128 trades, SHA-256 `ef7c37ad19a1`**
  (749 Nested, 379 D-line; entries 2023-11 to 2025-10). One monthly archive was missing on the
  server (HYPE 1-minute and funding, 2025-04). The set still matched, so the recorded build had the
  same gap.
- Costs: BloFin taker 0.06% per side, funding estimate, slippage judged at **3 bps**.
- **Nested only.** D-line trades replay unchanged. The pass rule averages over all 1,128 slots, so
  +0.05 per slot needs about +0.075 R per Nested trade.
- **Two reference points**:
  - the harness baseline (no break-even, 5-candle runner trail), which the pass rule uses;
  - the live trial (break-even plus costs after TP1, `stop-be-after-tp1`), descriptive only.
- The schema could not express these rules, so `stop.mode = "runner"` was added in a separate,
  clearly labelled commit (`f1d651a`) with 13 unit tests. They cover the swing trail (confirmation,
  no look-ahead, short mirror), the trail starting at TP2 with TP3 still open, the 4x chart, the
  lock (from +2R only, from the next minute, short mirror, tighter rule wins), family scope, and
  every earlier candidate hash staying unchanged. All 86 lab tests pass. The pass rule,
  `config.json`, the trade sets and earlier leaderboard rows were not touched (6 rows appended).

## Results (dev, 3 bps, Nested trades)

"Best" = best open profit while the trade was open, in R of the initial risk. "Give-back" = best
minus the net R kept.

| | R per Nested trade [95%] | net R | maxDD (all / Nested) | reached TP2 | TP2: best / kept / given back (R) | reached +1R | of those, ended at or below break-even |
|---|---|---|---|---|---|---|---|
| Harness baseline (no BE) | −0.047 [−0.140, +0.046] | −35.1 | 56.1 / 47.3 | 291 | 3.33 / 1.50 / 1.83 | 376 | 86 (22.9%) |
| Live trial (BE after TP1) | −0.084 [−0.159, −0.008] | −62.6 | 87.7 / 69.4 | 185 | 3.17 / 1.45 / 1.73 | 317 | 0 (0%) |
| R1 | −0.049 [−0.142, +0.045] | −36.4 | 56.2 / 50.5 | 291 | 4.62 / 1.49 / 3.13 | 376 | 86 (22.9%) |
| R1-BE | −0.084 [−0.160, −0.008] | −63.0 | 87.4 / 69.1 | 185 | 4.28 / 1.44 / 2.84 | 317 | 0 (0%) |
| R2 | −0.045 [−0.137, +0.047] | −33.4 | 59.3 / 51.9 | 291 | 3.35 / 1.50 / 1.85 | 376 | 86 (22.9%) |
| R2-BE | −0.082 [−0.157, −0.006] | −61.4 | 88.9 / 70.6 | 185 | 3.27 / 1.45 / 1.82 | 317 | 0 (0%) |
| R3 | −0.060 [−0.148, +0.028] | −45.0 | 68.9 / 57.5 | 276 | 2.92 / 1.44 / 1.48 | 376 | 79 (21.0%) |
| R3-BE | −0.091 [−0.164, −0.018] | −67.9 | 93.4 / 75.1 | 180 | 2.83 / 1.39 / 1.44 | 317 | 0 (0%) |

How to read the last column: without break-even, about 1 in 4 trades that got to +1R ended at or
below break-even. The live break-even removes that entirely, because those trades have banked TP1
and exit at break-even. Even so, the live trial makes less in total: it cuts 118 winners short
(−170R) to save 143 losers (+132R). The R3 lock starts at +2R, too late to help most of these 86
trades (only 7 fewer).

### Pass rule: all 1,128 slots vs the harness baseline

| | R/trade diff [95%] | periods better | losers fixed | winners broken | maxDD base → cand | dev bar |
|---|---|---|---|---|---|---|
| R1 | −0.001 [−0.010, +0.008] | 0/2 | 0 | 162 | 56.1 → 56.2 | FAIL |
| R1-BE | −0.025 [−0.061, +0.011] | 0/2 | 143 | 217 | 56.1 → 87.4 | FAIL |
| R2 | +0.002 [−0.010, +0.013] | 1/2 | 0 | 196 | 56.1 → 59.3 | FAIL |
| R2-BE | −0.023 [−0.059, +0.013] | 0/2 | 143 | 228 | 56.1 → 88.9 | FAIL |
| R3 | −0.009 [−0.026, +0.008] | 0/2 | 7 | 55 | 56.1 → 68.9 | FAIL |
| R3-BE | −0.029 [−0.065, +0.007] | 0/2 | 143 | 145 | 56.1 → 93.4 | FAIL |

### Per Nested trade, vs both references, by period

| | vs baseline [95%] | 2023-11..2024-10 | 2024-11..2025-10 | vs live trial [95%] | 2023-11..2024-10 | 2024-11..2025-10 |
|---|---|---|---|---|---|---|
| R1 | −0.002 [−0.015, +0.012] | −0.003 | −0.001 | +0.035 [−0.020, +0.090] | +0.027 | +0.041 |
| R1-BE | −0.037 [−0.091, +0.017] | −0.029 | −0.043 | −0.001 [−0.009, +0.008] | +0.001 | −0.002 |
| R2 | +0.002 [−0.014, +0.019] | −0.024 | +0.021 | +0.039 [−0.014, +0.092] | +0.006 | +0.063 |
| R2-BE | −0.035 [−0.089, +0.019] | −0.036 | −0.035 | +0.002 [−0.008, +0.011] | −0.006 | +0.007 |
| R3 | −0.013 [−0.039, +0.013] | −0.029 | −0.002 | +0.024 [−0.028, +0.075] | +0.000 | +0.040 |
| R3-BE | −0.044 [−0.098, +0.011] | −0.032 | −0.052 | −0.007 [−0.023, +0.009] | −0.003 | −0.010 |

### Per Nested trade by coin

| | BTC | ETH | HYPE | TAO | ZEC |
|---|---|---|---|---|---|
| R1 vs baseline | +0.004 | +0.003 | −0.019 | −0.006 | +0.000 |
| R2 vs baseline | −0.019 | +0.026 | +0.021 | −0.010 | +0.003 |
| R3 vs baseline | −0.021 | −0.037 | +0.031 | −0.018 | +0.004 |
| R1-BE vs live | +0.009 | +0.007 | −0.007 | −0.000 | −0.011 |
| R2-BE vs live | −0.010 | +0.036 | +0.007 | −0.008 | −0.011 |
| R3-BE vs live | −0.018 | +0.016 | −0.010 | −0.031 | +0.007 |
| Live vs baseline | −0.167 | −0.064 | +0.063 | −0.030 | +0.025 |
| Trades | 113 | 164 | 53 | 217 | 202 |

No coin shows a clear, consistent gain for any rule. The break-even is again most costly on BTC
(−0.167 per trade, the only coin whose interval excludes zero) and slightly helpful on HYPE and ZEC.

## Recommendation

1. **Keep the current runner logic.** Do not adopt R1, R2 or R3. Nothing passed dev, so under the
   pre-registered rule nothing goes to the demo. A tighter give-back lock is not worth trying: R3
   already cuts more winners than it saves.
2. **The money is in the break-even after TP1, not in the runner.** Three separate dev checks now
   say the break-even costs about −0.035 R per Nested trade (about −27R over 749 trades):
   `stop-be-after-tp1`, S5 in the structure-stops check, and R1/R2/R3 with vs without it here.
   It is consistent but not proven: every interval includes zero.
3. **Next step, if wanted:** one pre-registered holdout test of "Nested without break-even after
   TP1" (the existing `stop-be-after-tp1` comparison, inverted). That needs the holdout set built
   (2020-01 to 2023-10). Whether to end the live break-even trial, or change anything in
   production, is the owner's call. This check changes nothing.

## Limits

- **Data stand-ins.** Binance candles stand in for BloFin prices. Funding is an estimate.
- **Exit assumptions.** The harness's Nested exits are an assumption about live.
- **Fixed trade set.** Exits that end earlier or later do not change which later signals the
  one-position rule would block.
- **Bar resolution.** Inside a 1-minute bar the stop is checked first.
- **How "best" is measured.** Best open profit is measured until the trade closes. A rule that
  keeps trades open longer (R1) therefore shows a bigger best and a bigger give-back without
  keeping less. "Kept R" is the fair comparison.
- **Dev only.** 17 distinct candidates have now been tried on dev and 0 on the holdout.
- **Fixed in the pre-registration:**
  - the swing trail may use swings from before the entry (it is a trail, like the 5-candle rule);
  - R2 keeps the swing trail after TP3;
  - the lock uses price excursion from the entry price, ignoring fees.

## Reproduce

```bash
D=/path/outside/repo/lab-data   # built per research/lab/README.md (dev set sha ef7c37ad19a1)
for c in runner-swing-x4 runner-swing-x4-be runner-swing-from-tp2 runner-swing-from-tp2-be runner-giveback-lock runner-giveback-lock-be; do
  backend/.venv/bin/python -I research/lab/run.py --candidate research/lab/candidates/$c.json --set dev --data $D
done
backend/.venv/bin/python -I research/lab/runner_rules_report.py --data $D   # extra metrics
```

Reports: `research/lab/results/{84acc7d4b98e,17d131f9ddee,2ddf88602b84,320a2892c97e,6944c2bac534,355e6435565c}_dev.md`
and `research/lab/results/runner_rules_dev_extra.md`.

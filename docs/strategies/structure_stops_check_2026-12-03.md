# Structure stops after each Nested target: a pre-registered check (2026-12-03)

Research only. No production code, setting, env value or deploy was changed, and nothing called
BloFin, Render or Telegram. Branch `claude/lab-structure-stops`. The pre-registration
(`research/lab/PREREG_structure_stops.md`) was committed and pushed (`4049e77`) before any code
change or run, and the runs followed it with no deviations.

## The question

After TP1/TP2/TP3 fill, should the stop move to structure (the last swing low for a long / swing
high for a short, or the edge of the last consolidation) instead of sitting at break-even until
TP3 and then trailing the 5-candle low/high?

## Answer in plain words

**No, not on this evidence.** Moving the stop to structure after the targets makes almost no
difference to Nested trades, and the one version that acts often (step-lock) is slightly worse.
None of the five variants passed the harness's dev bar, so the holdout was not used.

The reason is mechanical. Most of the position is gone before any structure exists:

- TP1 fills a median of about **5 candles** after entry. A confirmed swing needs a pivot candle
  plus two candles on each side, all after entry. So at TP1 a usable swing exists on only
  **26 of 427** fills on the trigger chart and **1 of 427** on the 4x chart.
- At TP2 (171 fills) a swing exists about a third of the time (62). At TP3 (75 fills) it exists
  about half the time (38). By then only 35% (after TP2) or 15% (after TP3) of the position is
  left, and the 5-candle runner trail takes over within a few candles anyway.

What does move the result is the **break-even after TP1**, not structure (see S5 below).

## Setup

- Harness: `research/lab`, dev set rebuilt from the README recipe from `data.binance.vision`
  candles. The rebuilt set matched the recorded one exactly: **1,128 trades, SHA-256
  `ef7c37ad19a1`** (749 Nested, 379 D-line; entries 2023-11 to 2025-10; no live demo trades yet).
- Costs: BloFin taker 0.06% per side, funding estimate, slippage judged at **3 bps**.
- The rules apply to **Nested trades only**. D-line trades replay unchanged. The pass rule still
  averages over all 1,128 slots (it is the harness's fixed rule), so the Nested-only numbers are
  shown too.
- **Two reference points.** The harness baseline assumes Nested has *no* break-even. The owner
  says the live trial moves the stop to break-even plus costs after TP1. So every variant is shown
  against both:
  - the harness baseline (no break-even), which is what the pass rule uses;
  - the live trial (break-even after TP1, the existing `stop-be-after-tp1` candidate), which is
    descriptive only.
- The schema could not express these rules, so `stop.mode = "structure"` was added in a separate,
  clearly labelled commit (`aa85d82`) with 11 unit tests. Those tests cover no look-ahead, long
  and short, range fallback, the step-lock, family scope, and existing candidate hashes being
  unchanged. All 73 lab tests pass. The pass rule, `config.json`, the trade sets and earlier
  leaderboard rows were not touched (the leaderboard diff is 5 appended rows).

Variants (fixed numbers, as pre-registered):

| | Rule |
|---|---|
| S1 | Break-even after TP1, then after each target: stop to the most recent confirmed swing (2 candles each side) on the trigger chart, formed during the trade, beyond the entry, 0.1 ATR(14) buffer; never loosen |
| S2 | S1 on the chart 4x up (15m→1h, 30m→2h, 1h→4h) |
| S3 | Step-lock: break-even after TP1, TP1 price after TP2, TP2 price after TP3 |
| S4 | Consolidation: beyond the last range of ≥6 candles under 1.5 ATR, 0.1 ATR buffer; else S1 |
| S5 | No break-even after TP1; S1 from TP2 on (control for the break-even trial) |

## Results (dev, 3 bps)

### Pass rule: all 1,128 slots vs the harness baseline (no break-even)

| | R/trade diff | 95% interval | periods better | losers fixed | winners broken | maxDD base → cand | dev bar |
|---|---|---|---|---|---|---|---|
| S1 | −0.024 | −0.060 to +0.011 | 0/2 | 143 | 119 | 56.1 → 87.8 | FAIL |
| S2 | −0.024 | −0.060 to +0.011 | 0/2 | 143 | 118 | 56.1 → 87.6 | FAIL |
| S3 | −0.028 | −0.065 to +0.008 | 0/2 | 143 | 147 | 56.1 → 92.5 | FAIL |
| S4 | −0.023 | −0.058 to +0.012 | 0/2 | 143 | 118 | 56.1 → 86.2 | FAIL |
| S5 | +0.001 | −0.004 to +0.005 | 1/2 | 0 | 7 | 56.1 → 55.8 | FAIL |

S1 to S4 all include the break-even after TP1. Their numbers are almost exactly those of
break-even alone (`stop-be-after-tp1`: −0.024, maxDD 87.7). The structure part adds nearly
nothing on top.

### Against the live trial (break-even after TP1), Nested trades only (749)

| | R/trade diff | 95% interval | net R | losers saved (R) | winners cut short (R) | 2023-11..2024-10 | 2024-11..2025-10 |
|---|---|---|---|---|---|---|---|
| S1 | −0.000 | −0.004 to +0.004 | −0.1 | 0 (0.0) | 1 (−1.4) | −0.003 | +0.002 |
| S2 | +0.000 | −0.000 to +0.000 | +0.1 | 0 (0.0) | 0 (0.0) | +0.000 | +0.000 |
| S3 | −0.006 | −0.020 to +0.007 | −4.6 | 0 (0.0) | 29 (−15.6) | −0.008 | −0.005 |
| S4 | +0.002 | +0.001 to +0.003 | +1.5 | 0 (0.0) | 0 (0.0) | +0.001 | +0.002 |
| S5 | **+0.038** | −0.015 to +0.090 | **+28.3** | 0 (0.0) | 166 (−140.0) | +0.027 | +0.046 |

(Against the live trial, S5's "winners cut short" are live-trial winners that S5 turns into
smaller results. They are outweighed by the live trial's break-even losers that S5 lets run on
to TP2.)

### Give-back on winners and drawdown (Nested only)

| | R/trade | win rate | reached TP2 | avg peak R (winners) | avg R given back from peak (winners) | maxDD |
|---|---|---|---|---|---|---|
| Harness baseline (no BE) | −0.047 | 38.9% | 291 | 3.33 | 1.83 | 47.3 |
| Live trial (BE after TP1) | −0.084 | 57.8% | 185 | 1.99 | 1.32 | 69.4 |
| S1 | −0.084 | 57.8% | 184 | 1.98 | 1.32 | 69.5 |
| S2 | −0.084 | 57.8% | 185 | 1.99 | 1.32 | 69.4 |
| S3 | −0.090 | 57.8% | 185 | 1.80 | 1.14 | 74.2 |
| S4 | −0.082 | 57.8% | 185 | 1.98 | 1.31 | 67.9 |
| S5 | −0.046 | 38.9% | 291 | 3.30 | 1.80 | 47.3 |

Give-back = best favourable excursion in R while the trade was open, minus the net R kept, averaged
over winning trades. S3 gives back the least, but it does so by closing trades earlier, so it
keeps less in total. The break-even trial lowers give-back mainly by turning would-be bigger
winners into small break-even exits (only 185 trades reach TP2 instead of 291).

### By coin (Nested, diff per trade)

| | BTC | ETH | HYPE | TAO | ZEC |
|---|---|---|---|---|---|
| S1 vs live | −0.013 | +0.002 | +0.000 | +0.001 | +0.003 |
| S3 vs live | +0.005 | −0.008 | −0.003 | −0.007 | −0.010 |
| S4 vs live | +0.000 | +0.002 | +0.000 | +0.002 | +0.004 |
| S5 vs live | +0.168 | +0.067 | −0.048 | +0.024 | −0.022 |
| Live vs harness baseline | −0.167 | −0.064 | +0.063 | −0.030 | +0.025 |

## Recommendation

1. **Keep the current stop logic for the structure question.** Do not add structure stops after
   TP1/TP2/TP3. They rarely find a level in time, and when they do they change little.
   Step-lock (S3) is slightly harmful. This follows the pre-registered rule: nothing passed dev,
   so nothing goes to the demo.
2. **Look at the break-even after TP1 instead.** Two separate dev measurements now point the same
   way:
   - `stop-be-after-tp1`: −0.024 R/trade vs no break-even;
   - S5 vs the live trial: +0.038 R per Nested trade, +28 R over 749 trades, better in both
     periods.

   Both 95% intervals cross zero, so this is **unproven, not a finding**. It is worth a proper
   pre-registered holdout test of "no break-even after TP1 on Nested". Ending the live trial, or
   any production change, is the owner's call. This check changes nothing.

## Limits

Binance candles stand in for BloFin prices. Funding is an estimate. The Nested exits are
assumptions about live: the harness baseline has no break-even, while the owner describes the
live trial as having it. The trade set is fixed, so exits that end earlier do not unblock later
signals. Inside a 1-minute bar the stop is checked first. Dev only: 11 distinct candidates have
now been tried on dev and 0 on the holdout. These details were fixed in the pre-registration:
"formed during the trade", a new stop must sit strictly on the protective side of the fill
minute's close, and structure moves are evaluated only when a target fills (not continuously).
A continuously trailing structure stop was not tested.

## Reproduce

```bash
D=/path/outside/repo/lab-data   # built per research/lab/README.md (dev set sha ef7c37ad19a1)
for c in stop-struct-swing-trade stop-struct-swing-htf stop-struct-step-lock stop-struct-range stop-struct-no-be-swing-from-tp2; do
  backend/.venv/bin/python -I research/lab/run.py --candidate research/lab/candidates/$c.json --set dev --data $D
done
backend/.venv/bin/python -I research/lab/structure_stops_report.py --data $D   # extra metrics
backend/.venv/bin/python -I research/lab/structure_stops_diag.py $D            # how often a level exists
```

Reports: `research/lab/results/{434877d9e505,5e80be129058,f1b81ea48562,34e5b9febc16,fc7429c4bd1e}_dev.md`
and `research/lab/results/structure_stops_dev_extra.md`.

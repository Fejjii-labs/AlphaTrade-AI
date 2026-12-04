# Stop after TP1: five variants (4 Dec 2026) - NOT RUN

**Short answer: there are no results tonight.** The five variants are pre-registered, the lab can now
express all five, and the code that adds them is tested. None of them was run, because this session
did not have the market data the lab needs and tonight's rules did not allow downloading it.

Owner request (4 Dec): "I don't want a winning trade to turn into a losing trade."

## What happened

1. **Pre-registration first.** The five variants, with fixed numbers, how each one treats Nested
   and D-line, and every metric to report, are in
   `research/lab/PREREG_stop_after_tp1_2026-12-04.md`. It was committed and pushed before any code
   change.
2. **Lab extension (owner-authorised for tonight).** Three new stop rules and one ladder option were
   added to `research/lab/schema.py` and `research/lab/replay.py` in a separate commit labelled
   "HARNESS EXTENSION", with unit tests (`research/lab/tests/test_stop_after_tp1.py`). Checks:
   - every candidate already on the leaderboard keeps the same hash (existing test);
   - 1,200 random made-up trades replayed under every existing stop rule give exactly the same
     result before and after the change;
   - full lab test suite: 156 passed. Lint: clean.
3. **Candidates written** (`research/lab/candidates/`), plus a read-only metrics script
   (`research/lab/stop_after_tp1_report.py`) that computes the numbers you asked for (tested on
   made-up results).
4. **Runs: blocked.** The lab replays each trade on 1-minute Binance candles. That data folder lives
   outside the repository (`klines/`, `klines1m/`, `funding/`, `trades/`, dev set `ef7c37ad19a1`)
   and is rebuilt from `data.binance.vision` when a session needs it. This container had no copy, and
   tonight the only network use allowed was `git`. So no dev run, no holdout run and no leaderboard
   row. I did not run any approximation instead.

## The five variants (as registered)

| | Candidate (hash) | Rule |
|---|---|---|
| V1 | `stop-minus-half-after-tp1` (`18708def3f27`) | After TP1, stop to entry - 0.5R. Never loosened. |
| V2 | `stop-be-on-close-beyond-tp1` (`daba30bbfd27`) | After TP1, original stop stays until a trigger-chart candle (the TP1 candle or later) closes beyond TP1; then break-even plus fees from the next minute. |
| V3 | `stop-be-after-tp2` (`7304a45b2eae`) | Nothing after TP1; break-even plus fees once TP2 fills. |
| V4 | `tp1-30-minus-half` (`de16af02ff50`) | TP1 leg 30%, TP2 leg 15 points smaller (15/50/20/15 -> 30/35/20/15; two-target ladders 15/70/15 -> 30/55/15), and V1's -0.5R stop after TP1. The live pre-trade checks still apply; a refused trade counts as skipped. |
| V5 | `tp2-time-exit-12` (`387827137337`) | After TP1, if TP2 has not filled by the close of the 12th trigger candle after the TP1 candle, close the rest at the next candle's open. |

## One thing to know before reading the results

You asked for the comparison against the harness baseline with **break-even OFF, as live**. That is
true for **Nested** trades only. For **D-line** trades the harness baseline moves the stop to
break-even after TP1 (that is how the D-line baseline was built, and the baseline is not edited).
So on D-line:
- V1 to V4 **replace** that break-even with their own rule (V1 and V4 give the trade more room than
  the D-line baseline, down to -0.5R);
- V5 **keeps** the D-line break-even and only adds the time exit.

If D-line is in fact running with break-even OFF live, the D-line comparisons will need that read in.

## What to expect (earlier evidence only, not tonight's)

The closest earlier test, moving to break-even right after TP1 on all trades
(`stop-be-after-tp1`), was worse than the baseline on dev: -0.024 R per trade, interval -0.060 to
+0.011, worse in both periods. Not proven, but it suggests that tight protection right after TP1
cuts more winners than it saves losers. V1 to V5 are softer versions of that idea, which is what
they are meant to measure.

## Report for each variant

Not available: none was run. When a session with the data runs them, the harness report gives R per
trade with its interval, by period and by coin; `stop_after_tp1_report.py` adds, for all / Nested /
D-line: R per trade with its 95% interval, the winners-turned-losers count (reached TP1, ended net
negative) baseline vs variant, and the baseline TP2/TP3 trades the variant closed early with the R
that cost.

## How to run them (a session that has the data folder)

```bash
D=/path/outside/repo/lab-data   # built per research/lab/README.md (dev set sha ef7c37ad19a1)
for c in stop-minus-half-after-tp1 stop-be-on-close-beyond-tp1 stop-be-after-tp2 tp1-30-minus-half tp2-time-exit-12; do
  backend/.venv/bin/python -I research/lab/run.py --candidate research/lab/candidates/$c.json --set dev --data $D
done
backend/.venv/bin/python -I research/lab/stop_after_tp1_report.py --data $D   # extra metrics
# holdout: only for a variant whose dev line says PASS, once:
# backend/.venv/bin/python -I research/lab/run.py --candidate research/lab/candidates/<id>.json --set holdout --data $D
backend/.venv/bin/python -I research/lab/export_web.py
```

## Limits

Binance candles stand in for BloFin prices; funding is an estimate; the baseline exits are an
assumption about the live settings; 1-minute bars decide the order inside a minute (stop first).
With 26 candidates on dev, a single later holdout pass would be a lead for the live demo, not proof.

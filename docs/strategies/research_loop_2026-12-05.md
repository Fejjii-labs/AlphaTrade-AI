# Nightly trade-lab loop, 5 Dec 2026: entries and target placement on trade set v2

Research only. No production code, setting or env value changes. No BloFin, Render or Telegram
calls. Network use: `git`, plus public candles and funding from `data.binance.vision` to build the
data folder. Set: dev v2 `ceb1939b66e6` (791 trades). Holdout v2 `481647ac3bc4` is locked.
Config `70c8b0e23495`. There were no owner ideas tonight, so N = 3.

## 1. Pre-registration (committed and pushed before any run)

### What the brief asked for, and what the lab can express

The brief suggested three directions. I checked each one against the frozen candidate schema
(`research/lab/schema.py`, `replay.py`). Agents may not edit either file (AGENT_LOOP rule 1).

| Suggested idea | Expressible? | Why |
|---|---|---|
| Minimum TP1 to TP2 gap: skip a higher-timeframe swing less than about 0.3 to 0.5R beyond TP1 | **No** | `tp` is either the stored ladder, a fixed-R ladder, or "nearest swing clamped to [min_r, max_r] **from the entry**". No rule looks at the distance between two targets or skips one level for the next. |
| First-level ladder against the 1:1 planned reward:risk check | **Only partly** | The trades the check refused are not in the set: the build removed them (1,314 Nested signals failed the pre-trade checks). The set is fixed, so the lab cannot score them. It can test the other side: replace the level-based ladder with one that always clears the check. That is candidate 3. |
| Entry-distance cap past the break level (about 0.5R), or a retest entry | **No** | Trades carry entry, stop and ladder, but the schema has no field for the break level and no entry rule. The entry is always the next candle's open. |

I did not run approximations of these ideas. Section 4 lists what the harness would need.

### The three candidates (fixed numbers, one change each)

All are judged by the fixed rule in `config.json`, at 3 bps: dev needs at least +0.05R per trade
and must be better in both historical periods. The holdout runs only for a dev-passer, once.

1. **`filter-opposing-level-1r`** (existing file, unchanged, hash `e94b33edfcc4`). Tried only on
   set v1 (+0.023R per trade [-0.036, +0.081], did not pass). Re-run on v2, which counts as a new
   trial. Entry filter: skip a trade when the nearest confirmed 4h swing level ahead is closer
   than 1R. Hypothesis: these trades have no room to reach TP2. The diagnostics show the trades
   with a 1h level under 1R ahead net -13.3R on 462 trades. Expectation: weak. Filters are
   credited only for the net R they remove, and the worst diagnostic buckets are too small to
   reach +0.05R per trade.
2. **`tp-swing-1h-bounded`** (existing file, unchanged, hash `51d3284f235c`). Tried only on
   set v1 (+0.010 [-0.054, +0.075], did not pass). Re-run on v2, a new trial. Target placement:
   each target goes to the next confirmed 1h swing beyond the previous one, between 0.75R and 3R
   from the entry. The live pre-trade checks stay on, so a ladder that fails them skips the trade.
3. **`tp-fixed-075-15-3`** (new, hash `cedda95ecee3`). Target placement: every trade gets TP1
   0.75R, TP2 1.5R, TP3 3R with fractions 15% / 50% / 20%, plus a 15% runner. The baseline stop
   rules stay. The planned reward is 0.1125 + 0.75 + 0.6 = 1.46R, so the 1:1 check never
   decides. Hypothesis: the first-level ladder often puts TP2 only a little beyond TP1, or far
   away where price rarely gets. A fixed 1.5R TP2 should bank more on the 133 baseline trades
   that reach 0.75R to 1.5R and then lose. Risk: it also caps D-line's structure targets, and
   D-line is the positive family (+20.1R).

Not tested, as the brief asked: runner rules and stop moves after TP1.

## 2. Results

(filled in after the runs)

## 3. Holdout

(filled in after the runs)

## 4. Open points for the owner

(filled in after the runs)

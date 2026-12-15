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

## 2. Results (dev v2, 791 trades, 3 bps)

**Short answer: none of the three passed.** The best result is +0.028R per trade, against a bar
of +0.05R, and only in one of the two years. The baseline earns +0.005R per trade on these trades.

The data folder was rebuilt from `data.binance.vision` and gave the registered fingerprint
`ceb1939b66e6` (791 trades, 14,414 raw signals). The runs therefore used the same trades as
every earlier v2 row.

| Candidate | Difference per trade [95%] | First year / second year | Trades kept | Losers fixed / winners broken | Dev bar |
|---|---|---|---|---|---|
| `filter-opposing-level-1r` | **+0.028 [-0.042, +0.097]** | +0.081 / -0.010 | 365 of 791 | 273 skipped (+279.3R) / 153 skipped (-257.6R) | fail |
| `tp-swing-1h-bounded` | -0.015 [-0.089, +0.060] | -0.003 / -0.023 | 622 of 791 | 152 (+124.8R) / 148 (-257.5R) | fail |
| `tp-fixed-075-15-3` | -0.036 [-0.076, +0.003] | -0.041 / -0.033 | 791 | 109 (+55.2R) / 161 (-124.7R) | fail |

### What each one tells us

1. **Skipping trades with a 4h level less than 1R ahead** helps a little in total but is not a
   rule to adopt. It drops 54% of trades, and the gain is the small difference between two large
   numbers (+279R of losses avoided, -258R of wins given up). All of the gain is in the first
   year (+26.5R). The second year is slightly worse (-4.7R). By coin, ZEC (+25.4R) and HYPE
   (+10.6R) carry it; TAO (-10.8R) and BTC give some back. On set v1 it was +0.023 and better
   in both years. On v2 the size is about the same, but it no longer holds in both years.
2. **Targets at the nearest 1h swings** hurt, mainly on D-line (-0.120R per D-line trade). Nearer
   targets often fail the 1:1 planned reward check. 169 trades were skipped for that, 91 of them
   among the 144 D-line trades. This answers part of the brief's "first level against the 1:1
   check" question. Nearer, level-based targets and the 1:1 check do work against each other:
   the check throws out a fifth of the trades, and the trades it keeps do not do better.
3. **A fixed ladder 0.75R / 1.5R / 3R** wins more often (41.7% against 37.2%) but earns less
   (-28.5R in total). Capping TP2 at 1.5R cuts big winners more than it saves faded trades.
   D-line again pays the most (-0.114R per trade). This is the clearest result tonight: the
   level-based TP2 and TP3 of the live ladder earn their place. Moving them to fixed, nearer
   prices costs money in both years.

The common thread: the live targets look about right. Every change that brought targets nearer
lost R, mostly on D-line. The one idea that helped is an entry filter, and it is not stable.

## 3. Holdout

**Not run.** No candidate passed dev, so the locked holdout v2 was never built in this data
folder, opened or run. Holdout trials so far: 0. Dev trials so far: 43 (27 distinct candidates,
17 on dev v2).

## 4. Open points for the owner

1. **The brief's three ideas need harness changes before they can be tested.** These are
   owner or maintainer changes, so they get a new pre-registration and are not done here:
   - *Minimum TP1-to-TP2 gap:* a `tp` option that skips a level closer than X R beyond the
     previous target and takes the next one. This needs the trade's own list of higher-timeframe
     swing candidates, or a recomputation in `replay.py`.
   - *Entry-distance cap past the break level:* `build_trades.py` would need to store the break
     level on each trade, and the schema would need a filter on (entry - break) / risk.
   - *Retest entry:* a new entry model (a limit order at the break level with a timeout). This
     changes which trades exist, so it is close to a new trade set, not a candidate.
   - *Trades the 1:1 check refused:* scoring them needs a set built without that check, which is
     a new set version.
2. **A test now fails because of tonight's (legitimate) re-run.**
   `research/lab/tests/test_export_web_runs.py::test_an_older_run_of_a_rerun_candidate_gets_no_file`
   copies the real leaderboard and assumes the candidate in its first row
   (`filter-opposing-level-1r`) has only one earlier run. The re-run on v2 gives it a second run.
   187 of 188 lab and export tests pass. The test passes on `main`. Agents may not edit tests,
   so it is left for the maintainer. Fix it before merging this branch.
3. Old candidates still not re-run on v2: `filter-trend-4h`, `legs-front-loaded`,
   `stop-be-at-1r`, the three "-be" runner twins and the 3 Dec exit ideas. The 4h-trend
   diagnostic on v2 points the wrong way (against-trend trades net +4.5R, with-trend -4.1R), so
   re-running `filter-trend-4h` is unlikely to help.

## Limits

These are the same as in `research/lab/README.md`. Binance candles stand in for BloFin prices,
funding is an estimate, and one-minute bars decide the order inside a minute. The sets are fixed,
so a target change does not change which later signals the one-position rule would have blocked.
The only data is dev: 2023-11 to 2025-10, five coins.

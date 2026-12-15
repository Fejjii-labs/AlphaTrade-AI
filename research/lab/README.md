# Trade lab: a testing harness for losing trades

Research only. It changes no production code, setting or env value, and it calls no LLM, no API,
no exchange and no network (apart from the existing market-data download, `data.binance.vision`).
An agent (or a person) proposes one small rule change as a JSON file; the harness replays every
trade of a fixed set with it, scores it against the live-rules baseline, and logs the attempt on a
leaderboard. The loop an agent follows is in `AGENT_LOOP.md`.

```
python -I research/lab/run.py --candidate research/lab/candidates/<file>.json --set dev|holdout --data <dir>
```

## Files

| File | Role |
|---|---|
| `config.json` | The fixed rules: sets and periods, slippage levels, the dev and holdout pass rules, what the baseline does after TP1 (`baseline_rules`) and the entry rules the sets are built with (`trade_set_rules`). Never edited by agents; its SHA-256 is on every leaderboard row. Changes are owner decisions, listed under "Config history". |
| `trade_sets.json` | The register: per set version the SHA-256 and the trade counts of each set (counts only, never an outcome), and per config SHA its config, baseline and set version. The runner refuses a set that is not the registered one; `export_web.py` labels every run from it. Maintainer only. |
| `run.py` | The runner. Replays every trade (winners and losers) at 0 / 3 / 5 bps, writes `results/<key12>_<set>.json` + `.md`, appends one leaderboard row. `<key12>` is the candidate hash for rows under config version 1 and, from version 2, the first 12 hex digits of SHA-256(`<candidate hash>:<config sha12>`) (`store.result_stem`), so re-running an unchanged candidate after a config change keeps the earlier file. |
| `replay.py` | The replay engine (1-minute bars, fees, slippage, funding, stop rules, ladders) and the closed-candle features. |
| `schema.py` | The candidate schema, validation and the behaviour hash. |
| `stats.py` | Paired difference with a 95% interval, drawdown, losers fixed, winners broken, breakdowns. |
| `detail.py` | Per-trade detail of a run for the web app's comparison charts: the 50 baseline losers the candidate improved most and the 50 baseline winners it hurt most, with levels and fills. Written by `run.py` as `results/<key12>_<set>_detail.json` for unlocked sets only (never the holdout). Display only: it does not feed the score, the result file, the leaderboard or the hash. |
| `backfill_detail.py` | Adds that detail file to an older dev run, only when an offline replay reproduces the stored result exactly (same hash, set SHA, config SHA and `levels`). Never logs a row, never rewrites a result, refuses a locked set. |
| `store.py` | Leaderboard, holdout lock, trade-set integrity (manifest), pass rule. |
| `losers.py` | Baseline losing-trade diagnostics on dev (`results/losers_dev_v2.md` for set version 2; `losers_dev.md` is the version 1 record). Read before proposing. |
| `trade_set_v2_report.py` | Dev v1 against dev v2: trade counts, the baseline per family, timeframe and coin, and the re-test table (`results/trade_set_v2_dev.md`). Never opens the holdout. |
| `dline_window_check.py` | Counts how many dev D-line trades the live scan window (256 trigger candles) reproduces. Report only. |
| `signals.py` | Trade sets, step 1: raw signals from the bot's own detectors (Nested 15m/30m/1h, D-line 1h). Needs the backend on the path. |
| `entry_detail.py` | Entry extension, step 1 (`PREREG_entry_targets_2026-12-06.md`): what the bot's detector saw at each signal (break level, confirmation close, structure prices), checked against the stored signal. Needs the backend on the path. Writes `<data>/signal_detail/`. |
| `build_entry.py` | Entry extension, step 2: the two companion files of a set, `<set>_entry.json` (entry detail per trade id) and `<set>_refused_rr.json` (the signals the live 1:1 planned-reward check refused). It repeats the set build and writes nothing unless the registered fingerprint is reproduced. Counts only. Maintainer only. |
| `entry_targets_report.py` | The comparison table of the 6 Dec entry and target candidates from their stored dev results (`results/entry_targets_dev.md`). Never opens the holdout. |
| `build_trades.py` | Trade sets, step 2: builds `<data>/trades/dev_v2.json` / `holdout_v2.json`, `manifest.json` and a counts-only `<set>_build.json`, with the entry rules in `config.json` `trade_set_rules`. Maintainer only. |
| `export_live.py` | Exports live demo trades from the journal. Run by the owner against a DB URL. |
| `export_web.py` | Writes the web app's Research lab data (`frontend/src/lib/research-lab/research-lab.json`) from `leaderboard.csv`, `config.json` and `candidates/`, and one small per-run file for the Results comparison charts (`frontend/public/research-lab/runs/<key12>_<set>.json`, the name of the stored result: breakdowns from the stored result, trade lists from the detail file; nothing for the holdout). Run after every run; `backend/tests/test_research_lab_web_export.py` fails when it is stale. |
| `candidates/` | One JSON file per candidate. |
| `idea_links.json` | Owner ideas from the app: candidate id -> idea id, or a list of idea ids when several ideas share one candidate (the schema rejects extra candidate keys, so the link lives here). |
| `idea_outcomes.json` | Append-only: owner ideas the lab could not express (`not_expressible`). |
| `leaderboard.csv` | Every run, dev and holdout. The number of rows per set is the number of trials. |
| `JOURNAL.md` | One short note per attempt, appended by the agent. |
| `tests/` | Fixtures for the replay maths, no look-ahead, holdout lock, leaderboard, schema. |

## Data (outside the repo)

`--data <dir>` holds untrusted CSVs and the built sets. Keep it outside `research/` and `backend/`.

```
<dir>/klines/     <SYMBOL>-<15m|30m|1h|2h|4h>-<YYYY-MM>.csv    (research/backtests/download_klines.py)
<dir>/klines1m/   <SYMBOL>-1m-<YYYY-MM>.csv
<dir>/funding/    <SYMBOL>-fundingRate-<YYYY-MM>.csv            (optional; funding is then included)
<dir>/signals/    written by signals.py
<dir>/trades/     dev_v2.json, holdout_v2.json, manifest.json   written by build_trades.py
<dir>/signal_detail/   written by entry_detail.py (the entry extension)
<dir>/trades/     dev_v2_entry.json, dev_v2_refused_rr.json, holdout_v2_entry.json,
                  holdout_v2_refused_rr.json                     written by build_entry.py
```

Build the sets (maintainer, once; from `backend/` so that `app` imports):

```bash
D=/path/outside/the/repo/lab-data
python3 ../research/backtests/download_klines.py $D/klines   BTCUSDT,ETHUSDT,ZECUSDT,TAOUSDT,HYPEUSDT 15m,30m,1h,2h,4h,1d 2023-09 2025-12-01
python3 ../research/backtests/download_klines.py $D/klines1m BTCUSDT,ETHUSDT,ZECUSDT,TAOUSDT,HYPEUSDT 1m 2023-09 2025-12-01
python3 ../research/backtests/download_klines.py $D/funding  BTCUSDT,ETHUSDT,ZECUSDT,TAOUSDT,HYPEUSDT funding 2023-09 2025-12-01
# signals: one process per (coin, family, timeframe, 6-month chunk); ~0.5 to 3 min each
PYTHONPATH=src .venv/bin/python ../research/lab/signals.py $D BTCUSDT nested 15m 2023-11-01 2024-05-01
PYTHONPATH=src .venv/bin/python ../research/lab/signals.py $D BTCUSDT dline 1h 2023-11-01 2024-05-01
# ... repeat for every coin / timeframe / chunk, then:
python -I ../research/lab/build_trades.py --data $D --set dev
python -I ../research/lab/losers.py --data $D
```

The exact commands for the version 2 sets are in `AGENT_LOOP.md`, "Building DATA". The holdout set
needs candles from 2020-01 (the first month in the archive; ZEC from 2020-02) for BTC, ETH and ZEC
(TAO and HYPE have no history there); a nightly session builds it the same way with
`--set holdout` only when a candidate has passed dev. `build_trades.py` writes each set's SHA-256
into `manifest.json`; the runner refuses a set that no longer matches it, and from config version
3 also a set whose SHA-256 is not the one registered in `trade_sets.json`, so a rebuilt folder has
to reproduce the set exactly. Live demo trades: the owner runs `export_live.py` against a DB URL (see its
docstring) and merges the file with `build_trades.py --set dev --live live_trades.json`.

## Trade sets

- **Historical** (set version 2, the current one): the bot's own `detect_nested` and
  `detect_dline_live` signals, market entry at the next candle's open, then the live entry rules
  (`config.json` `trade_set_rules`, read from the live code and the staging settings on
  2026-12-05; `PREREG_trade_set_v2_2026-12-05.md`):
  - Nested: 15m, 30m, 1h; stage N2 and later; 15m only with the 4h trend (last closed 4h close
    against its EMA-50 over the last 150 candles; fewer than 150 closed 4h candles, as when a coin
    is newly listed, = unknown = no trade); TP2/TP3 swings from the 256
    trigger candles the bot reads, grouped four at a time into the chart 4x up.
  - D-line: 1h; reward to TP2 at least 2x risk; stop at least 1.5% of the entry away.
  - Both: the live pre-trade checks (`bt3y_common.live_checks`); one open position per coin
    across both families, judged with the baseline exits.
  Each trade stores its baseline ladder, stop and baseline R at 0 / 3 / 5 bps (`recorded_r`).
- **Live demo**: entry, stop, targets, fills and result from the journal (`export_live.py`);
  `actual_r` keeps the realised R. They are replayed on candles like any other trade, in a
  report-only period (`live-demo`) that does not count for the pass rule.
- **Baseline** = the live rules. Nested: TP1 0.75R (15%), TP2 50% / TP3 20% at the first of the
  measured move or 4x higher-timeframe swing, no break-even, 15% runner trails 5 candles. D-line:
  the detector's ladder (TP1 15% halfway to the structure extreme, TP2 50% at the structure
  extreme, TP3 20% at the latest higher-timeframe swing beyond TP2, or TP2 70% without one), no
  stop move after any target, 15% runner trails 5 candles after the last target. The ladder is
  stored on each trade (`build_trades.py`); the stop rule after TP1 is `config.json`
  `baseline_rules`, which overrides the `be` flag stored on the trade. Checked against the live
  code and the staging settings on 2026-12-05 (`docs/strategies/dline_baseline_retest_2026-12-05.md`).
- Sets: `dev` = entries 2023-11 to 2025-10 plus live demo trades. `holdout` = 2020-01 to 2023-10,
  locked.

## The current sets (version 2, built 2026-12-05)

- **Dev** `ceb1939b66e6...`: 14,414 raw detector signals (BTC, ETH, ZEC, TAO, HYPE; TAO from 2024-04,
  HYPE from 2024-11) gave 791 trades: 647 Nested and 144 D-line (Nested 15m 263,
  30m 243, 1h 141; D-line 1h 144). Baseline at 3 bps: net +4.2R, +0.005R per trade (Nested -15.8R, D-line +20.1R)
  (`results/trade_set_v2_dev.md`). No live demo trades are in it (`export_live.py` has not been run).
- **Holdout** `481647ac3bc4...`: 980 trades (BTC, ETH, ZEC): 767 Nested and 213 D-line.
  Built so that a dev-passer can be confirmed at once; **never run and never read**: only its
  fingerprint and counts are known (`trade_sets.json`). It is opened by `run.py --set holdout`
  only, once per candidate that passed dev under the current config.

## Companion files of the sets (the entry extension, 2026-12-06)

Owner-approved (`PREREG_entry_targets_2026-12-06.md`; report
`docs/strategies/entry_targets_2026-12-06.md`). The sets above are unchanged: same files, same
fingerprints, same config. Two more files sit next to each set, built for exactly that set and
registered in `trade_sets.json` under `sets.<name>.companions` with their own SHA-256:

| File | Fingerprint (12) | What it holds |
|---|---|---|
| `dev_v2_entry.json` | `0482c9fc6b34` | Per trade id of dev v2 (791): `break` (the level the confirmation candle closed beyond), `close` (that candle's close); Nested also `levels` (the measured move and the 4x-chart swings the ladder is built from, before the 1:1 check) and `anchor`; D-line `extreme` (the structure extreme) and `attempt`. |
| `dev_v2_refused_rr.json` | `6f09cac1c2ff` | 1,251 Nested signals (15m 567, 30m 440, 1h 244) that passed every entry rule of the set and were refused only by the live 1:1 planned-reward check, as trades with their first-level ladder and the same detail. No result is stored. 704 of them have a TP2 less than 0.3R beyond TP1. |
| `holdout_v2_entry.json` | `86271704a271` | The same for holdout v2 (980). Never read outside `run.py --set holdout`. |
| `holdout_v2_refused_rr.json` | `9471904bc3e1` | 1,701 signals. Locked with the holdout. |

- A run reads them only when its candidate uses one of the four entry-extension keys (schema table
  below). Every other candidate runs exactly as before; the files need not exist for it.
- `store.load_companion` refuses a file that does not match the manifest, is not the registered
  one, or was not built for the set being run. It is called after the set is loaded, so the
  holdout lock comes first.
- The baseline never takes a refused signal. A candidate that admits them (`planned_reward`, or
  `tp2_min_gap_r` with `admit_refused`) gets one more slot per admitted signal, with 0 R on the
  baseline side. One position per coin is applied in entry order with the candidate's own exits:
  an admitted trade is not taken while a position is open on the coin, and a trade of the set is
  not taken while an admitted trade is open (`run.admit_refused`). The leaderboard row keeps the
  fingerprint of the set; the result file carries the companion fingerprints (`extension`) and
  the admitted trades on their own (`by_slot`).
- Where the values come from: the bot's own detectors (`entry_detail.py`) and the lab's copy of
  the live checks; `build_entry.py` cites the live file and line of each, and
  `tests/test_entry_extension.py` fails when one of those lines moves or the lab's planned-reward
  check and first-level ladder stop agreeing with the live functions.

## Trade set history

A set is fixed once built. A new set version is an owner decision: new files, new fingerprints,
a new config version. Earlier sets, rows and result files are never edited or deleted;
`results/V1_RECORD.sha256` pins every result file that existed before version 2.

| Set version | Fingerprints (12) | Built | Rules |
|---|---|---|---|
| 1 | dev `ef7c37ad19a1` (1,128 trades: 749 Nested, 379 D-line); holdout never built | 2026-12-03 | Nested 15m/30m/1h stage N2+, D-line 1h with reward to TP2 at least 2x risk, live pre-trade checks, one position per coin **and family** (D-line overlaps judged with break-even after TP1), Nested TP2/TP3 swings from the last 120 candles of the 4x chart. Net -16.0R at 3 bps with the live exits (Nested -35.1R, D-line +19.1R). |
| 2 | dev `ceb1939b66e6` (791 trades); holdout `481647ac3bc4` (980 trades, locked) | 2026-12-05 | Owner-approved (`PREREG_trade_set_v2_2026-12-05.md`). Adds the live entry rules version 1 did not apply: D-line stop at least 1.5% away (removed 303 of 514 dev D-line signals), Nested 15m only with the 4h trend, Nested TP2/TP3 swings from the 256 trigger candles the bot reads, one position per coin across both families with the live exits. Report: `docs/strategies/trade_set_v2_2026-12-05.md`. |

The first build of version 2 (dev `deda70d865ee`, holdout `5e48eeb3d089`, config `6865e4e3e92f`)
allowed Nested 15m with 51 to 149 closed 4h candles; live needs 150. It was rebuilt before merge
and before any holdout use (`trade_sets.json` `superseded`); its 14 dev rows never reached `main`.

On the web page every run carries a small label, "Set v1 · baseline v2" for example
(`export_web.py`, from `trade_sets.json`): the set version, and the baseline version (1 = D-line
break-even after TP1, 2 = the live exits).

## Config history

`config.json` is fixed for agents. A change is an owner decision; it gets a new `version`, and
its SHA-256 (first 12 hex digits on every leaderboard row) separates the rows before and after.
Rows and result files logged under an earlier config are never edited or deleted: they stay as
the record under that config. Candidate hashes cover the candidate only, so an unchanged candidate
keeps its hash across configs; from version 2 its result files are named by candidate and config
together (see `run.py` above). The holdout lock only accepts a passing dev row under the
**current** config, so a pass under an earlier config does not unlock anything.

| Version | SHA-256 (12) | Since | What changed |
|---|---|---|---|
| 1 | `841c1e7f54cd` | 2026-12-03 | First version. D-line baseline assumed break-even after TP1 (the flag stored on each trade). |
| 2 | `21aa7b93c4b2` | 2026-12-05 | Owner-approved (`PREREG_dline_baseline_retest_2026-12-05.md`). New `baseline_rules`: D-line no longer moves the stop after TP1, as live (`GOVERNED_DEMO_LADDER_BREAKEVEN=false` applies to every demo ladder). Nested pinned to the same (no change in behaviour). Sets, periods, slippage and the pass rule unchanged. |
| 3 | `70c8b0e23495` | 2026-12-05 | Owner-approved (`PREREG_trade_set_v2_2026-12-05.md`). Trade set version 2: `sets.*.file` = `dev_v2.json` / `holdout_v2.json` with `set_version` 2, and the new `trade_set_rules` block that `build_trades.py` reads. Baseline exits, periods, slippage and the pass rule unchanged. |

`results/losers_dev.md` and the earlier `*_dev_extra` reports were written under config version 1;
`stop_after_tp1_dev_extra_v2.*` under version 2. All of them are on set version 1.

## Candidate schema (JSON, one change each)

Unknown keys are errors. Everything omitted means "same as baseline". The hash covers behaviour
only (not `id` or `hypothesis`).

| Field | Values |
|---|---|
| `id` | letters, digits, `-`, `_` (1-60) |
| `hypothesis` | one plain-words sentence (>= 10 chars) |
| `tp` | `{"mode":"baseline"}` (default); `{"mode":"fixed_r","r":[1,2,3]}` (1-3 ascending R multiples); `{"mode":"swing","tf":"trade\|1h\|4h","min_r":0.5,"max_r":4}`: each target is the nearest confirmed swing level beyond the previous target (closed candles only, pivot width 2), clamped to `[min_r, max_r]` R from entry, `max_r` when no level exists |
| `legs` | 1-3 fractions summing to <= 1 (the runner is the rest). With `fixed_r` the length must match `r`. Without `legs`, the baseline fractions are merged or split to fit the number of targets |
| `stop` | `{"mode": "baseline\|none\|be_after_tp1\|minus_half_r_after_tp1\|be_at_r", "x": 1.0}` (`baseline` = the family's rule in `config.json` `baseline_rules`); `x` only with `be_at_r`. Break-even = entry plus the round-trip fee. A stop move takes effect from the next minute. `be_at_r` acts only before the last target fills |
| `stop` (runner) | `{"mode":"runner","be_after_tp1":false,"trail":"candles\|swing","trail_tf":"trade\|x4","trail_from":"last\|tp2","lock":false,"families":[...]}` (`PREREG_runner_rules.md`): `swing` trails the newest confirmed swing (pivot 2, last 120 closed candles, 0.1 ATR(14) buffer) on the trigger chart or the chart 4x up, at every trigger-candle close, from the last target or from TP2; `lock` keeps 50% of the best open profit once it reached +2R. Fixed numbers live in `replay.py` |
| `filters.trend_4h` | `true`: only trade with the last closed 4h close vs its EMA-50 (unknown = skip) |
| `filters.vol_pct` | `{"min":0,"max":100}`: percentile of the last closed 1h ATR%(14) among the previous 720 closed 1h bars (unknown = skip) |
| `filters.hours_utc` | `{"allow":[...]}` or `{"deny":[...]}`, hours 0-23 of the signal time |
| `filters.min_opposing_level_r` | `{"tf":"trade\|1h\|4h","min_r":1.0}`: skip when the nearest confirmed swing level ahead is closer than `min_r` R |
| `skip` | lists to exclude: `symbols`, `families` (`nested`, `dline`, `live`), `timeframes`, `directions` (`long`, `short`), `stages` |
| `enforce_live_checks` | default `true`: a changed ladder must pass the live pre-trade checks, else the trade is skipped |
| `tp2_min_gap_r` | entry extension. A number of R (0.05-5): a ladder level less than that beyond TP1 is not used as TP2; the next level is (TP1 + 1R when none is left). With `"admit_refused": true` the rule is applied before the 1:1 check, as live would: a refused signal is taken when the rule changes its ladder and the new ladder passes the live checks |
| `entry` | entry extension. `{"max_break_distance_r": 0.5, "beyond": "skip"}`: skip a trade whose confirmation candle closed more than that many R past the break level. `{"max_break_distance_r": 0.5, "beyond": "retest", "retest_bars": 4}`: for such a trade, a limit entry at the break level that rests for `retest_bars` trigger candles (1-24); no fill = no trade; the ladder is rebuilt from the fill, the maker fee and no slippage apply to the entry, R is measured on the new risk |
| `planned_reward` | entry extension. `{"reference": "next_level"}`: a signal the live 1:1 check refused is taken, with its first-level ladder unchanged, when the check passes with the next level in place of the first-level TP2 |

| `tp3_cap_r` | owner-confirmed exit study of 8 Dec 2026 (`PREREG_exit_study_2026-12-08.md`). A number of R (0.5-20): on the trade's own ladder TP3 sits at the nearer of its level and that many R from the entry (nearest tick), never before TP2 (TP2 already beyond the cap = TP3 fills with TP2). Ladders without TP3 unchanged |
| `filters.max_stop_pct` | 8 Dec study. Skip a trade whose stop is more than this percent of the entry away |
| `filters.trend_4h` (scoped) | 8 Dec study. `{"families":[...],"timeframes":[...]}`: the 4h-trend filter for those families and timeframes only (`true` keeps meaning every trade) |
| `limit_entry` | 8 Dec study. `{"price":"signal_close","until":"signal_expiry","families":["nested"]}`: a resting limit at the confirmation candle's close (the detector's entry) instead of the market entry, from the market-entry time until the detector's `expires_at` (impulse candle close + 24 trigger candles); fills only in a minute that trades strictly through it (no fill = no trade); maker fee, no entry slippage, ladder rebuilt from the fill. Reads the entry detail companion |

The 8 Dec options need the trade's own ladder, do not combine with each other or with the entry
extension, and are in the normalized candidate only when used (earlier hashes unchanged;
`tests/test_exit_study_2026_12_08.py`).

The three entry-extension options need the trade's own ladder (no `tp`, `legs`, `tp1_shift` or
`stop.fractions`) and do not combine with each other. A key is in the normalized candidate only
when used, so the hash of every earlier candidate is unchanged. They do not apply to live demo
trades (those have no entry detail).

## How it is scored

- Every baseline trade is a "slot". A skipped trade counts 0 R for the candidate and shows in the
  trade-count change. R per trade averages over all slots, so a filter is credited only for the
  net R it removes.
- Costs: BloFin taker 0.06% per side on the entry and every exit; slippage 0 / 3 / 5 bps per side
  on the market entry and stop fills; funding estimated from Binance rates. The pass rule uses 3 bps.
- Paired difference per slot (candidate minus baseline) with a 95% interval (mean +/- 1.96 standard
  errors). **Losers fixed** = baseline losers with a better candidate R; **winners broken** =
  baseline winners with a worse candidate R (counts and R). Also max drawdown (cumulative net R by
  exit time), win rate, per period, per coin, per family, per timeframe.
- **Pass rule** (`config.json`, fixed): dev, at 3 bps, >= +0.05R per trade and better in both
  historical periods. Holdout, at 3 bps, >= +0.05R per trade with the paired interval above zero and
  better in >= 3 of the 4 periods (2020, 2021, 2022, 2023-01..10).
- **Holdout lock**: `--set holdout` is refused unless the candidate hash already has a passing dev
  row under the current `config.json`, and only once per hash. Each use is a leaderboard row. The
  report states the number of holdout trials so far as a multiple-testing note. The lock is per
  candidate hash across set versions: a candidate confirmed on holdout v2 can never be confirmed
  again on a later holdout.
- **Only the registered config runs**: `run.py` refuses any config whose SHA-256 is not
  `trade_sets.json` `current_config`, for every set, so a copied config (no lock, no set version,
  a looser pass rule) scores nothing; a locked set is also refused with any `--leaderboard` other
  than the lab's own.
- **Trial counts**: a candidate re-run on another trade set is another look at the data and counts
  as another dev trial (candidate hash and set fingerprint together); each report also gives the
  number of distinct candidates and the trials on its own set.

## No look-ahead

Filters, levels and swing targets read only candles whose close time is <= the signal time;
the candle that contains the signal is never read (`replay.closed_idx`). `tests/test_no_lookahead.py`
overwrites every not-yet-closed candle with garbage and checks that nothing changes.

## Limits (UNKNOWN or approximate, not hidden)

Binance candles stand in for BloFin prices; funding is an estimate; the baseline exits and the
entry rules were read from the live code and the staging settings on 2026-12-05, not from fills.
Live entry gates the sets do not apply (`PREREG_trade_set_v2_2026-12-05.md` has the reasons): the
liquidation buffer (needs the leverage stored in the staging database and BloFin's maintenance
tiers; 70 of the 791 dev trades have a stop wider than 4.5% of the entry, about where it would start to refuse at 10x), the grade gate
(a database switch, UNKNOWN), the daily and equity stops, size, margin and order-book checks, quote
freshness and the Binance/BloFin price difference. The entry is the Binance next-candle open, not
the BloFin book. The Nested ladder keeps the backtest arithmetic (a level counts when it is more
than one tick beyond; nearest-tick rounding) where live counts any level beyond and rounds toward
the entry. D-line signals come from a continuous scan; live scans the last 256 trigger candles
(143 of the 144 dev D-line trades are reproduced on that window, `dline_window_check.py`). Signals at the same
time on one coin are ordered by timeframe text, direction and family; the live order inside one
scan cycle is UNKNOWN. Trade sets are fixed, so a candidate that changes exit timing does not
change which later signals the one-position rule would have blocked; 1-minute bars settle intrabar
order (stop first). The live-demo exporter was written from the model code, not run against a
database. The archive starts on 2020-01-01, so the first days of the holdout have no signals until
the warm-up windows are full.

## Tests

```bash
backend/.venv/bin/python -m pytest research/lab/tests -q
```

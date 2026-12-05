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
| `config.json` | The fixed rules: sets and periods, slippage levels, the dev and holdout pass rules, and what the baseline does after TP1 (`baseline_rules`). Never edited by agents; its SHA-256 is on every leaderboard row. Changes are owner decisions, listed under "Config history". |
| `run.py` | The runner. Replays every trade (winners and losers) at 0 / 3 / 5 bps, writes `results/<key12>_<set>.json` + `.md`, appends one leaderboard row. `<key12>` is the candidate hash for rows under config version 1 and, from version 2, the first 12 hex digits of SHA-256(`<candidate hash>:<config sha12>`) (`store.result_stem`), so re-running an unchanged candidate after a config change keeps the earlier file. |
| `replay.py` | The replay engine (1-minute bars, fees, slippage, funding, stop rules, ladders) and the closed-candle features. |
| `schema.py` | The candidate schema, validation and the behaviour hash. |
| `stats.py` | Paired difference with a 95% interval, drawdown, losers fixed, winners broken, breakdowns. |
| `detail.py` | Per-trade detail of a run for the web app's comparison charts: the 50 baseline losers the candidate improved most and the 50 baseline winners it hurt most, with levels and fills. Written by `run.py` as `results/<key12>_<set>_detail.json` for unlocked sets only (never the holdout). Display only: it does not feed the score, the result file, the leaderboard or the hash. |
| `backfill_detail.py` | Adds that detail file to an older dev run, only when an offline replay reproduces the stored result exactly (same hash, set SHA, config SHA and `levels`). Never logs a row, never rewrites a result, refuses a locked set. |
| `store.py` | Leaderboard, holdout lock, trade-set integrity (manifest), pass rule. |
| `losers.py` | Baseline losing-trade diagnostics on dev (`results/losers_dev.md`). Read before proposing. |
| `signals.py` | Trade sets, step 1: raw signals from the bot's own detectors (Nested 15m/30m/1h, D-line 1h). Needs the backend on the path. |
| `build_trades.py` | Trade sets, step 2: builds `<data>/trades/dev.json` / `holdout.json` and `manifest.json`. Maintainer only. |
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
<dir>/trades/     dev.json, holdout.json, manifest.json         written by build_trades.py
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

The holdout set needs 2019-12 to 2023-11 candles for BTC, ETH and ZEC (TAO and HYPE have no history
there); build it the same way with `--set holdout` only when a candidate has passed dev.
`build_trades.py` writes each set's SHA-256 into `manifest.json`; the runner refuses a set that no
longer matches it. Live demo trades: the owner runs `export_live.py` against a DB URL (see its
docstring) and merges the file with `build_trades.py --set dev --live live_trades.json`.

## Trade sets

- **Historical**: the bot's own `detect_nested` (stage N2 and later) and `detect_dline_live`
  signals, market entry at the next candle's open, the live pre-trade checks
  (`bt3y_common.live_checks`), one position per coin and family. Each trade stores its baseline
  ladder, stop, break-even flag and baseline R at 0 / 3 / 5 bps (`recorded_r`).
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

## The current dev set (built 2026-12-03, set SHA-256 `ef7c37ad19a1...`)

14,414 raw detector signals (BTC, ETH, ZEC, TAO, HYPE; TAO from 2024-04, HYPE from 2024-11) gave
1,128 tradable trades after the live stage and pre-trade checks and one position per coin and
family: 749 Nested and 379 D-line (by trigger timeframe: 15m 416, 30m 212, 1h 500).
The baseline under config version 2: net -16.0R at 3 bps (Nested -35.1R, D-line +19.1R); under
version 1 (D-line break-even after TP1) it was -38.3R, 60% losers. No live demo trades are in it
yet (`export_live.py` has not been run). The holdout set (2020-01 to 2023-10) is **not built**; build it
only when a candidate has passed dev.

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

`results/losers_dev.md` and the earlier `*_dev_extra` reports were written under version 1.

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
  report states the number of holdout trials so far as a multiple-testing note.

## No look-ahead

Filters, levels and swing targets read only candles whose close time is <= the signal time;
the candle that contains the signal is never read (`replay.closed_idx`). `tests/test_no_lookahead.py`
overwrites every not-yet-closed candle with garbage and checks that nothing changes.

## Limits (UNKNOWN or approximate, not hidden)

Binance candles stand in for BloFin prices; funding is an estimate; the baseline exits were read
from the live code and the staging settings on 2026-12-05, not from fills; the dev set does not
apply two live entry filters (D-line stop at least 1.5% from the entry: 179 of 379 dev D-line
trades are closer; Nested 15m only with the 4h trend: 175 of 416 are not) and was built with the
version 1 D-line exits (16 D-line trades overlap an earlier one under version 2); Nested TP2/TP3
use swings of the last 120 higher-timeframe candles while live reads about 64 (256 trigger
candles), which would change roughly 181 of 749 Nested ladders; trade sets are fixed, so a candidate that changes exit timing does not change
which later signals the one-position rule would have blocked; 1-minute bars settle intrabar order
(stop first). The live-demo exporter was written from the model code, not run against a database.
The sibling branches `claude/tp-levels-check` and `claude/loss-review` were not on `origin` when
this was built, so the swing-level code reuses `bt3y_common.pivot_levels`.

## Tests

```bash
backend/.venv/bin/python -m pytest research/lab/tests -q
```

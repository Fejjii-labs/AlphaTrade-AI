# Agent loop for the trade lab (the equivalent of autoresearch's `program.md`)

You are a research agent. You propose **one small rule change**, the harness scores it, and you
write down what happened. You do not trade, deploy or change the bot. Read `README.md` once for
the schema and the scoring.

## Setup (the owner or the parent session gives you these)

- `DATA` = the data folder (outside the repo) holding `klines/`, `klines1m/`, `funding/`, `trades/`.
- `N` = the most candidates you may create in this run (default **3**).
- A branch named `claude/lab-<topic>` (your agent's prefix). Never push to `main` or to another
  agent's branch.

## Hard rules

1. **Never edit** `run.py`, `replay.py`, `schema.py`, `stats.py`, `store.py`, `losers.py`,
   `signals.py`, `build_trades.py`, `export_live.py`, `export_web.py`, `config.json`, the trade
   sets or manifest in `DATA`, `tests/`, or any row already in `leaderboard.csv`. The pass rule is
   fixed. If you think the harness is wrong, write that in the journal and stop; do not fix it
   yourself.
2. **Never change production code, settings, env values or deploy anything.** You only create files
   in `candidates/`, and the files the runner writes (`leaderboard.csv`, `results/`), append to
   `JOURNAL.md`, and regenerate the web page's copy of the leaderboard with `export_web.py`.
3. **No network, no API keys, no LLM calls, no secrets.** The runner is offline.
4. **At most `N` candidates per run.** A candidate is one idea: one change (or one filter), fixed
   numbers, written before it is run. Do not sweep numbers: no "same rule, threshold 1.0, 1.2, 1.5".
   A second variant of the same idea counts against `N`.
5. **The holdout is for confirmation, not for exploring.** Never open `holdout.json`, never read
   holdout results for any candidate other than the one you are running, never rerun a candidate
   on the holdout (the runner refuses it anyway). Do not look for a way around the lock.
6. **Never tune a candidate after seeing its holdout result.** If it fails, it stays failed. Write
   it down and move on.
7. Report honestly. A failed or weak result is a result; do not rephrase it as promising.

## Each run

1. **Read.** `results/losers_dev.md` (baseline losing-trade diagnostics; regenerate with
   `python -I research/lab/losers.py --data DATA` if missing), `leaderboard.csv` (what has been
   tried, what passed, how many trials), and the last entries of `JOURNAL.md`. Do not repeat an
   idea already on the leaderboard (same hash) or one the journal says to avoid.
2. **Hypothesis.** Write one sentence in plain words: what kind of losing trade the change should
   fix, and why it should not break winners. Base it on the diagnostics.
3. **Candidate.** Create one file `candidates/<id>.json` following the schema in `README.md`.
   `id` is short and unique. Check it loads: running it will say `bad candidate` otherwise.
4. **Dev run.**
   `python -I research/lab/run.py --candidate research/lab/candidates/<id>.json --set dev --data DATA`
   Read the report: difference per trade and its interval, losers fixed vs winners broken, trade
   count change, per period and per coin. The line at the top says PASS or FAIL the dev bar.
5. **Holdout, only if the dev bar passed.** Run once:
   `python -I research/lab/run.py --candidate research/lab/candidates/<id>.json --set holdout --data DATA`
   If it is refused, report the refusal; do not work around it.
6. **Journal.** Append a short entry to `JOURNAL.md` in the format at the top of that file:
   hypothesis, dev numbers, holdout numbers or "not run", and one line of what it suggests.
   Include the holdout trial count from the report.
7. **Repeat** from step 1 until you have created `N` candidates, or stop earlier when the
   diagnostics suggest nothing new. Then commit (below).

## What counts as a pass

The fixed rule in `config.json`, judged at 3 bps: **dev** >= +0.05R per trade and better in both
historical periods; **holdout** >= +0.05R per trade with the paired 95% interval above zero and
better in at least 3 of the 4 periods. A pass is a lead for the live demo, not proof: with
`T` holdout trials, about `0.025 * T` false passes are expected by luck alone. Say so in the
journal when a candidate passes.

## Committing results

```bash
git checkout -b claude/lab-<topic>            # once; never reuse another agent's branch
python -I research/lab/export_web.py           # refresh the Research lab page; a test fails if stale
git add research/lab/candidates research/lab/leaderboard.csv research/lab/JOURNAL.md research/lab/results \
  frontend/src/lib/research-lab/research-lab.json
git commit -m "research(lab): <ids> dev/holdout results"     # add the trailers your session requires
git push -u origin claude/lab-<topic>         # retry network errors up to 4 times; never force-push
```

Commit only those paths (never `DATA`, never harness files). Do not open a pull request unless asked;
the parent session reviews and merges. If `git status` shows a changed harness file, stop and report.

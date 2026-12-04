# Plan: backend follow-ups of 4 Dec 2026

Status: implemented on `claude/followups-dec4`. Follow-ups requested by the coordinator on
4 Dec 2026 (three at first, a fourth added the same day), kept in one PR at the
coordinator's request.

Claim (no issue): claude. Files: `backend/src/app/operations/db_move.py`,
`docs/runbooks/database_move_supabase.md`, the guest sandbox helpers and the services that
embed or call a model on a write, the cross-organization counts listed under item 2,
`backend/src/app/services/partial_exits/demo.py`, `demo_close_requests.py`, their tests and
docs. Not touched: Research (`research_*`, `day_review*`, `frontend/src/components/research/`,
`research/lab/`), PR #601, migrations, the BloFin client, risk config, CI, lockfiles.

## 1. Database move kit (PR #625)

- a. The step that removes the `anon` / `authenticated` privileges on `public` also covers
  global default privileges (`pg_default_acl` rows with `defaclnamespace = 0`) and column-level
  grants. The check after the move fails if any remain.
- b. Runbook note: if the Alembic run on the target stops half-way, start again with a fresh
  Supabase project.
- c. Tests on `alphatrade_test_audit` only, with roles and a schema the test creates and drops.

## 2. Demo-sandbox follow-ups (PRs #576 and #621)

- a. No write by a demo sandbox user reaches an embeddings or LLM call (journal create/edit,
  notes, lessons, knowledge, attachments). Blocked in the service layer for guest
  organizations; tests patch the model clients and assert they are never called.
- b. Queries that aggregate across organizations (health/status, admin counts, worker scans,
  retention, stats that are not tenant-scoped, the fresh-start purge counts) exclude
  demo-sandbox organizations or label them. Findings and changes are listed in the PR.

## 3. Owner "Close now" for demo trades (PR #623)

- The 5-minute "stuck" timer (`OWNER_CLOSE_STUCK_AFTER`) is in memory, so a worker restart
  resets it. "Stuck since" is derived from the request's stored audit events instead.
- Safety properties kept: stop management keeps running, a close never exceeds the held size,
  at most one close per step, ids are never reused.
- Tests simulate a restart with the existing fakes.

## 4. Telegram: dollars next to every take-profit target shown in R

Added by the coordinator on 4 Dec 2026 (owner request). Wherever a message lists a
take-profit target with its R, it also shows what that leg makes if it fills there, after
the same fee estimate the "TP hit" message uses, so the numbers match:
`TP1 169.04 (1.55R ≈ +$186.00 on 15%)`.

- "Demo trade opened": each target (ladder leg sizes when the plan is a ladder, else the
  planned fraction). Without a known position size the line is unchanged.
- "TP hit" and "Stop moved": the "next target" line.
- Daily summary: lists no targets (only how many take-profits were hit), so no change.
- "Demo trade closed" lists the planned reward:risk values only, not targets with prices;
  left unchanged.

## Constraints

No migration unless needed (additive, on the current head). No calls to BloFin, Render or
Telegram. No secrets printed. Local gate on `alphatrade_test_audit`.

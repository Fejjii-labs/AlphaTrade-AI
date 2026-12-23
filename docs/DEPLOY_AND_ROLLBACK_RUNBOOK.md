# Deploy and rollback runbook (Audit #7)

Scope: AlphaTrade AI staging. Backend API and paper worker run on Render
(`alphatrade-api-staging`, `alphatrade-paper-worker-staging`), frontend on Vercel
(`alpha-trade-ai`, https://alphatrade.sofienfejji.com), database
`alphatrade-postgres-staging` on Render. Fly is not used.

Safety: paper only. Never set `ENABLE_REAL_TRADING=true` or `EXECUTION_MODE` other
than `paper` during a deploy or rollback. Never print secrets.

Older, broader runbook: [deploy_rollback_runbook.md](deploy_rollback_runbook.md)
(AT-005 triggers and data restore pointers). This file is the short checklist.

## 1. Pre-deploy checks

From the repo root, on the commit to deploy:

```bash
# Single Alembic head, sound revision graph, every revision has downgrade(),
# and migrations changed since main follow expand-contract.
python3 scripts/check_migration_safety.py --base origin/main

# render.yaml: healthCheckPath /health, paper-only env pins, preDeployCommand
# is exactly `alembic upgrade head`, no committed secrets.
cd backend && uv run python ../scripts/check_render_blueprint.py && cd ..

# Targeted tests for the change, plus the deploy-safety tests:
cd backend && uv run pytest tests/test_migration_safety.py tests/test_migration_safety_check.py \
  tests/test_render_blueprint_safety.py tests/test_post_deploy_verify.py \
  tests/test_alembic_migration_timeouts.py -q && cd ..
```

Also:

- [ ] CI on the PR is green, including the `deployment-safety` job.
- [ ] Note the current `/health` `git_sha` and the last known good Render deploy /
      Vercel deployment (needed for rollback).
- [ ] If the PR adds migrations, confirm they are expand-only (section 2).
- [ ] A long migration (large backfill) may exceed the 30 s statement timeout and
      fail the deploy. Review it, and if needed set `ALEMBIC_STATEMENT_TIMEOUT`
      (for example `10min`) on the API service for that deploy only.

## 2. Migration timeouts and expand-contract

Every PostgreSQL migration runs with `lock_timeout = 5s` and
`statement_timeout = 30s` (set in `backend/src/app/db/migrations/env.py` through
`timeouts.py`). A migration blocked on a lock fails fast instead of queueing app
queries behind it. Override with `ALEMBIC_LOCK_TIMEOUT` /
`ALEMBIC_STATEMENT_TIMEOUT` (`0` disables a limit). If a deploy migration fails on
a timeout, the pre-deploy step fails and the previous version keeps serving.

Expand-contract keeps old and new code compatible with the same schema, so an app
rollback never needs a schema downgrade:

1. **Expand:** add nullable columns, new tables, new indexes (built
   `CONCURRENTLY` inside `op.get_context().autocommit_block()`). Deploy.
2. **Migrate:** backfill data in batches; switch code to write/read the new shape.
3. **Contract:** only in a later release, after no running code uses the old
   shape, drop the old column/table.

`scripts/check_migration_safety.py` flags, in migrations changed by the PR:
`DROP TABLE`, `DROP COLUMN`, `alter_column(..., type_=...)`, raw
`ALTER COLUMN ... TYPE`, and non-concurrent index builds on existing tables. A
reviewed contract-phase migration passes with a comment
`# migration-approved: <reason>` (or the existing `# destructive-ok: <reason>`).

## 3. Deploy

1. Merge to `main` (normal PR flow). Render runs `preDeployCommand: alembic upgrade head`,
   then starts the new API; the worker redeploys with the same commit.
2. Wait until Render shows the deploy **Live** and Vercel shows **Ready**.
3. Run post-deploy verification (section 5).

## 4. Rollback

Roll back when post-deploy verification fails, `/health` is down after the deploy,
or sustained 5xx / broken login appears.

### 4.1 Backend API and worker (Render)

1. Render dashboard -> `alphatrade-api-staging` -> **Events/Deploys** -> pick the
   last known good deploy -> **Rollback** (redeploy that build). Or with the API:
   `POST /v1/services/{serviceId}/rollback` where supported, otherwise redeploy the
   previous commit.
2. Do the same for `alphatrade-paper-worker-staging` so API and worker run the
   same commit.
3. Do **not** run `alembic downgrade` as part of an app rollback. Expand-only
   migrations stay applied; older code ignores added nullable columns/tables.
   A schema downgrade on staging data needs Sofien's explicit approval and a backup.
4. If the failing deploy's migration itself failed, the schema is unchanged (the
   migration transaction rolled back); fix forward or roll back the code.

### 4.2 Frontend (Vercel)

1. Vercel -> project `alpha-trade-ai` -> **Deployments** -> last known good
   deployment -> **Instant Rollback** (or promote it).
2. Check https://alphatrade.sofienfejji.com/login loads.

### 4.3 Config mistakes

Revert the env var in the Render dashboard to its previous value and redeploy.
Permission or credential changes need Sofien's approval.

## 5. Post-deploy verification (read-only)

```bash
python3 scripts/post_deploy_verify.py \
  --api-url https://alphatrade-api-staging.onrender.com \
  --frontend-url https://alphatrade.sofienfejji.com \
  --expected-sha <merged commit sha>
```

Checks with GET only: `/health` (200, paper, real trading off, `git_sha`),
`/health/deep` (200, ok), `/health/paper-worker` (`fresh`), frontend `/login` (200).
Exit `0` = pass, `1` = failure (rollback trigger), `2` = bad arguments.
Each check is retried 3 times, 10 s apart (`--retries`, `--retry-delay`).

For the fuller smoke (auth, CORS, safety posture) also run
`BASE_URL=... FRONTEND_URL=... ./scripts/post-deploy-smoke-gate.sh`.

After a rollback, run the same verification with `--expected-sha` set to the
rolled-back commit.

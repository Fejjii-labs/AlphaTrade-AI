# Moving the staging database from Render to Supabase (free plan)

**Status:** ready, not done. Nothing has been moved. Written 3 December 2026.
**Why:** cost. The staging Postgres is Render Basic-256mb (PostgreSQL 18, about 262 MB used).
A free Supabase project (Frankfurt, PostgreSQL 17, 500 MB) costs nothing.
**Approval:** the move changes the database of a shared environment. It needs Sofien's own OK
in his own message before step B4 (AGENTS.md approval gates). Paper and demo only; no live
trading is involved.

Tools (all in the Docker image, so they run as Render one-off jobs or in a Render shell):

| Tool | What it does |
| --- | --- |
| `python -m app.operations.db_move` (`backend/scripts/db_move.py`) | Copies every table to an empty database and verifies it. `--dry-run` writes nothing. |
| `python -m app.operations.db_backup` (`backend/scripts/db_backup.py`) | Backup to S3-compatible storage (Cloudflare R2), keeps the last N; `--restore` into an empty database. |
| `backend/scripts/db_retention.py` | Table sizes with live and dead rows, and what retention would delete. |
| `DATABASE_KEEPALIVE_INTERVAL_SECONDS` | The API runs `SELECT 1` on this interval so Supabase does not pause. Default 0 (off). |

None of them prints a database URL, password or key. They print the host suffix only
(for example `*.supabase.com`).

## A. Sofien: create the Supabase project (about 10 minutes)

1. Sign in at supabase.com and create a new project.
   - Region: **Central EU (Frankfurt)** (`eu-central-1`), the same region as Render.
   - Plan: Free. Choose a long database password and keep it in your password manager.
2. When the project is ready, click **Connect** (top of the project page).
3. Choose **Session pooler** (not "Direct connection", not "Transaction pooler"). Copy that
   connection string. It looks like
   `postgresql://postgres.<project-ref>:[YOUR-PASSWORD]@aws-0-eu-central-1.pooler.supabase.com:5432/postgres`.
   Put your password in place of `[YOUR-PASSWORD]` and add `?sslmode=require` at the end.
   - Why session pooler: Render cannot reach Supabase's direct address (IPv6 only). The
     transaction pooler (port 6543) would break the app's session advisory locks and
     prepared statements.
4. In the Render dashboard open **alphatrade-paper-worker-staging**, then **Environment**, and add
   `SUPABASE_DATABASE_URL` with that string. Save without redeploying if Render offers it
   (the worker does not read this variable).
   - Never paste the string in chat, Telegram, GitHub or a document.
5. Turn off the Data API before the move (B4). Supabase can publish every table in `public`
   (users with password hashes, trades, audit) over its REST API to anyone holding the
   project's public key. The app never uses it. In the Supabase dashboard open **Project
   Settings**, then **Data API**, switch **Enable Data API** off and save (or confirm it is
   already off). The move also removes every privilege the API roles (`anon`,
   `authenticated`) have on `public`; this switch is the second lock.
6. Tell the operator it is done.

## B. Operator: the move

Plan for a window of about 45 minutes. Do it when Sofien is not using the app: changes made in
the app after the copy starts (step B5) are not carried over.

### B1. Before the window (any day)

1. Run the dry run as a one-off job on the worker service (Render dashboard or Render API).
   The start command is:

   ```
   python -m app.operations.db_move --dry-run --source-env DATABASE_URL --target-env SUPABASE_DATABASE_URL
   ```

   It writes nothing. Check its output:
   - `source_revision=...` is the head of the deployed code.
   - `order=... table=... rows=... total_bytes=...` lines: the copy order and sizes.
   - `target_tables_in_public=0` (the Supabase project is empty).
   - `target_copy_probe=ok`. If it says `failed`, stop: COPY does not pass the pooler.
   - `target_startup_options=honoured` or `ignored`. `ignored` means the pooler drops the
     app's per-connection limits (statement, lock and idle-in-transaction timeouts, audit M-7).
     The app still works. Then ask Sofien to run once in the Supabase SQL editor:
     `ALTER ROLE postgres SET statement_timeout = '300s'; ALTER ROLE postgres SET lock_timeout = '60s'; ALTER ROLE postgres SET idle_in_transaction_session_timeout = '600s';`
     (the same values as the app's defaults).
   - `open_rows positions=... journal_trades=...`.
   - `target_data_api_roles=anon,authenticated` and `anon_public_privileges=N`. On a new
     Supabase project N is above 0 (Supabase's default grants on new tables); the move
     revokes them right after it creates the schema and ends with `anon_public_privileges=0`.
     N counts grants on tables, single columns and functions in `public`, plus default
     privileges for new objects: those set on `public` and the global ones that apply to
     every schema (`pg_default_acl.defaclnamespace = 0`). Default privileges are counted
     and removed for the connecting role and for every role it can act as. Removing a
     global default also applies to objects that role creates later in other schemas;
     on Supabase that is normally a no-op (its defaults are set per schema).
   - `default_grants_of_other_owners=N`: default privileges that belong to a role the
     connecting role cannot act as (on Supabase, `supabase_admin`). They apply only to
     objects that role creates, never to the tables the move or the app creates, and the
     move cannot change them. They are reported and do not fail the move.
   - `target_marker=none` (this tool has never written to the project).
2. Optional: run `backend/scripts/db_retention.py` (dry run) to see live and dead rows per
   table. Dead rows and empty space are not copied, so Supabase starts smaller than Render.

### B2. Pause

1. Confirm there are no open BloFin demo positions: the app's positions page and BloFin demo
   both show none, and the dry run shows `positions=0 journal_trades=0`. If one is open and
   cannot be closed, wait. (The move refuses open rows unless `--allow-open-positions` is
   passed; do not pass it without Sofien's OK.)
2. Suspend **alphatrade-paper-worker-staging** in the Render dashboard. The worker owns the
   trading loops, Telegram and retention; nothing trades while it is suspended.
   - If Render does not allow a one-off job on a suspended service, add `SUPABASE_DATABASE_URL`
     to the API service as well and run the jobs below on the API service.

### B3. Last dry run

Run the B1 dry run again. Note the row counts of `journal_trades`, `audit_logs` and
`users` for the smoke check.

### B4. Move (needs Sofien's OK)

```
python -m app.operations.db_move --source-env DATABASE_URL --target-env SUPABASE_DATABASE_URL
```

What it does:

1. Refuses unless `ENVIRONMENT` is staging or local and real trading is off, the two URLs are
   different databases, and the Supabase `public` schema is empty.
2. Marks the project `in_progress` (table `alphatrade_move.state`, outside `public`), creates
   the schema with Alembic at the source's revision (no `pg_dump`: the PostgreSQL 18 dump
   format cannot be restored into 17), and removes every privilege `anon` and `authenticated`
   have on `public`: table, column and function grants, and the default privileges for new
   objects (those on `public` and the global ones).
3. Reads Render inside one read-only snapshot and copies each table with `COPY`, parents first.
   Tables that reference each other are loaded together in one transaction with those foreign
   keys deferred until the end. Append-only triggers are switched off only inside that
   transaction.
4. Sets sequences, then checks every table's row count and the SHA-256 of its whole content,
   that `alembic_version` matches and that the API roles have no privileges; then marks the
   project `complete`.

The last line must say `ok=True`, and the exit code must be 0. Any `verify_failed` line or a
`problem:` line means stop: keep Render as the database and send the output for review.

If the job stops part way (network, timeout), run the same command with `--resume`. It works
only while the project is marked `in_progress`. Tables whose content already matches Render are
kept; any other table is emptied, together with the tables that reference it, and copied again.
If a Supabase table has more rows than Render, it stops and deletes nothing. A project marked
`complete` (the app may be writing to it) is never touched again; to redo the move, use a new,
empty project.

If the job stops while Alembic is still creating the schema (the output has no
`data_api_privileges_revoked=` line yet), do not use `--resume` and do not repair the project by
hand. `--resume` refuses it (`target revision differs from the source`), and a plain rerun
refuses it too because `public` is no longer empty. Create a fresh Supabase project (steps
A1-A6), point `SUPABASE_DATABASE_URL` at it, start again from the dry run (B1), and delete the
half-built project. Render stays the database throughout; nothing was copied yet.

### B5. Switch

1. On the **API** service and on the **worker**, set `DATABASE_URL` to the Supabase session
   pooler string (the value of `SUPABASE_DATABASE_URL`).
2. On the **API** service set `DATABASE_KEEPALIVE_INTERVAL_SECONDS=21600` (one `SELECT 1` every
   6 hours, so Supabase never sees a week without activity).
3. On the **worker** set `DATABASE_DISK_LIMIT_MB=500` so the storage alert pages at 400 MB and
   450 MB of Supabase's 500 MB.
4. Redeploy the API, then resume the worker (it redeploys with the new values).

### B6. Smoke check (10 minutes)

- `/health` shows `execution_mode=paper` and `real_trading_enabled=false`.
- Sign in. The Journal shows the same trades, and the dashboard calendar the same days.
- The worker log shows normal cycles and no `database` errors for 10 minutes; Telegram's daily
  summary arrives at its usual time.
- API log shows `database_keepalive_enabled interval_seconds=21600`.

### B7. Keep Render for 7 days

Leave the Render database running, unchanged, for 7 days. Then, with Sofien's OK, take a final
backup and delete it.

**Rollback** (any time in those 7 days): set `DATABASE_URL` back to the Render URL on the API and
the worker and redeploy. Changes made on Supabase after the switch are lost unless they are
copied back first (move Supabase into a new, empty Render database with the same tool).

## C. Backups after the move

The free Supabase plan has no backups we can rely on. Back up to Cloudflare R2 (free tier: 10 GB):

1. Sofien: in Cloudflare create an R2 bucket (private) and an R2 API token with Object Read &
   Write on that bucket only. In Render, add to the worker `BACKUP_S3_ENDPOINT`
   (`https://<account-id>.r2.cloudflarestorage.com`), `BACKUP_S3_BUCKET`,
   `BACKUP_S3_ACCESS_KEY_ID`, `BACKUP_S3_SECRET_ACCESS_KEY`.
2. Backup (one-off job on the worker, for example weekly and before any migration):
   `python -m app.operations.db_backup --keep 7`
   It writes one `.tar` (gzip'd COPY per table plus a manifest with the Alembic revision, row
   counts and a SHA-256 of each table's content) as
   `alphatrade-db/alphatrade-<environment>-<UTC time>.tar`. It then deletes this
   environment's archives beyond the newest 7, never the one it just uploaded and never
   another environment's. It holds every row, including emails and password hashes: keep the
   bucket private.
3. List: `python -m app.operations.db_backup --list` (this environment; `--environment staging`
   for another).
4. Restore into a new, EMPTY database:
   `python -m app.operations.db_backup --restore latest --target-env TARGET_DATABASE_URL`
   (`latest` is the newest archive of this environment, or of `--environment`). `--resume`
   continues only a restore this tool left in progress. It uses the move tool's loader: Data
   API privileges are revoked, and counts and content hashes are checked against the manifest.

## Risks

| Risk | What happens | What we do |
| --- | --- | --- |
| Inactivity pause | Supabase pauses a free project after about a week of low activity; the app then cannot reach the database until someone restores it in the Supabase dashboard. | The worker queries all day; `DATABASE_KEEPALIVE_INTERVAL_SECONDS=21600` on the API covers a suspended worker. If paused: Supabase dashboard, Restore project. |
| No backups | The free plan gives no point-in-time recovery or reliable daily backups. | Section C: R2 backups with `db_backup`, at least weekly and before migrations. Keep the Render database 7 days after the move. |
| 500 MB cap | Over 500 MB the project goes read-only, so the worker's writes fail. | Retention stays on. `DATABASE_DISK_LIMIT_MB=500` pages at 80% and 90%. The move copies live rows only, so it starts below Render's 262 MB. Growth is in kept-forever tables (Brain setups, decisions, journal); watch the weekly size. |
| Pooler mode | The transaction pooler breaks session advisory locks and prepared statements; the direct address is IPv6 only. Per-connection `options` may be dropped by the pooler. | Session pooler on port 5432 only. The dry run reports `target_startup_options`; if `ignored`, set the role defaults in B1. |
| Version gap (18 to 17) | A PostgreSQL 18 `pg_dump` cannot be restored into 17. | The move does not use `pg_dump`: Alembic builds the schema and data moves as COPY text. CI already runs the app on PostgreSQL 16. |
| Data API exposure | Supabase's REST API can publish `public` to anyone with the project's public key; our tables have no row-level security. | Data API switched off (A5). The move revokes all `anon` / `authenticated` privileges on `public` (tables, columns, sequences, functions, and default privileges on `public` and global) and fails verification if any remain. |
| Outage window | Trading loops stop while the worker is suspended (about 30 to 45 minutes). App writes after the copy starts are lost. | Move with no open demo positions, worker suspended, Sofien not using the app. Rollback is a `DATABASE_URL` change. |
| Frankfurt latency | Render and Supabase are separate networks in the same region; each query adds a little latency. | Same region chosen. Watch worker cycle times after the switch. |

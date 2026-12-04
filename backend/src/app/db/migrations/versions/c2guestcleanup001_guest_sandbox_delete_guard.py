"""Guest demo cleanup without extra database privileges.

Cleanup of expired guest demo sandboxes ran ``SET LOCAL session_replication_role = replica``
to get past the triggers that forbid DELETE on history tables. A managed database role may
not set that parameter, so cleanup raised and expired sandboxes piled up.

This migration changes no table and no data:

1. ``alphatrade_guest_sandbox_delete_allowed(table, row)``: true only when the row's
   organization has ``organizations.is_guest_sandbox IS TRUE``.
2. Each trigger function that refuses DELETE on a table the cleanup deletes from gets one
   first statement: let a DELETE through when that helper says yes. Rows of every other
   organization, rows with no resolvable organization, and every UPDATE are refused as before.
   The rest of each function body is kept as it is in the database.
3. ``organizations.is_guest_sandbox`` cannot be changed after insert, so an existing
   organization can never be made deletable.
4. ``user_strategies`` and ``execution_receipts`` (the parents the helper resolves through)
   refuse a change of ``organization_id`` to or from a guest sandbox.

The new functions pin ``search_path = pg_catalog, <schema>, pg_temp`` and schema-qualify every
table they read, so a temporary table cannot shadow ``organizations``. The guard statement
calls the helper by its schema-qualified name for the same reason, and the upgrade fails if a
listed trigger function is missing from the schema.

Downgrade takes the statement out of each function and drops the helper and the flag trigger.
The SQL is a fixed copy of ``app.db.guest_sandbox_delete_guard`` (a test keeps them equal).

Revision ID: c2guestcleanup001
Revises: c1applyreq001
Create Date: 2026-12-04 19:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "c2guestcleanup001"
down_revision: str | None = "c1applyreq001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UPGRADE_SQL: tuple[str, ...] = (
    r"""DO $guest$
BEGIN
  EXECUTE replace($fn$
CREATE OR REPLACE FUNCTION @SCHEMA@.alphatrade_guest_sandbox_delete_allowed(table_name text, old_row jsonb)
RETURNS boolean
LANGUAGE plpgsql
STABLE
SET search_path = pg_catalog, @SCHEMA@, pg_temp
AS $body$
DECLARE
  org_id text;
BEGIN
  IF old_row ? 'organization_id' THEN
    org_id := old_row ->> 'organization_id';
  ELSIF table_name = 'user_strategy_versions' THEN
    SELECT s.organization_id::text INTO org_id
    FROM @SCHEMA@.user_strategies s WHERE s.id::text = old_row ->> 'strategy_id';
  ELSIF table_name = 'execution_transitions' THEN
    SELECT r.organization_id::text INTO org_id
    FROM @SCHEMA@.execution_receipts r WHERE r.id::text = old_row ->> 'receipt_id';
  END IF;
  IF org_id IS NULL THEN
    RETURN false;
  END IF;
  RETURN EXISTS (
    SELECT 1 FROM @SCHEMA@.organizations o WHERE o.id::text = org_id AND o.is_guest_sandbox IS TRUE
  );
END;
$body$
$fn$, '@SCHEMA@', quote_ident(current_schema()));
END;
$guest$;""",
    r"""DO $guest$
BEGIN
  EXECUTE replace($fn$
CREATE OR REPLACE FUNCTION @SCHEMA@.alphatrade_forbid_guest_sandbox_flag_change()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, @SCHEMA@, pg_temp
AS $body$
BEGIN
  IF NEW.is_guest_sandbox IS DISTINCT FROM OLD.is_guest_sandbox THEN
    RAISE EXCEPTION USING MESSAGE = 'alphatrade_guest_sandbox_flag_immutable', ERRCODE = 'P0001';
  END IF;
  RETURN NEW;
END;
$body$
$fn$, '@SCHEMA@', quote_ident(current_schema()));
END;
$guest$;""",
    'DROP TRIGGER IF EXISTS trg_organizations_guest_sandbox_flag_immutable ON organizations',
    'CREATE TRIGGER trg_organizations_guest_sandbox_flag_immutable BEFORE UPDATE ON organizations FOR EACH ROW EXECUTE FUNCTION alphatrade_forbid_guest_sandbox_flag_change()',
    r"""DO $guest$
BEGIN
  EXECUTE replace($fn$
CREATE OR REPLACE FUNCTION @SCHEMA@.alphatrade_forbid_guest_sandbox_parent_reassign()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, @SCHEMA@, pg_temp
AS $body$
BEGIN
  IF NEW.organization_id IS DISTINCT FROM OLD.organization_id AND EXISTS (
    SELECT 1 FROM @SCHEMA@.organizations o
    WHERE o.id::text IN (OLD.organization_id::text, NEW.organization_id::text)
      AND o.is_guest_sandbox IS TRUE
  ) THEN
    RAISE EXCEPTION USING MESSAGE = 'alphatrade_guest_sandbox_parent_reassign', ERRCODE = 'P0001';
  END IF;
  RETURN NEW;
END;
$body$
$fn$, '@SCHEMA@', quote_ident(current_schema()));
END;
$guest$;""",
    'DROP TRIGGER IF EXISTS trg_user_strategies_guest_sandbox_reassign ON user_strategies',
    'CREATE TRIGGER trg_user_strategies_guest_sandbox_reassign BEFORE UPDATE OF organization_id ON user_strategies FOR EACH ROW EXECUTE FUNCTION alphatrade_forbid_guest_sandbox_parent_reassign()',
    'DROP TRIGGER IF EXISTS trg_execution_receipts_guest_sandbox_reassign ON execution_receipts',
    'CREATE TRIGGER trg_execution_receipts_guest_sandbox_reassign BEFORE UPDATE OF organization_id ON execution_receipts FOR EACH ROW EXECUTE FUNCTION alphatrade_forbid_guest_sandbox_parent_reassign()',
    r"""DO $guest$
DECLARE
  fn_name text;
  fn_oid oid;
  definition text;
  guard constant text := replace(
    $guard$/* guest-sandbox-delete-exemption:begin */ IF TG_OP = 'DELETE' THEN IF @SCHEMA@.alphatrade_guest_sandbox_delete_allowed(TG_TABLE_NAME::text, pg_catalog.to_jsonb(OLD)) THEN RETURN OLD; END IF; END IF; /* guest-sandbox-delete-exemption:end */$guard$, '@SCHEMA@', quote_ident(current_schema()));
BEGIN
  FOREACH fn_name IN ARRAY ARRAY['alphatrade_forbid_historical_mutation', 'alphatrade_forbid_strategy_version_semantic_mutation', 'alphatrade_canonical_candidate_retention_guard', 'alphatrade_forbid_canonical_plan_history_mutation', 'reject_trade_plan_revision_mutation', 'risk_policy_versions_immutable', 'experiment_append_only', 'experiment_version_guard', 'experiment_root_guard', 'trendpulse_screening_immutable'] LOOP
    SELECT p.oid INTO fn_oid FROM pg_proc p
    WHERE p.proname = fn_name
      AND p.pronamespace = current_schema()::regnamespace
      AND p.prorettype = 'trigger'::regtype;
    IF fn_oid IS NULL THEN
      RAISE EXCEPTION USING MESSAGE = 'guest sandbox delete guard: missing trigger function '
        || fn_name || ' in schema ' || current_schema();
    END IF;
    definition := pg_get_functiondef(fn_oid);
    IF position('guest-sandbox-delete-exemption' in definition) > 0 THEN
      CONTINUE;
    END IF;
    definition := regexp_replace(definition, '\mBEGIN\M', 'BEGIN ' || guard);
    IF position(guard in definition) = 0 THEN
      RAISE EXCEPTION USING MESSAGE = 'guest sandbox delete guard: no BEGIN in ' || fn_name;
    END IF;
    EXECUTE definition;
  END LOOP;
END;
$guest$;""",
)

_DOWNGRADE_SQL: tuple[str, ...] = (
    r"""DO $guest$
DECLARE
  fn_name text;
  fn_oid oid;
  definition text;
  guard constant text := replace(
    $guard$/* guest-sandbox-delete-exemption:begin */ IF TG_OP = 'DELETE' THEN IF @SCHEMA@.alphatrade_guest_sandbox_delete_allowed(TG_TABLE_NAME::text, pg_catalog.to_jsonb(OLD)) THEN RETURN OLD; END IF; END IF; /* guest-sandbox-delete-exemption:end */$guard$, '@SCHEMA@', quote_ident(current_schema()));
BEGIN
  FOREACH fn_name IN ARRAY ARRAY['alphatrade_forbid_historical_mutation', 'alphatrade_forbid_strategy_version_semantic_mutation', 'alphatrade_canonical_candidate_retention_guard', 'alphatrade_forbid_canonical_plan_history_mutation', 'reject_trade_plan_revision_mutation', 'risk_policy_versions_immutable', 'experiment_append_only', 'experiment_version_guard', 'experiment_root_guard', 'trendpulse_screening_immutable'] LOOP
    SELECT p.oid INTO fn_oid FROM pg_proc p
    WHERE p.proname = fn_name
      AND p.pronamespace = current_schema()::regnamespace
      AND p.prorettype = 'trigger'::regtype;
    IF fn_oid IS NULL THEN
      CONTINUE;
    END IF;
    definition := pg_get_functiondef(fn_oid);
    IF position(guard in definition) = 0 THEN
      CONTINUE;
    END IF;
    EXECUTE replace(definition, 'BEGIN ' || guard, 'BEGIN');
  END LOOP;
END;
$guest$;""",
    'DROP TRIGGER IF EXISTS trg_user_strategies_guest_sandbox_reassign ON user_strategies',
    'DROP TRIGGER IF EXISTS trg_execution_receipts_guest_sandbox_reassign ON execution_receipts',
    'DROP FUNCTION IF EXISTS alphatrade_forbid_guest_sandbox_parent_reassign()',
    'DROP TRIGGER IF EXISTS trg_organizations_guest_sandbox_flag_immutable ON organizations',
    'DROP FUNCTION IF EXISTS alphatrade_forbid_guest_sandbox_flag_change()',
    'DROP FUNCTION IF EXISTS alphatrade_guest_sandbox_delete_allowed(text, jsonb)',
)


def _run(statements: tuple[str, ...]) -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for statement in statements:
        bind.exec_driver_sql(statement)


def upgrade() -> None:
    _run(_UPGRADE_SQL)


def downgrade() -> None:
    _run(_DOWNGRADE_SQL)

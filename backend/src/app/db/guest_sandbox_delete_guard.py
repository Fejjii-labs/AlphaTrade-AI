"""Lets guest demo sandbox rows be deleted past the PostgreSQL immutability triggers.

The triggers that forbid DELETE on history tables stay in place. Each trigger function listed
in ``GUARDED_TRIGGER_FUNCTIONS`` gets one extra first statement: a DELETE is let through when
the row's organization has ``organizations.is_guest_sandbox IS TRUE``. Rows of every other
organization, and every UPDATE, are refused exactly as before. A row whose organization cannot
be resolved is refused too.

The flag itself cannot be changed after the organization row is inserted, so an existing
organization can never be turned into a deletable sandbox.

Cleanup therefore needs no ``session_replication_role`` and no extra database privilege
(docs/guest_demo.md). Migration ``c2guestcleanup001`` carries the same SQL as a fixed copy;
``tests/test_guest_cleanup_trigger_exemption_postgres.py`` keeps the two equal. Change this
module only together with a new migration.
"""

from __future__ import annotations

from sqlalchemy import inspect
from sqlalchemy.engine import Connection

# Every trigger function that refuses DELETE on a table the sandbox cleanup deletes from.
GUARDED_TRIGGER_FUNCTIONS: tuple[str, ...] = (
    "alphatrade_forbid_historical_mutation",
    "alphatrade_forbid_strategy_version_semantic_mutation",
    "alphatrade_canonical_candidate_retention_guard",
    "alphatrade_forbid_canonical_plan_history_mutation",
    "reject_trade_plan_revision_mutation",
    "risk_policy_versions_immutable",
    "experiment_append_only",
    "experiment_version_guard",
    "experiment_root_guard",
    "trendpulse_screening_immutable",
)

HELPER_FUNCTION = "alphatrade_guest_sandbox_delete_allowed"
FLAG_FUNCTION = "alphatrade_forbid_guest_sandbox_flag_change"
FLAG_TRIGGER = "trg_organizations_guest_sandbox_flag_immutable"
FLAG_MARKER = "alphatrade_guest_sandbox_flag_immutable"
GUARD_MARKER = "guest-sandbox-delete-exemption"

# The statement added at the top of each guarded trigger function. OLD is only read for DELETE.
GUARD_STATEMENT = (
    f"/* {GUARD_MARKER}:begin */ "
    "IF TG_OP = 'DELETE' THEN "
    f"IF {HELPER_FUNCTION}(TG_TABLE_NAME::text, to_jsonb(OLD)) THEN RETURN OLD; END IF; "
    "END IF; "
    f"/* {GUARD_MARKER}:end */"
)

_FUNCTION_ARRAY = ", ".join(f"'{name}'" for name in GUARDED_TRIGGER_FUNCTIONS)

_HELPER_SQL = f"""
CREATE OR REPLACE FUNCTION {HELPER_FUNCTION}(table_name text, old_row jsonb)
RETURNS boolean
LANGUAGE plpgsql
STABLE
AS $$
DECLARE
  org_id text;
BEGIN
  IF old_row ? 'organization_id' THEN
    org_id := old_row ->> 'organization_id';
  ELSIF table_name = 'user_strategy_versions' THEN
    SELECT s.organization_id::text INTO org_id
    FROM user_strategies s WHERE s.id::text = old_row ->> 'strategy_id';
  ELSIF table_name = 'execution_transitions' THEN
    SELECT r.organization_id::text INTO org_id
    FROM execution_receipts r WHERE r.id::text = old_row ->> 'receipt_id';
  END IF;
  IF org_id IS NULL THEN
    RETURN false;
  END IF;
  RETURN EXISTS (
    SELECT 1 FROM organizations o WHERE o.id::text = org_id AND o.is_guest_sandbox IS TRUE
  );
END;
$$;
"""

_FLAG_FUNCTION_SQL = f"""
CREATE OR REPLACE FUNCTION {FLAG_FUNCTION}()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  IF NEW.is_guest_sandbox IS DISTINCT FROM OLD.is_guest_sandbox THEN
    RAISE EXCEPTION USING MESSAGE = '{FLAG_MARKER}', ERRCODE = 'P0001';
  END IF;
  RETURN NEW;
END;
$$;
"""

# Adds GUARD_STATEMENT after the first BEGIN of each listed function that exists. Runs again
# safely: a function that already carries the marker is left alone.
_ADD_GUARDS_SQL = f"""
DO $guest$
DECLARE
  fn_name text;
  fn_oid oid;
  definition text;
  guard constant text := $guard${GUARD_STATEMENT}$guard$;
BEGIN
  FOREACH fn_name IN ARRAY ARRAY[{_FUNCTION_ARRAY}] LOOP
    SELECT p.oid INTO fn_oid FROM pg_proc p
    WHERE p.proname = fn_name
      AND p.pronamespace = current_schema()::regnamespace
      AND p.prorettype = 'trigger'::regtype;
    IF fn_oid IS NULL THEN
      CONTINUE;
    END IF;
    definition := pg_get_functiondef(fn_oid);
    IF position('{GUARD_MARKER}' in definition) > 0 THEN
      CONTINUE;
    END IF;
    definition := regexp_replace(definition, '\\mBEGIN\\M', 'BEGIN ' || guard);
    IF position(guard in definition) = 0 THEN
      RAISE EXCEPTION USING MESSAGE = 'guest sandbox delete guard: no BEGIN in ' || fn_name;
    END IF;
    EXECUTE definition;
  END LOOP;
END;
$guest$;
"""

# Takes GUARD_STATEMENT out again, restoring each function body as it was.
_REMOVE_GUARDS_SQL = f"""
DO $guest$
DECLARE
  fn_name text;
  fn_oid oid;
  definition text;
  guard constant text := $guard${GUARD_STATEMENT}$guard$;
BEGIN
  FOREACH fn_name IN ARRAY ARRAY[{_FUNCTION_ARRAY}] LOOP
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
$guest$;
"""


def install_statements() -> tuple[str, ...]:
    """Helper function, the flag trigger on organizations, then the guards."""
    return (
        _HELPER_SQL.strip(),
        _FLAG_FUNCTION_SQL.strip(),
        f"DROP TRIGGER IF EXISTS {FLAG_TRIGGER} ON organizations",
        (
            f"CREATE TRIGGER {FLAG_TRIGGER} BEFORE UPDATE ON organizations "
            f"FOR EACH ROW EXECUTE FUNCTION {FLAG_FUNCTION}()"
        ),
        _ADD_GUARDS_SQL.strip(),
    )


def uninstall_statements() -> tuple[str, ...]:
    """Remove the guards first: they call the helper function."""
    return (
        _REMOVE_GUARDS_SQL.strip(),
        f"DROP TRIGGER IF EXISTS {FLAG_TRIGGER} ON organizations",
        f"DROP FUNCTION IF EXISTS {FLAG_FUNCTION}()",
        f"DROP FUNCTION IF EXISTS {HELPER_FUNCTION}(text, jsonb)",
    )


def install_guest_sandbox_delete_guard(connection: Connection) -> None:
    """Install on a ``create_all`` schema. No-op without PostgreSQL or the guest flag column."""
    if connection.dialect.name != "postgresql":
        return
    inspector = inspect(connection)
    if not inspector.has_table("organizations"):
        return
    if "is_guest_sandbox" not in {c["name"] for c in inspector.get_columns("organizations")}:
        return
    for statement in install_statements():
        connection.exec_driver_sql(statement)

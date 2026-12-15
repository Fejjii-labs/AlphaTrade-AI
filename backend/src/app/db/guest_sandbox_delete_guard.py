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
REASSIGN_FUNCTION = "alphatrade_forbid_guest_sandbox_parent_reassign"
REASSIGN_MARKER = "alphatrade_guest_sandbox_parent_reassign"
# Parents the helper resolves an organization through (table -> trigger name).
REASSIGN_TRIGGERS: dict[str, str] = {
    "user_strategies": "trg_user_strategies_guest_sandbox_reassign",
    "execution_receipts": "trg_execution_receipts_guest_sandbox_reassign",
}
# Guarded child tables whose rows carry no organization_id; the helper resolves them here.
RESOLVED_VIA_PARENT: tuple[str, ...] = ("user_strategy_versions", "execution_transitions")
# Guarded tables that stay undeletable even for a sandbox: the helper cannot resolve an
# organization for them, so it refuses (deliberate; cleanup does not delete from them).
FAIL_CLOSED_TABLES: tuple[str, ...] = ("action_eligibility_identity_bindings",)
GUARD_MARKER = "guest-sandbox-delete-exemption"

# The statement added at the top of each guarded trigger function. OLD is only read for DELETE.
# ``@SCHEMA@`` becomes the quoted schema of the migration, so the call cannot resolve to a
# same-named function in a schema the caller controls; built-ins are ``pg_catalog``-qualified.
GUARD_STATEMENT = (
    f"/* {GUARD_MARKER}:begin */ "
    "IF TG_OP = 'DELETE' THEN "
    f"IF @SCHEMA@.{HELPER_FUNCTION}(TG_TABLE_NAME::text, pg_catalog.to_jsonb(OLD)) "
    "THEN RETURN OLD; END IF; "
    "END IF; "
    f"/* {GUARD_MARKER}:end */"
)

_FUNCTION_ARRAY = ", ".join(f"'{name}'" for name in GUARDED_TRIGGER_FUNCTIONS)

# The functions below are created from a DO block so the schema they read from is the one the
# migration runs in (``current_schema()``): every table is schema-qualified and the function pins
# ``search_path`` to ``pg_catalog``, that schema and ``pg_temp`` last. A role that creates a
# temporary table named ``organizations`` therefore cannot make a real organization look like a
# sandbox. ``@SCHEMA@`` is the quoted schema name.
_HELPER_SQL = f"""
DO $guest$
BEGIN
  EXECUTE replace($fn$
CREATE OR REPLACE FUNCTION @SCHEMA@.{HELPER_FUNCTION}(table_name text, old_row jsonb)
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
$guest$;
"""

_FLAG_FUNCTION_SQL = f"""
DO $guest$
BEGIN
  EXECUTE replace($fn$
CREATE OR REPLACE FUNCTION @SCHEMA@.{FLAG_FUNCTION}()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, @SCHEMA@, pg_temp
AS $body$
BEGIN
  IF NEW.is_guest_sandbox IS DISTINCT FROM OLD.is_guest_sandbox THEN
    RAISE EXCEPTION USING MESSAGE = '{FLAG_MARKER}', ERRCODE = 'P0001';
  END IF;
  RETURN NEW;
END;
$body$
$fn$, '@SCHEMA@', quote_ident(current_schema()));
END;
$guest$;
"""

# The parents the helper resolves an organization through. Moving one to or from a guest
# sandbox would make its children deletable (or hide them), so that change is refused.
_REASSIGN_FUNCTION_SQL = f"""
DO $guest$
BEGIN
  EXECUTE replace($fn$
CREATE OR REPLACE FUNCTION @SCHEMA@.{REASSIGN_FUNCTION}()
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
    RAISE EXCEPTION USING MESSAGE = '{REASSIGN_MARKER}', ERRCODE = 'P0001';
  END IF;
  RETURN NEW;
END;
$body$
$fn$, '@SCHEMA@', quote_ident(current_schema()));
END;
$guest$;
"""

# Adds GUARD_STATEMENT after the first BEGIN of each listed function; a missing function is an
# error, so a wrong schema cannot leave the guard uninstalled. Runs again safely: a function
# that already carries the marker is left alone.
_ADD_GUARDS_TEMPLATE = f"""
DO $guest$
DECLARE
  fn_name text;
  fn_oid oid;
  definition text;
  guard constant text := replace(
    $guard${GUARD_STATEMENT}$guard$, '@SCHEMA@', quote_ident(current_schema()));
BEGIN
  FOREACH fn_name IN ARRAY ARRAY[{_FUNCTION_ARRAY}] LOOP
    SELECT p.oid INTO fn_oid FROM pg_proc p
    WHERE p.proname = fn_name
      AND p.pronamespace = current_schema()::regnamespace
      AND p.prorettype = 'trigger'::regtype;
    IF fn_oid IS NULL THEN
      @ON_MISSING@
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

_MISSING_FAILS = (
    "RAISE EXCEPTION USING MESSAGE = 'guest sandbox delete guard: missing trigger function '\n"
    "        || fn_name || ' in schema ' || current_schema();"
)
# Strict (Alembic migration): every listed function must exist. Lenient (``create_all`` schemas,
# which do not create all of them): guard the ones that exist and leave the rest alone.
_ADD_GUARDS_SQL = _ADD_GUARDS_TEMPLATE.replace("@ON_MISSING@", _MISSING_FAILS)
_ADD_GUARDS_LENIENT_SQL = _ADD_GUARDS_TEMPLATE.replace("@ON_MISSING@", "CONTINUE;")

# Takes GUARD_STATEMENT out again, restoring each function body as it was.
_REMOVE_GUARDS_SQL = f"""
DO $guest$
DECLARE
  fn_name text;
  fn_oid oid;
  definition text;
  guard constant text := replace(
    $guard${GUARD_STATEMENT}$guard$, '@SCHEMA@', quote_ident(current_schema()));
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


def _reassign_trigger_statements(tables: frozenset[str] | None = None) -> tuple[str, ...]:
    """Reassign triggers for every parent, or only for ``tables`` when given."""
    statements: list[str] = []
    for table, trigger in REASSIGN_TRIGGERS.items():
        if tables is not None and table not in tables:
            continue
        statements.append(f"DROP TRIGGER IF EXISTS {trigger} ON {table}")
        statements.append(
            f"CREATE TRIGGER {trigger} BEFORE UPDATE OF organization_id ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {REASSIGN_FUNCTION}()"
        )
    return tuple(statements)


def install_statements(
    *, strict: bool = True, reassign_tables: frozenset[str] | None = None
) -> tuple[str, ...]:
    """Helper function, the flag trigger on organizations, then the guards.

    ``strict`` (the migration) fails when a guarded trigger function is missing.
    ``reassign_tables`` (the ``create_all`` path only) limits the reassign triggers to the
    parents that exist in a partial schema; the migration always installs both.
    """
    return (
        _HELPER_SQL.strip(),
        _FLAG_FUNCTION_SQL.strip(),
        f"DROP TRIGGER IF EXISTS {FLAG_TRIGGER} ON organizations",
        (
            f"CREATE TRIGGER {FLAG_TRIGGER} BEFORE UPDATE ON organizations "
            f"FOR EACH ROW EXECUTE FUNCTION {FLAG_FUNCTION}()"
        ),
        _REASSIGN_FUNCTION_SQL.strip(),
        *_reassign_trigger_statements(reassign_tables),
        (_ADD_GUARDS_SQL if strict else _ADD_GUARDS_LENIENT_SQL).strip(),
    )


def uninstall_statements() -> tuple[str, ...]:
    """Remove the guards first: they call the helper function."""
    return (
        _REMOVE_GUARDS_SQL.strip(),
        *(f"DROP TRIGGER IF EXISTS {t} ON {table}" for table, t in REASSIGN_TRIGGERS.items()),
        f"DROP FUNCTION IF EXISTS {REASSIGN_FUNCTION}()",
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
    # A partial create_all (tests that build only some tables) may lack a reassign parent;
    # a missing parent has no rows to move, so it needs no trigger.
    present = frozenset(table for table in REASSIGN_TRIGGERS if inspector.has_table(table))
    for statement in install_statements(strict=False, reassign_tables=present):
        connection.exec_driver_sql(statement)

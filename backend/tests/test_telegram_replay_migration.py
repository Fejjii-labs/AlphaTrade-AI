"""Postgres upgrade, backfill, preflight and downgrade of the replay ledger and the
conversation version/owner columns (c9tgreplay001, c10tgmemory001)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, inspect, make_url, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import NullPool

from tests.support.alembic_heads import alembic_script_directory, assert_down_revision_chain
from tests.support.postgres_persistence import POSTGRES_URL, requires_postgres

pytestmark = requires_postgres

_BEFORE = "c8weekreview001"
_LEDGER = "c9tgreplay001"
_MEMORY = "c10tgmemory001"


def test_revisions_chain_onto_the_week_review_head() -> None:
    assert_down_revision_chain(alembic_script_directory(), (_MEMORY, _LEDGER, _BEFORE))


def _config() -> Config:
    config = Config()
    config.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[1] / "src/app/db/migrations")
    )
    return config


@pytest.fixture
def schema(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    admin = create_engine(POSTGRES_URL, poolclass=NullPool, future=True)
    name = "tg_replay_" + uuid4().hex
    isolated = make_url(POSTGRES_URL).update_query_dict({"options": f"-csearch_path={name}"})
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", isolated.render_as_string(hide_password=False))
    engine = create_engine(isolated, poolclass=NullPool, future=True)
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{name}"'))
    try:
        command.upgrade(_config(), _BEFORE)
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{name}" CASCADE'))
        admin.dispose()


def _owner(engine: Engine) -> tuple[UUID, UUID]:
    org, user = uuid4(), uuid4()
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO organizations (id, name) VALUES (:id, 'o')"), {"id": org})
        conn.execute(
            text(
                "INSERT INTO users (id, email, hashed_password, role, risk_profile, "
                "timezone, is_active, email_verified) VALUES "
                "(:id, :email, 'not-a-secret', 'trader', 'moderate', 'UTC', true, false)"
            ),
            {"id": user, "email": f"{user.hex}@example.com"},
        )
    return org, user


def _instruction(
    engine: Engine, org: UUID, user: UUID, update_id: int, *, age: str = "1 hour"
) -> UUID:
    identity = uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO telegram_trade_instructions (id, organization_id, user_id, bot_id, "
                "telegram_update_id, received_at, raw_text, parser, outcome, state, latency_ms, "
                "created_at, updated_at) VALUES (:id, :org, :user, 'bot', :update, "
                f"now() - interval '{age}', 'list', 'grammar', 'list', 'answered', '{{}}', "
                "now(), now())"
            ),
            {"id": identity, "org": org, "user": user, "update": update_id},
        )
    return identity


def _receipt(engine: Engine, org: UUID, user: UUID, update_id: int, chat: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO telegram_security_action_receipts (receipt_id, bot_id, update_id, "
                "telegram_user_id, chat_id, organization_id, user_id, replay_fingerprint, state, "
                "effect_kind, transitions, created_at, updated_at) VALUES (:id, 'bot', :update, "
                "'tg', :chat, :org, :user, :fp, 'APPLIED', 'message', '[]', now(), now())"
            ),
            {
                "id": uuid4(),
                "update": update_id,
                "chat": chat,
                "org": org,
                "user": user,
                "fp": "f" * 64,
            },
        )


def _binding(engine: Engine, org: UUID, user: UUID, chat: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO telegram_security_bindings (binding_id, organization_id, user_id, "
                "telegram_user_id, chat_id, chat_type, bot_id, state, verified_at, "
                "allowed_actions) VALUES (:id, :org, :user, 'tg', :chat, 'private', 'bot', "
                "'ACTIVE', now(), '[]')"
            ),
            {"id": uuid4(), "org": org, "user": user, "chat": chat},
        )


def _ledger(engine: Engine) -> dict[int, tuple[str, UUID]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT update_id, chat_id, instruction_id FROM telegram_update_replay_ledger")
        )
        return {int(u): (str(c), i) for u, c, i in rows}


def _unique_names(engine: Engine) -> set[str]:
    return {
        c["name"] or ""
        for c in inspect(engine).get_unique_constraints("telegram_trade_instructions")
    }


def test_upgrade_backfills_conservatively_and_downgrade_keeps_uniqueness(
    schema: Engine,
) -> None:
    org, user = _owner(schema)
    from_receipt = _instruction(schema, org, user, 10)
    _receipt(schema, org, user, 10, chat="42")
    from_binding = _instruction(schema, org, user, 11)
    _binding(schema, org, user, chat="42")
    _instruction(schema, org, user, 12, age="30 days")  # too old to matter: not backfilled
    with schema.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO telegram_conversation_state (id, organization_id, bot_id, chat_id, "
                "last_update_id, recent_update_ids, turns, created_at, updated_at) VALUES "
                "(:id, :org, 'bot', '42', 500, '[10, 20, 21]', '[]', now(), now())"
            ),
            {"id": uuid4(), "org": org},
        )

    command.upgrade(_config(), _LEDGER)
    ledger = _ledger(schema)
    assert ledger[10] == ("42", from_receipt)  # the instruction's own id is kept on overlap
    assert ledger[11] == ("42", from_binding)
    assert 12 not in ledger
    assert {20, 21} <= set(ledger) and 500 not in ledger  # no range read from the high water
    assert "uq_telegram_trade_instructions_update" in _unique_names(schema)

    command.upgrade(_config(), _MEMORY)
    columns = {c["name"] for c in inspect(schema).get_columns("telegram_conversation_state")}
    assert {"version", "user_id"} <= columns
    # Owner decision (Sofien, 2026-12-15): legacy chat memory is cleared on deploy, after
    # c9tgreplay001 has copied its replay window into the ledger.
    assert _conversation_rows(schema) == 0
    assert {20, 21} <= set(_ledger(schema))

    command.downgrade(_config(), _BEFORE)
    assert "uq_telegram_trade_instructions_update" in _unique_names(schema)
    assert "telegram_update_replay_ledger" not in inspect(schema).get_table_names()
    columns = {c["name"] for c in inspect(schema).get_columns("telegram_conversation_state")}
    assert not {"version", "user_id"} & columns


def _conversation_rows(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(text("SELECT count(*) FROM telegram_conversation_state")).scalar_one()
        )


def test_memory_upgrade_clears_legacy_chat_memory_including_pending(schema: Engine) -> None:
    org, _ = _owner(schema)
    command.upgrade(_config(), _LEDGER)
    with schema.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO telegram_conversation_state (id, organization_id, bot_id, chat_id, "
                "last_update_id, recent_update_ids, turns, pending, pending_expires_at, "
                "created_at, updated_at) VALUES (:id, :org, 'bot', '42', 7, '[7]', "
                '\'[{"role": "user", "text": "buy"}]\', \'{"kind": "confirm"}\', '
                "now() + interval '1 hour', now(), now())"
            ),
            {"id": uuid4(), "org": org},
        )
    assert _conversation_rows(schema) == 1

    command.upgrade(_config(), _MEMORY)
    assert _conversation_rows(schema) == 0


def test_memory_downgrade_clears_owner_bound_memory(schema: Engine) -> None:
    """Memory saved under owner/version rules does not leak to code that has neither."""
    org, user = _owner(schema)
    command.upgrade(_config(), _MEMORY)
    with schema.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO telegram_conversation_state (id, organization_id, user_id, bot_id, "
                "chat_id, last_update_id, recent_update_ids, turns, version, created_at, "
                "updated_at) VALUES (:id, :org, :user, 'bot', '42', 7, '[]', '[]', 3, now(), now())"
            ),
            {"id": uuid4(), "org": org, "user": user},
        )

    command.downgrade(_config(), _LEDGER)
    assert _conversation_rows(schema) == 0
    columns = {c["name"] for c in inspect(schema).get_columns("telegram_conversation_state")}
    assert not {"version", "user_id"} & columns


def test_preflight_refuses_an_unattributable_recent_instruction(schema: Engine) -> None:
    org, user = _owner(schema)
    _instruction(schema, org, user, 10)  # no receipt and no binding: which chat?
    with pytest.raises(RuntimeError, match="c9tgreplay001 preflight"):
        command.upgrade(_config(), _LEDGER)
    assert "telegram_update_replay_ledger" not in inspect(schema).get_table_names()


def test_head_rejects_duplicate_instruction_update_ids(schema: Engine) -> None:
    command.upgrade(_config(), "head")
    org, user = _owner(schema)
    _instruction(schema, org, user, 77)
    with pytest.raises(IntegrityError, match="uq_telegram_trade_instructions_update"):
        _instruction(schema, org, user, 77)
    assert "uq_telegram_trade_instructions_update" in _unique_names(schema)
    assert "ix_telegram_trade_instructions_update" not in {
        index["name"] for index in inspect(schema).get_indexes("telegram_trade_instructions")
    }

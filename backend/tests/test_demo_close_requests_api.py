"""Owner "Close now" API and request record for the bot's open BloFin demo ladder trades.

- Owner only: a trader member and a guest sandbox are refused; nothing is recorded.
- Only open ladder trades of the configured governed demo account are listed and closable.
- A request is durable (an audit event on the command) and idempotent; "close all"
  requests every open one once; a refused request can be asked again.
- Refused with a clear reason while demo partial exits are off.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select, text

from app.db.models import (
    AuditLog,
    ExecutionCommand,
    JournalTrade,
    Membership,
    TradePlanRevision,
    User,
)
from app.schemas.common import (
    AuditEventType,
    JournalTradeSource,
    JournalTradeStatus,
    MembershipRole,
    TradeDirection,
)
from app.schemas.execution_protocol import ExecutionCommandOutcome
from app.schemas.trade_plan import AccountMode, PlanOperation
from app.security.passwords import hash_password
from app.services.demo_close_requests import (
    OWNER_CLOSE_EXIT_REASON,
    demo_close_state,
    record_demo_close_event,
)
from app.services.demo_trade_telegram import _exit_words
from tests.test_guest_demo import PASSWORD, SOFIEN_ORG, SOFIEN_USER, Env, _make_env
from tests.test_partial_exit_demo import four_target_payload

ACCOUNT = uuid.UUID("00000000-0000-0000-0000-00000000ac01")
TRADER = uuid.UUID("00000000-0000-0000-0000-00000000aa12")
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
BASE = "/autonomous/demo-trades"


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    monkeypatch.setattr(
        "app.services.demo_close_requests.partial_exits_enabled", lambda settings, venue: True
    )
    yield from _make_env(
        governed_blofin_demo_organization_id=str(SOFIEN_ORG),
        governed_blofin_demo_user_id=str(SOFIEN_USER),
        governed_blofin_demo_account_id=str(ACCOUNT),
    )


def _hash(seed: str) -> str:
    return hashlib.sha256(seed.encode()).hexdigest()


def _seed_trade(
    env: Env,
    *,
    symbol: str = "SOL-USDT",
    ladder: bool = True,
    status: JournalTradeStatus = JournalTradeStatus.OPEN,
    account: uuid.UUID = ACCOUNT,
) -> uuid.UUID:
    """One governed demo command with its plan and Journal trade (foreign keys off)."""

    payload: dict[str, Any] = four_target_payload()
    if not ladder:
        risk = dict(payload["risk_and_exits"])
        risk["targets"] = risk["targets"][:1]
        risk["runner"] = {**risk["runner"], "enabled": False}
        payload = {**payload, "risk_and_exits": risk}
    command_id, revision_id, plan_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with env.factory() as session:
        session.execute(text("PRAGMA foreign_keys=OFF"))
        session.add(
            TradePlanRevision(
                id=revision_id,
                plan_id=plan_id,
                organization_id=SOFIEN_ORG,
                user_id=SOFIEN_USER,
                account_id=account,
                schema_version="CanonicalTradePlanContentV1",
                operation=PlanOperation.SUBMIT_ENTRY,
                strategy_version_id=uuid.uuid4(),
                setup_definition_id=uuid.uuid4(),
                candidate_id=uuid.uuid4(),
                plan_authority="paper_validation",
                expected_account_mode=AccountMode.NET,
                permission_attestation_id=uuid.uuid4(),
                permission_attestation_version="1",
                execution_venue="BLOFIN_DEMO",
                execution_instrument=symbol,
                execution_policy_version="governed-blofin-demo/v1",
                valid_from=NOW - timedelta(hours=2),
                valid_until=NOW - timedelta(hours=1),
                semantic_payload=payload,
                correlation_id=uuid.uuid4(),
                content_hash=_hash(f"plan:{command_id}"),
            )
        )
        session.add(
            ExecutionCommand(
                id=command_id,
                organization_id=SOFIEN_ORG,
                user_id=SOFIEN_USER,
                account_id=account,
                operation=PlanOperation.SUBMIT_ENTRY,
                operation_namespace="alphatrade/submit-entry/v1",
                plan_id=plan_id,
                revision_id=revision_id,
                authorization_id=uuid.uuid4(),
                plan_content_hash=_hash(f"plan:{command_id}"),
                canonical_payload_hash=_hash(f"payload:{command_id}"),
                opaque_idempotency_key=str(command_id),
                correlation_id=uuid.uuid4(),
                outcome=ExecutionCommandOutcome.ALLOW,
            )
        )
        session.add(
            JournalTrade(
                organization_id=SOFIEN_ORG,
                user_id=SOFIEN_USER,
                source=JournalTradeSource.PAPER_EXECUTION,
                status=status,
                symbol=symbol.replace("-", ""),
                exchange="BLOFIN_DEMO",
                timeframe="15m",
                direction=TradeDirection.LONG,
                entry_price=Decimal("100"),
                entry_time=NOW - timedelta(minutes=90),
                execution_lifecycle_id=command_id,
            )
        )
        session.commit()
        session.execute(text("PRAGMA foreign_keys=ON"))
    return command_id


def _trader_headers(env: Env) -> dict[str, str]:
    with env.factory() as session:
        session.add(
            User(
                id=TRADER,
                email="trader@test.example",
                hashed_password=hash_password(PASSWORD, env.settings),
                email_verified=True,
            )
        )
        session.flush()
        session.add(
            Membership(user_id=TRADER, organization_id=SOFIEN_ORG, role=MembershipRole.TRADER)
        )
        session.commit()
    login = env.client.post(
        "/auth/login", json={"email": "trader@test.example", "password": PASSWORD}
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['tokens']['access_token']}"}


def _events(env: Env, command_id: uuid.UUID) -> list[AuditEventType]:
    with env.factory() as session:
        return list(
            session.scalars(select(AuditLog.action).where(AuditLog.resource_id == str(command_id)))
        )


def test_owner_lists_only_open_ladder_trades_of_the_governed_account(env: Env) -> None:
    ladder = _seed_trade(env)
    _seed_trade(env, symbol="BTC-USDT", ladder=False)
    _seed_trade(env, symbol="ETH-USDT", status=JournalTradeStatus.CLOSED)
    _seed_trade(env, symbol="XRP-USDT", account=uuid.uuid4())
    response = env.client.get(BASE, headers=env.sofien_headers())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["enabled"] is True
    assert [(i["command_id"], i["symbol"], i["close_status"]) for i in body["items"]] == [
        (str(ladder), "SOLUSDT", "none")
    ]


def test_owner_close_is_recorded_once_and_is_idempotent(env: Env) -> None:
    command_id = _seed_trade(env)
    headers = env.sofien_headers()
    first = env.client.post(f"{BASE}/{command_id}/close", headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["close_status"] == "requested"
    second = env.client.post(f"{BASE}/{command_id}/close", headers=headers)
    assert second.json()["close_status"] == "requested"
    assert _events(env, command_id) == [AuditEventType.DEMO_CLOSE_REQUESTED]
    listed = env.client.get(BASE, headers=headers).json()["items"]
    assert listed[0]["close_status"] == "requested"


def test_close_all_requests_every_open_trade_once(env: Env) -> None:
    first, second = _seed_trade(env), _seed_trade(env, symbol="BTC-USDT")
    headers = env.sofien_headers()
    env.client.post(f"{BASE}/{first}/close", headers=headers)
    response = env.client.post(f"{BASE}/close-all", headers=headers)
    assert response.status_code == 200, response.text
    assert {i["close_status"] for i in response.json()} == {"requested"}
    assert _events(env, first) == [AuditEventType.DEMO_CLOSE_REQUESTED]
    assert _events(env, second) == [AuditEventType.DEMO_CLOSE_REQUESTED]


def test_unknown_or_closed_trade_is_not_found(env: Env) -> None:
    closed = _seed_trade(env, status=JournalTradeStatus.CLOSED)
    headers = env.sofien_headers()
    for command_id in (closed, uuid.uuid4()):
        response = env.client.post(f"{BASE}/{command_id}/close", headers=headers)
        assert response.status_code == 404, response.text
    assert _events(env, closed) == []


def test_a_trader_member_is_refused(env: Env) -> None:
    command_id = _seed_trade(env)
    headers = _trader_headers(env)
    assert env.client.get(BASE, headers=headers).status_code == 403
    assert env.client.post(f"{BASE}/{command_id}/close", headers=headers).status_code == 403
    assert env.client.post(f"{BASE}/close-all", headers=headers).status_code == 403
    assert _events(env, command_id) == []


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", BASE), ("POST", f"{BASE}/close-all"), ("POST", f"{BASE}/{uuid.uuid4()}/close")],
)
def test_a_guest_sandbox_is_refused(env: Env, method: str, path: str) -> None:
    headers = env.headers(env.start_guest())
    response = env.client.request(method, path, headers=headers)
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "guest_sandbox_blocked"


def test_refused_while_demo_partial_exits_are_off(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    command_id = _seed_trade(env)
    monkeypatch.setattr(
        "app.services.demo_close_requests.partial_exits_enabled", lambda settings, venue: False
    )
    headers = env.sofien_headers()
    response = env.client.post(f"{BASE}/{command_id}/close", headers=headers)
    assert response.status_code == 409
    assert response.json()["error"]["details"]["reason"] == "demo_partial_exits_disabled"
    assert env.client.get(BASE, headers=headers).json()["enabled"] is False
    assert _events(env, command_id) == []


def test_worker_events_sent_refused_and_a_new_request(env: Env) -> None:
    command_id = _seed_trade(env)
    headers = env.sofien_headers()
    env.client.post(f"{BASE}/{command_id}/close", headers=headers)
    with env.factory() as session:
        command = session.get(ExecutionCommand, command_id)
        assert command is not None
        sent = {"command": command, "event": "sent", "at": NOW, "client_order_ids": ("cn0",)}
        assert record_demo_close_event(session, **sent)  # type: ignore[arg-type]
        assert not record_demo_close_event(session, **sent)  # type: ignore[arg-type]
        session.commit()
        state = demo_close_state(session, organization_id=SOFIEN_ORG, command_id=command_id)
        assert (state.status, state.open) == ("sent", True)
        assert record_demo_close_event(
            session, command=command, event="refused", at=NOW, reason="unexplained_order"
        )
        assert not record_demo_close_event(
            session, command=command, event="refused", at=NOW, reason="unexplained_order"
        )
        session.commit()
    item = env.client.get(BASE, headers=headers).json()["items"][0]
    assert (item["close_status"], item["close_reason"]) == ("refused", "unexplained_order")
    again = env.client.post(f"{BASE}/{command_id}/close", headers=headers).json()
    assert again["close_status"] == "requested" and again["close_reason"] is None


def test_failed_sends_are_counted_and_do_not_mark_the_request_sent(env: Env) -> None:
    command_id = _seed_trade(env)
    env.client.post(f"{BASE}/{command_id}/close", headers=env.sofien_headers())
    with env.factory() as session:
        command = session.get(ExecutionCommand, command_id)
        assert command is not None
        for _ in range(2):
            assert record_demo_close_event(session, command=command, event="failed", at=NOW)
        session.commit()
        state = demo_close_state(session, organization_id=SOFIEN_ORG, command_id=command_id)
    assert (state.status, state.attempts, state.open) == ("requested", 2, True)


def test_no_event_is_recorded_without_an_open_request(env: Env) -> None:
    command_id = _seed_trade(env)
    with env.factory() as session:
        command = session.get(ExecutionCommand, command_id)
        assert command is not None
        assert not record_demo_close_event(session, command=command, event="refused", at=NOW)
    assert _events(env, command_id) == []


def test_the_closed_page_says_the_owner_closed_it() -> None:
    assert _exit_words(OWNER_CLOSE_EXIT_REASON) == "closed by the owner (Close now)"
    assert _exit_words("verified_blofin_demo_normal") == "closed by the bot"

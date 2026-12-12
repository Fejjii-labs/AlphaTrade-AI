"""Runtime read-only key check and the live journal worker gates. No network."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.core.config import Settings
from app.providers.exchange.errors import ExchangeAuthError, ExchangeUnavailableError
from app.services.blofin_live_key_check import live_key_refusal
from app.workers.blofin_live_journal import BloFinLiveJournalCycle, live_gate_reason

ORG = uuid.UUID("00000000-0000-0000-0000-00000000c101")
NOW = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        ({"uid": "1", "readOnly": 1, "ips": ["1.2.3.4"]}, None),
        ({"uid": "1", "readOnly": "1", "type": 1, "ips": ["1.2.3.4"]}, None),
        ([{"uid": "1", "readOnly": 1, "ips": ["1.2.3.4"]}], None),
        ({"uid": "1", "readOnly": 1}, "key_not_ip_bound"),
        ({"uid": "1", "readOnly": 1, "ips": []}, "key_not_ip_bound"),
        ({"uid": "1", "readOnly": 1, "ips": [""]}, "key_not_ip_bound"),
        ({"uid": "1", "readOnly": 1, "ips": "1.2.3.4"}, "key_not_ip_bound"),
        ({"readOnly": 1, "read_only": 0, "ips": ["1.2.3.4"]}, "key_permission_unclear"),
        ({"readOnly": 1, "read_only": "1", "ips": ["1.2.3.4"]}, None),
        ({"uid": "1", "readOnly": 0}, "key_not_read_only"),
        ({"uid": "1", "readOnly": "0"}, "key_not_read_only"),
        ({"uid": "1"}, "key_permission_unclear"),
        ({"uid": "1", "readOnly": None}, "key_permission_unclear"),
        ({"uid": "1", "readOnly": 2}, "key_permission_unclear"),
        ({"uid": "1", "readOnly": "maybe"}, "key_permission_unclear"),
        ({"uid": "1", "readOnly": True}, "key_permission_unclear"),
        ({}, "key_permission_unclear"),
        (
            {"readOnly": 1, "ips": ["1.1.1.1"], "permissions": ["read", "trade"]},
            "key_trade_permission",
        ),
        (
            {"readOnly": 1, "ips": ["1.1.1.1"], "permissions": "read,transfer"},
            "key_transfer_permission",
        ),
        ({"readOnly": 1, "ips": ["1.1.1.1"], "withdraw": True}, "key_withdraw_permission"),
        ({"readOnly": 1, "ips": ["1.1.1.1"], "transfer": 1}, "key_transfer_permission"),
        ({"readOnly": 0, "withdraw": True}, "key_withdraw_permission"),
        (None, "key_info_unavailable"),
        ("ok", "key_info_unavailable"),
        ([], "key_info_unavailable"),
        ([{"readOnly": 1}, {"readOnly": 0}], "key_info_unavailable"),
    ],
)
def test_only_a_provably_read_only_key_is_accepted(payload: Any, reason: str | None) -> None:
    assert live_key_refusal(payload) == reason


def _settings(**updates: object) -> Settings:
    base: dict[str, object] = {
        "environment": "local",
        "execution_mode": "paper",
        "enable_real_trading": False,
        "exchange_mode": "paper_internal",
        "provider_mode": "mock",
        "blofin_live_journal_enabled": True,
        "blofin_live_readonly_api_key": "k",
        "blofin_live_readonly_api_secret": "s",
        "blofin_live_readonly_api_passphrase": "p",
        "blofin_live_journal_organization_id": str(ORG),
    }
    base.update(updates)
    return Settings(_env_file=None, **base)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("updates", "reason"),
    [
        ({"blofin_live_journal_enabled": False}, "live_journal_disabled"),
        ({"blofin_live_readonly_api_key": ""}, "live_credentials_required"),
        ({"blofin_live_readonly_api_secret": " "}, "live_credentials_required"),
        ({"blofin_live_readonly_api_passphrase": ""}, "live_credentials_required"),
        ({"blofin_live_journal_organization_id": ""}, "live_organization_unpinned"),
        ({"blofin_live_journal_organization_id": "not-a-uuid"}, "live_organization_unpinned"),
        ({}, None),
    ],
)
def test_gates_default_closed(updates: dict[str, object], reason: str | None) -> None:
    assert live_gate_reason(_settings(**updates)) == reason


def test_defaults_are_all_off() -> None:
    settings = Settings(_env_file=None, environment="local")
    assert settings.blofin_live_journal_enabled is False
    assert settings.blofin_live_readonly_configured is False
    assert live_gate_reason(settings) == "live_journal_disabled"


class _Session:
    def rollback(self) -> None: ...
    def close(self) -> None: ...
    def commit(self) -> None: ...


class _KeyClient:
    def __init__(self, payload: Any = None, error: Exception | None = None) -> None:
        self.payload, self.error, self.calls = payload, error, []

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        self.calls.append((method, path))
        if self.error is not None:
            raise self.error
        return self.payload


def _cycle(client: _KeyClient, alerts: list[str], **settings: object) -> BloFinLiveJournalCycle:
    clock = {"now": NOW}
    cycle = BloFinLiveJournalCycle(
        _settings(**settings),
        clock=lambda: clock["now"],
        client_factory=lambda _s: client,
        session_factory=_Session,
        alert=lambda _s, reason, _n: alerts.append(reason),
    )
    cycle._clock_state = clock  # type: ignore[attr-defined]
    return cycle


def test_closed_gate_builds_no_client_and_reads_nothing() -> None:
    built: list[int] = []
    cycle = BloFinLiveJournalCycle(
        _settings(blofin_live_journal_enabled=False),
        client_factory=lambda _s: built.append(1),  # type: ignore[arg-type,return-value]
    )
    outcome = cycle()
    assert (outcome.status, outcome.error) == ("skipped", "live_journal_disabled")
    assert built == []


@pytest.mark.parametrize(
    "payload", [{"readOnly": 0}, {"uid": "x"}, {"readOnly": 1, "ips": ["1.1.1.1"], "trade": True}]
)
def test_refused_key_reads_only_the_key_info_and_pages_once(payload: dict[str, Any]) -> None:
    client, alerts = _KeyClient(payload), []
    cycle = _cycle(client, alerts)
    outcome = cycle()
    assert outcome.status == "degraded"
    assert outcome.error in {
        "key_not_read_only",
        "key_permission_unclear",
        "key_trade_permission",
    }
    assert client.calls == [("GET", "/api/v1/user/query-apikey")]
    # Next cycles, after the backoff and interval, refuse again and do not page again.
    for hours in (1, 2, 3):
        cycle._clock_state["now"] = NOW + timedelta(hours=hours)  # type: ignore[attr-defined]
        assert cycle().status == "degraded"
    assert alerts == [outcome.error]
    assert {call[1] for call in client.calls} == {"/api/v1/user/query-apikey"}


def test_unreadable_or_rejected_key_info_refuses() -> None:
    client, alerts = _KeyClient(error=ExchangeAuthError("nope")), []
    assert _cycle(client, alerts)().error == "key_check_rejected"
    assert alerts == ["key_check_rejected"]


def test_transient_failure_fails_closed_without_paging() -> None:
    client, alerts = _KeyClient(error=ExchangeUnavailableError("503")), []
    outcome = _cycle(client, alerts)()
    assert (outcome.status, outcome.error) == ("degraded", "key_check_unavailable")
    assert alerts == [] and client.calls == [("GET", "/api/v1/user/query-apikey")]


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        ({"readOnly": 1}, None),
        ({"readOnly": 1, "ips": []}, None),
        ({"readOnly": 1, "ips": ["1.2.3.4"]}, None),
        # The opt-in relaxes the IP rule only. Everything else still refuses.
        ({"readOnly": 1, "ips": [""]}, "key_not_ip_bound"),
        ({"readOnly": 1, "ips": "1.2.3.4"}, "key_not_ip_bound"),
        ({"readOnly": 0}, "key_not_read_only"),
        ({"readOnly": 1, "trade": True}, "key_trade_permission"),
        ({"readOnly": 1, "transfer": 1}, "key_transfer_permission"),
        ({"readOnly": 1, "withdraw": True}, "key_withdraw_permission"),
        ({"ips": []}, "key_permission_unclear"),
    ],
)
def test_unbound_opt_in_relaxes_only_the_ip_rule(payload: Any, reason: str | None) -> None:
    assert live_key_refusal(payload, allow_unbound=True) == reason


def test_unbound_key_is_refused_by_default_and_accepted_with_the_opt_in() -> None:
    from app.workers.blofin_live_journal import BloFinLiveJournalCycle

    unbound = {"uid": "x", "readOnly": 1, "ips": []}
    alerts: list[str] = []
    default = _cycle(_KeyClient(unbound), alerts)
    assert default._key_refusal(_KeyClient(unbound)) == "key_not_ip_bound"
    assert alerts == ["key_not_ip_bound"]
    assert Settings(_env_file=None, environment="local").blofin_live_allow_unbound_key is False

    accepted: list[str] = []
    opted = BloFinLiveJournalCycle(
        _settings(blofin_live_allow_unbound_key=True),
        clock=lambda: NOW,
        session_factory=_Session,
        alert=lambda _s, reason, _n: accepted.append(reason),
    )
    assert opted._key_refusal(_KeyClient(unbound)) is None
    assert accepted == []
    # Read+Trade is still refused with the opt-in on.
    assert opted._key_refusal(_KeyClient({"readOnly": 0, "ips": []})) == "key_not_read_only"


def _ms(when: datetime) -> str:
    return str(int(when.timestamp() * 1000))


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"expireTime": _ms(NOW)}, NOW),
        ({"expireTime": int(_ms(NOW))}, NOW),
        ([{"expireTime": _ms(NOW)}], NOW),
        ({"expireTime": "0"}, None),
        ({"expireTime": ""}, None),
        ({"expireTime": "soon"}, None),
        ({"expireTime": True}, None),
        ({}, None),
        (None, None),
    ],
)
def test_key_expiry_is_parsed_strictly(payload: Any, expected: datetime | None) -> None:
    from app.services.blofin_live_key_check import key_expires_at

    assert key_expires_at(payload) == expected


def _expiring_cycle(
    expires: datetime,
) -> tuple[BloFinLiveJournalCycle, list[str], dict[str, datetime]]:
    clock = {"now": NOW}
    warned: list[str] = []
    cycle = BloFinLiveJournalCycle(
        _settings(),
        clock=lambda: clock["now"],
        session_factory=_Session,
        alert=lambda *_a: pytest.fail("an accepted key must not page a refusal"),
        expiry_alert=lambda _s, exp, now: warned.append(now.date().isoformat()),
    )
    return cycle, warned, clock


def test_key_expiring_within_seven_days_warns_once_a_day() -> None:
    payload = {"readOnly": 1, "ips": ["1.1.1.1"], "expireTime": _ms(NOW + timedelta(days=5))}
    cycle, warned, clock = _expiring_cycle(NOW + timedelta(days=5))
    assert cycle._key_refusal(_KeyClient(payload)) is None
    clock["now"] = NOW + timedelta(hours=3)
    assert cycle._key_refusal(_KeyClient(payload)) is None
    assert warned == ["2026-12-01"]
    clock["now"] = NOW + timedelta(days=1)
    assert cycle._key_refusal(_KeyClient(payload)) is None
    assert warned == ["2026-12-01", "2026-12-02"]


def test_key_far_from_expiry_or_without_expiry_does_not_warn() -> None:
    for expire in (_ms(NOW + timedelta(days=30)), "0"):
        cycle, warned, _ = _expiring_cycle(NOW)
        payload = {"readOnly": 1, "ips": ["1.1.1.1"], "expireTime": expire}
        assert cycle._key_refusal(_KeyClient(payload)) is None
        assert warned == []

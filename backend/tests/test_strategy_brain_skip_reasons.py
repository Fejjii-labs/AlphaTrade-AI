"""Why confirmed setups were not traded: counts from recorded paper decisions."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.api.routes.strategy_brain import read_overview
from app.db.strategy_brain import BrainSetupEventRow
from app.strategy_brain.skip_reasons import setup_skip_reason, skip_reason_counts
from tests.test_strategy_brain_nested import (  # noqa: F401
    _stored_setup,
    approved,
    postgres_tenant_store,
    tenant_store,
)

NOW = datetime(2026, 10, 26, 12, tzinfo=UTC)


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        # Refused before eligibility: risk_state is the loop's own reason code.
        (
            {"risk_state": "nested_stage_below_minimum_on_demo"},
            "nested_stage_below_minimum_on_demo",
        ),
        # Eligibility blocked: its first specific code.
        (
            {"risk_state": "blocked", "risk_reason_codes": ["eligible", "blocked_cooldown"]},
            "blocked_cooldown",
        ),
        # Eligible, then the plan refused: the newest code that is not a detector code.
        (
            {
                "risk_state": "eligible",
                "rule_results": ["impulse", "retracement"],
                "reason_codes": ["impulse", "retracement", "demo_price_invalidates_setup"],
                "risk_reason_codes": ["eligible"],
            },
            "demo_price_invalidates_setup",
        ),
        ({"risk_state": "eligible", "reason_codes": []}, "unknown"),
        ({}, "unknown"),
    ],
)
def test_setup_skip_reason_reads_the_paper_loop_reason(payload, expected):
    assert setup_skip_reason(payload) == expected


def _decision(org, setup_id, minutes, reason, kind="paper_decision"):
    return BrainSetupEventRow(
        id=uuid4(),
        organization_id=org,
        setup_id=setup_id,
        kind=kind,
        occurred_at=NOW - timedelta(minutes=minutes),
        payload={"risk_state": reason, "reason_codes": [reason]},
    )


@pytest.mark.parametrize("store", ["tenant_store", "postgres_tenant_store"])
def test_counts_each_untraded_setup_once_by_its_latest_decision(store, request):
    session, org, user = request.getfixturevalue(store)
    template = approved(session, org, user)
    a, b, c = (_stored_setup(template, org, NOW - timedelta(hours=i)) for i in (1, 2, 3))
    traded = _stored_setup(template, org, NOW - timedelta(hours=4))
    traded.journal_trade_id = uuid4()
    other_family = _stored_setup(template, org, NOW - timedelta(hours=1), {"family": "sfp"})
    old = _stored_setup(template, org, NOW - timedelta(days=9))
    session.add_all([a, b, c, traded, other_family, old])
    session.flush()
    session.add_all(
        [
            # a: re-decided, the latest reason wins.
            _decision(org, a.id, 30, "nested_timeframe_disabled_on_demo"),
            _decision(org, a.id, 10, "nested_stage_below_minimum_on_demo"),
            _decision(org, b.id, 10, "nested_stage_below_minimum_on_demo"),
            _decision(org, c.id, 10, "demo_price_invalidates_setup"),
            # Ignored: other events, traded setups, other families and setups before `since`.
            _decision(org, c.id, 5, "CONFIRMED", kind="system_observation"),
            _decision(org, traded.id, 10, "demo_quote_stale"),
            _decision(org, other_family.id, 10, "sfp_execution_plan_not_authorized"),
            _decision(org, old.id, 10, "demo_quote_stale"),
        ]
    )
    session.commit()

    counts = skip_reason_counts(
        session,
        organization_id=org,
        family="nested_continuation",
        since=NOW - timedelta(days=7),
    )
    assert counts == [
        {"reason_code": "nested_stage_below_minimum_on_demo", "count": 2},
        {"reason_code": "demo_price_invalidates_setup", "count": 1},
    ]
    assert skip_reason_counts(session, organization_id=uuid4()) == []


def test_overview_route_adds_skip_reasons_for_the_same_scope(tenant_store):  # noqa: F811
    session, org, user = tenant_store
    template = approved(session, org, user)
    setup = _stored_setup(template, org, NOW - timedelta(hours=1))
    session.add(setup)
    session.flush()
    session.add(_decision(org, setup.id, 10, "dline_timeframe_disabled_on_demo"))
    session.commit()

    tenant = SimpleNamespace(organization_id=org, user_id=user)
    view = read_overview(tenant, session, family="nested_continuation")
    assert view["skip_reasons"] == [{"reason_code": "dline_timeframe_disabled_on_demo", "count": 1}]
    assert read_overview(tenant, session, family="sfp")["skip_reasons"] == []

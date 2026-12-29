"""D-line half size on BloFin DEMO: GOVERNED_DEMO_DLINE_RISK_PERCENT (Sofien, 29 Dec 2026).

When set, D-line demo plans are sized at the smaller of the normal risk per trade
and this percent. Unset keeps today's behaviour. Nested and SFP are unchanged.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.config import Settings
from app.providers.exchange.demo_order_book import DemoOrderBook
from app.services.demo_risk_v2 import (
    FAMILY_RISK_INPUT,
    demo_v2_claim_refusal,
    plan_family_risk_percent,
)
from tests.test_dline_live_wiring import demo_loop, demo_settings, live_spec

D = Decimal


def _stop_cash(terms: Any) -> Decimal:
    return terms.quantity.value * abs(  # type: ignore[no-any-return]
        terms.basis_policy.execution_price.value - terms.risk_and_exits.stop.value
    )


def _dline_plan(settings_changes: dict[str, Any] | None = None, *, normal: str = "1") -> Any:
    loop, kwargs = demo_loop(demo_settings(**(settings_changes or {})))
    kwargs["policy"].authored_spec = live_spec(entry_mode="breakout")
    loop._demo_risk_config.risk_per_trade_pct = D(normal)
    return loop._plan_terms(**kwargs)


# ------------------------------------------------------------------- settings


def test_dline_risk_setting_defaults_to_unset() -> None:
    assert Settings(_env_file=None).governed_demo_dline_risk_percent is None
    assert (
        Settings(
            _env_file=None, governed_demo_dline_risk_percent=""
        ).governed_demo_dline_risk_percent
        is None
    )
    assert Settings(
        _env_file=None, governed_demo_dline_risk_percent="0.5"
    ).governed_demo_dline_risk_percent == D("0.5")


@pytest.mark.parametrize("bad", ["0", "-0.1", "5.01", "abc"])
def test_dline_risk_setting_rejects_invalid_values(bad: str) -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, governed_demo_dline_risk_percent=bad)


# ------------------------------------------------------------- v2 sizing (live)


def test_v2_dline_plan_is_sized_at_half_risk_when_set() -> None:
    terms = _dline_plan({"governed_demo_dline_risk_percent": D("0.5")})
    assert not isinstance(terms, str), terms
    budget = D("10000") * D("0.5") / 100
    assert budget * D("0.8") < _stop_cash(terms) <= budget
    assert plan_family_risk_percent(terms) == D("0.5")
    notes = terms.presentation_metadata.notes
    assert "D-line attempt=" in notes  # the D-line notes are kept
    assert "D-line: risk 0.5% of demo equity." in notes


def test_v2_dline_plan_unset_keeps_the_normal_risk() -> None:
    terms = _dline_plan()
    assert not isinstance(terms, str), terms
    assert D("90") < _stop_cash(terms) <= D("100")
    assert plan_family_risk_percent(terms) is None
    assert FAMILY_RISK_INPUT not in {i.name for i in terms.calculation_inputs}
    assert "D-line: risk" not in terms.presentation_metadata.notes


def test_v2_dline_setting_above_normal_never_lifts_risk() -> None:
    terms = _dline_plan({"governed_demo_dline_risk_percent": D("2")}, normal="1")
    assert not isinstance(terms, str), terms
    assert D("90") < _stop_cash(terms) <= D("100")
    assert plan_family_risk_percent(terms) == D("1")


def test_v2_dline_setting_is_capped_by_a_lower_normal_risk() -> None:
    terms = _dline_plan({"governed_demo_dline_risk_percent": D("0.5")}, normal="0.25")
    assert not isinstance(terms, str), terms
    assert _stop_cash(terms) <= D("25")
    assert plan_family_risk_percent(terms) == D("0.25")


def test_v2_dline_split_entry_halves_the_half_risk() -> None:
    loop, kwargs = demo_loop(demo_settings(governed_demo_dline_risk_percent=D("0.5")))
    terms = loop._plan_terms(**kwargs)  # default fixture spec: split entry
    assert not isinstance(terms, str), terms
    assert D("20") < _stop_cash(terms) <= D("25")
    assert plan_family_risk_percent(terms) == D("0.5")


def test_claim_rechecks_a_dline_plan_at_its_family_risk() -> None:
    from app.services.demo_risk_v2 import family_risk_payload

    payload = family_risk_payload(D("0.5"), family="dline")
    family = SimpleNamespace(name=payload["name"], result_value=payload["result_value"])
    config = SimpleNamespace(
        leverage=D("10"),
        margin_mode="isolated",
        grades_gate_entries=False,
        grade_risk_overrides={},
        risk_per_trade_pct=D("1"),
        daily_stop_pct=D("5"),
    )
    session = SimpleNamespace(get=lambda *a, **k: config)
    accounting = SimpleNamespace(actual_daily_loss=D("0"), demo_reserved_daily_loss=D("0"))

    def plan(risk: str) -> Any:
        return SimpleNamespace(
            risk_and_exits=SimpleNamespace(
                margin_assumption_version="2",
                leverage=D("10"),
                risk_budget=SimpleNamespace(value=D(risk)),
            ),
            margin_mode=SimpleNamespace(value="ISOLATED"),
            calculation_inputs=(family,),
        )

    equity = D("10000")
    assert (
        demo_v2_claim_refusal(
            session,
            accounting,
            plan(
                "50",
            ),
            equity,
        )
        is None
    )  # type: ignore[arg-type]
    assert (
        demo_v2_claim_refusal(session, accounting, plan("60"), equity)  # type: ignore[arg-type]
        == "demo_depth_exceeds_risk_limit"
    )


# ------------------------------------------------------- other families unchanged


def test_sfp_keeps_its_own_risk_when_dline_setting_is_set() -> None:
    from tests.test_sfp_forward_test import _v2_sfp_loop

    loop, kwargs = _v2_sfp_loop(governed_demo_dline_risk_percent=D("0.5"))
    terms = loop._plan_terms(**kwargs)
    assert not isinstance(terms, str), terms
    assert plan_family_risk_percent(terms) == D("0.25")
    assert terms.presentation_metadata.notes == "SFP forward test: risk 0.25% of demo equity."


def test_nested_plan_keeps_the_normal_risk_when_dline_setting_is_set(monkeypatch) -> None:
    base = _nested_plan(None, monkeypatch)
    capped = _nested_plan(D("0.5"), monkeypatch)
    assert not isinstance(base, str), base
    assert not isinstance(capped, str), capped
    assert capped.quantity.value == base.quantity.value
    assert _stop_cash(capped) == _stop_cash(base)
    assert plan_family_risk_percent(capped) is None
    assert capped.presentation_metadata.notes is None or "risk" not in (
        capped.presentation_metadata.notes
    )


def _nested_plan(percent: Decimal | None, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A Nested-style demo plan: the SFP fixture with a non-SFP, non-D-line spec."""

    from tests.test_sfp_forward_test import _v2_sfp_loop

    changes: dict[str, Any] = {
        "governed_demo_nested_timeframes": ["15m", "30m", "1h"],
        "governed_demo_nested_min_stage": "N1",
    }
    if percent is not None:
        changes["governed_demo_dline_risk_percent"] = percent
    loop, kwargs = _v2_sfp_loop(**changes)
    from datetime import timedelta

    from app.schemas.nested_continuation import NestedContinuationSpec
    from tests.test_strategy_brain_nested import PRICES, bars

    kwargs["policy"].authored_spec = NestedContinuationSpec(
        symbol="BTCUSDT", direction=kwargs["candidate"].direction
    )
    series = bars([*([105] * 243), *PRICES[:13]])
    price = series[-1].close
    observed = series[-1].interval_end
    side = loop._snapshot.book.side
    kwargs["assembled"] = SimpleNamespace(
        current_price=SimpleNamespace(
            price=price, bid=price, ask=price, source_time=observed, provider_symbol="BTCUSDT"
        ),
        evaluated_at=observed,
        trigger_bar=series[-1],
        bundle=SimpleNamespace(bars_15m=series, bars_4h=(), tick_size=D("0.1")),
    )
    kwargs["now"] = observed + timedelta(seconds=1)
    loop._leverage_config = SimpleNamespace(leverage_decimal=D("2"), margin_mode="isolated")
    loop._snapshot = replace(
        loop._snapshot,
        price=price,
        observed_at=kwargs["now"],
        account_leverage=D("2"),
        book=DemoOrderBook(kwargs["now"], side, ((price, D("1000000")),), ((price, D("1000000")),)),
    )
    return loop._plan_terms(**kwargs)


# ------------------------------------------------------------- journal notes


def test_journal_notes_name_the_dline_family() -> None:
    from app.services.demo_risk_v2 import family_risk_note

    terms = _dline_plan({"governed_demo_dline_risk_percent": D("0.5")})
    assert not isinstance(terms, str), terms
    assert family_risk_note(terms) == "D-line: risk 0.5% of demo equity."
    sfp_like = SimpleNamespace(
        calculation_inputs=(
            SimpleNamespace(
                name=FAMILY_RISK_INPUT,
                result_value=D("0.25"),
                formula_id="sfp-forward-test-risk",
            ),
        )
    )
    assert family_risk_note(sfp_like) == "SFP forward test: risk 0.25% of demo equity."
    assert family_risk_note(SimpleNamespace(calculation_inputs=())) is None


# ------------------------------------------------------- overview and snapshot


def test_trading_limits_overview_schema_has_dline_risk() -> None:
    from app.schemas.trading_limits import TradingLimitsOverview

    assert "dline_risk_percent" in TradingLimitsOverview.model_fields
    overview = TradingLimitsOverview(risk_model="legacy", simulator_equity_stop_percent=D("5"))
    assert overview.dline_risk_percent is None


def test_bot_settings_snapshot_publishes_dline_risk() -> None:
    import json

    from app.services.bot_settings_snapshot import BOT_SETTING_FIELDS, _decode, snapshot_payload

    assert "governed_demo_dline_risk_percent" in BOT_SETTING_FIELDS
    base = Settings(_env_file=None)
    unset = json.loads(snapshot_payload(base))
    assert unset["governed_demo_dline_risk_percent"] is None
    assert _decode(unset)["governed_demo_dline_risk_percent"] is None  # type: ignore[index]
    half = json.loads(
        snapshot_payload(Settings(_env_file=None, governed_demo_dline_risk_percent="0.5"))
    )
    assert half["governed_demo_dline_risk_percent"] == "0.5"
    assert _decode(half)["governed_demo_dline_risk_percent"] == D("0.5")  # type: ignore[index]
    # A snapshot published by the previous worker (without the new key) still decodes.
    old = dict(unset)
    del old["governed_demo_dline_risk_percent"]
    decoded = _decode(old)
    assert decoded is not None
    assert decoded["governed_demo_dline_risk_percent"] is None

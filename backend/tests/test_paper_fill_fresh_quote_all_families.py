"""SFP, Nested and D-line all take a fresh fill quote before the evidence gate.

Staging 2026-11-28 18:02 UTC: the fourth HYPEUSDT 1h scope confirmed a Nested
short, but its scan quote came from the 10s public quote cache filled by the
first scope, so it was already more than ``_QUOTE_FRESH_SECONDS`` old at the
gate and the setup was skipped as ``stale_evidence``. Only SFP re-read the
quote. These tests pin the shared fresh read and its fail-closed behaviour.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.evidence_pipeline.current_price import load_paper_fill_quote
from app.evidence_pipeline.types import AssembledCanonicalEvidence, EvidenceClockReport
from app.market_contracts.enums import Finality
from app.market_contracts.errors import RateLimitedError
from app.market_contracts.first_slice import first_slice_identity
from app.market_contracts.identity import binance_usdm_btcusdt
from app.schemas.common import Timeframe, TradeDirection
from app.schemas.nested_continuation import NestedContinuationSpec
from app.services import automated_paper_loop as paper_loop_module
from app.services.automated_paper_loop import (
    _QUOTE_FRESH_SECONDS,
    AutomatedPaperLoop,
    _evidence_refusal,
)
from app.services.governed_blofin_demo import GovernedBloFinDemoLoop
from app.signal_fusion.enums import SetupAssessmentState
from app.signal_fusion.memory import FrozenClock
from app.strategy_brain.dline.live import DlineLiveSpec
from app.strategy_brain.sfp.contracts import SfpSpec, sfp_research_v3_parameters
from tests.support.phase5_market import trade
from tests.test_dline_live import params as dline_params

# The gate time of the lost HYPEUSDT Nested short.
NOW = datetime(2026, 11, 28, 18, 2, 21, tzinfo=UTC)
CONNECTION = UUID("c44ea7de-0008-4000-8000-0000000f2e51")
SCAN_PRICE = Decimal("100000")
FRESH_PRICE = Decimal("99950")


class _TradeSource:
    """aggTrades stub: one trade at ``event_time``, or a scripted failure."""

    def __init__(self, *, event_time: datetime, price: Decimal, error: Exception | None = None):
        self.calls: list[dict[str, Any]] = []
        self._event_time = event_time
        self._price = price
        self._error = error

    def fetch_ordered_trades(self, **kwargs: Any) -> SimpleNamespace:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return SimpleNamespace(
            trades=[
                trade(
                    sequence=len(self.calls),
                    price=str(self._price),
                    quantity="0.01",
                    buyer_is_maker=False,
                    event_time=self._event_time,
                    receive_at=self._event_time,
                )
            ]
        )


def _nested() -> NestedContinuationSpec:
    return NestedContinuationSpec(symbol="BTCUSDT")


def _dline() -> DlineLiveSpec:
    return DlineLiveSpec(
        symbol="BTCUSDT", direction=TradeDirection.SHORT, parameters=dline_params()
    )


def _sfp() -> SfpSpec:
    return SfpSpec(
        symbol="BTCUSDT",
        trigger_timeframe=Timeframe.M15,
        direction=TradeDirection.SHORT,
        parameters=sfp_research_v3_parameters(),
    )


def _scan_assembly(*, quote_age_seconds: float) -> AssembledCanonicalEvidence:
    """The assembly a later scope of a symbol carries: a quote cached earlier in the batch."""

    identity = first_slice_identity(
        timeframe=Timeframe.H1, replay=False, is_live=True, instrument=binance_usdm_btcusdt()
    )
    traded_at = NOW - timedelta(seconds=quote_age_seconds)
    scan_quote = load_paper_fill_quote(
        _TradeSource(event_time=traded_at, price=SCAN_PRICE),  # type: ignore[arg-type]
        identity=identity,
        instrument=identity.instrument,
        evaluated_at=traded_at + timedelta(seconds=1),
        connection_id=CONNECTION,
        replay=False,
    )
    assert scan_quote.usable_as_current_market_price
    clocks = EvidenceClockReport(
        quote_source_time=scan_quote.source_time,
        quote_fresh=True,
        live_confirmation_window_open=True,
        trigger_finality=Finality.FINAL,
        trigger_interval_end=NOW - timedelta(minutes=2),
        historical_closed_evidence=False,
        closed_evidence_valid=True,
        subsequent_final_15m_count=0,
    )
    return AssembledCanonicalEvidence.model_construct(
        organization_id=uuid4(),
        replay=False,
        evaluated_at=traded_at + timedelta(seconds=1),
        identity=identity,
        connection_id=CONNECTION,
        current_price=scan_quote,
        clocks=clocks,
        trigger_bar=SimpleNamespace(finality=Finality.FINAL),
        evaluation_mark=scan_quote.price,
    )


def _loop(
    loop_class: type[AutomatedPaperLoop],
    source: object | None,
    monkeypatch: pytest.MonkeyPatch,
) -> AutomatedPaperLoop:
    settings = SimpleNamespace(global_kill_switch_active=False)
    loop = loop_class(
        SimpleNamespace(),  # type: ignore[arg-type]
        settings,  # type: ignore[arg-type]
        FrozenClock(NOW),
        market_source=source,
    )
    # Posture, lineage and the account are covered elsewhere. Here they pass,
    # and a missing account marks "got past the evidence gate" without DB writes.
    monkeypatch.setattr(loop, "_posture_refusal", lambda: None)
    monkeypatch.setattr(loop, "_account", lambda _session, _target: None)
    monkeypatch.setattr(paper_loop_module, "_lineage_refusal", lambda **_kwargs: None)
    return loop


def _continue(
    loop: AutomatedPaperLoop,
    assembled: AssembledCanonicalEvidence,
    spec: object,
    *,
    kill_switch_active: bool = False,
) -> Any:
    return loop.continue_confirmed_setup(
        SimpleNamespace(),  # type: ignore[arg-type]
        target=SimpleNamespace(),  # type: ignore[arg-type]
        candidate=SimpleNamespace(  # type: ignore[arg-type]
            candidate_id=uuid4(), direction=TradeDirection.SHORT
        ),
        assessment=SimpleNamespace(  # type: ignore[arg-type]
            state=SetupAssessmentState.CONFIRMED_SETUP
        ),
        window=SimpleNamespace(),  # type: ignore[arg-type]
        assembled=assembled,
        policy=SimpleNamespace(authored_spec=spec, evaluation_params=None),  # type: ignore[arg-type]
        kill_switch_active=kill_switch_active,
    )


LOOPS = pytest.mark.parametrize(
    "loop_class", [AutomatedPaperLoop, GovernedBloFinDemoLoop], ids=["paper", "demo"]
)
FAMILIES = pytest.mark.parametrize(
    "spec_factory", [_nested, _dline, _sfp], ids=["nested", "dline", "sfp"]
)


def test_cached_scan_quote_alone_is_stale_at_the_gate() -> None:
    """The staging failure: a 12s-old cached quote fails the 10s gate."""

    stale = _scan_assembly(quote_age_seconds=12)
    assert _QUOTE_FRESH_SECONDS == 10
    assert _evidence_refusal(stale, now=NOW) == "stale_evidence"


@LOOPS
@FAMILIES
def test_fresh_read_replaces_a_stale_scan_quote_and_passes_the_gate(
    loop_class: type[AutomatedPaperLoop],
    spec_factory: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _TradeSource(event_time=NOW - timedelta(seconds=1), price=FRESH_PRICE)
    loop = _loop(loop_class, source, monkeypatch)
    stale = _scan_assembly(quote_age_seconds=12)

    refreshed, failed = loop._fresh_fill_evidence(
        stale, SimpleNamespace(authored_spec=spec_factory())
    )  # type: ignore[arg-type]
    assert failed is False
    assert refreshed.current_price is not None
    assert refreshed.current_price.price == FRESH_PRICE
    assert refreshed.current_price.source_time == NOW - timedelta(seconds=1)
    assert refreshed.clocks.quote_source_time == NOW - timedelta(seconds=1)
    assert refreshed.clocks.quote_fresh is True
    assert refreshed.evaluation_mark == FRESH_PRICE
    assert _evidence_refusal(refreshed, now=NOW) is None
    # One aggTrades read, ending at the gate time.
    assert len(source.calls) == 1
    assert source.calls[0]["end"] == NOW

    proof = _continue(loop, stale, spec_factory())
    # Past the evidence gate: the next refusal is the (stubbed) missing account.
    assert (proof.stage, proof.reason_code) == ("skipped", "execution_account_missing")
    assert len(source.calls) == 2


@LOOPS
@FAMILIES
@pytest.mark.parametrize(
    "failure",
    [
        pytest.param({"error": RateLimitedError("budget exhausted")}, id="budget_refused"),
        pytest.param({"event_time": NOW - timedelta(seconds=30)}, id="fresh_read_also_stale"),
    ],
)
def test_failed_fresh_read_still_skips_as_stale_evidence(
    loop_class: type[AutomatedPaperLoop],
    spec_factory: Any,
    failure: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kwargs: dict[str, Any] = {"event_time": NOW - timedelta(seconds=1), "price": FRESH_PRICE}
    kwargs.update(failure)
    source = _TradeSource(**kwargs)
    loop = _loop(loop_class, source, monkeypatch)
    proof = _continue(loop, _scan_assembly(quote_age_seconds=12), spec_factory())
    assert (proof.stage, proof.reason_code) == ("skipped", "stale_evidence")
    assert len(source.calls) == 1


@LOOPS
@FAMILIES
def test_without_a_market_source_the_stale_scan_quote_still_fails_closed(
    loop_class: type[AutomatedPaperLoop],
    spec_factory: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop = _loop(loop_class, None, monkeypatch)
    proof = _continue(loop, _scan_assembly(quote_age_seconds=12), spec_factory())
    assert (proof.stage, proof.reason_code) == ("skipped", "stale_evidence")


@FAMILIES
def test_kill_switch_refuses_before_any_fresh_read(
    spec_factory: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _TradeSource(event_time=NOW - timedelta(seconds=1), price=FRESH_PRICE)
    loop = _loop(AutomatedPaperLoop, source, monkeypatch)
    proof = _continue(
        loop, _scan_assembly(quote_age_seconds=12), spec_factory(), kill_switch_active=True
    )
    assert (proof.stage, proof.reason_code) == ("blocked", "kill_switch_active")
    assert source.calls == []


def test_other_families_keep_the_scan_quote_and_spend_no_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _TradeSource(event_time=NOW - timedelta(seconds=1), price=FRESH_PRICE)
    loop = _loop(AutomatedPaperLoop, source, monkeypatch)
    stale = _scan_assembly(quote_age_seconds=12)
    kept, failed = loop._fresh_fill_evidence(stale, SimpleNamespace(authored_spec=object()))  # type: ignore[arg-type]
    assert (kept, failed) == (stale, False)
    missing_policy, failed = loop._fresh_fill_evidence(stale, None)  # type: ignore[arg-type]
    assert (missing_policy, failed) == (stale, False)
    assert source.calls == []


def test_demo_loop_keeps_its_market_source() -> None:
    source = object()
    loop = GovernedBloFinDemoLoop(
        SimpleNamespace(),  # type: ignore[arg-type]
        SimpleNamespace(global_kill_switch_active=False),  # type: ignore[arg-type]
        FrozenClock(NOW),
        market_source=source,
    )
    assert loop._market_source is source
    assert (
        GovernedBloFinDemoLoop(
            SimpleNamespace(),  # type: ignore[arg-type]
            SimpleNamespace(),  # type: ignore[arg-type]
            FrozenClock(NOW),
        )._market_source
        is None
    )


def test_watcher_hands_the_scan_market_source_to_the_demo_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The BloFin demo bot gets the same fresh-read source as internal paper."""

    from app.core.config import Settings
    from app.services.autonomous_trading import AutonomousMode
    from app.workers.watcher_paper import WatcherPaperRuntime, WatcherPaperScanReport

    source = object()
    seen: dict[str, object] = {}

    def _continue_demo(self: AutomatedPaperLoop, _session: object, **kwargs: Any) -> Any:
        seen["market_source"] = self._market_source
        return paper_loop_module._proof(kwargs["candidate"], "skipped", "fixture")

    monkeypatch.setattr(
        "app.services.autonomous_paper_switch.resolve_worker_autonomous_mode",
        lambda *_args: SimpleNamespace(mode=AutonomousMode.BLOFIN_DEMO, refusal=None),
    )
    monkeypatch.setattr(
        "app.experiments.execution_selection.select_execution_context",
        lambda *_args: (None, None),
    )
    monkeypatch.setattr(GovernedBloFinDemoLoop, "continue_confirmed_setup", _continue_demo)
    candidate = SimpleNamespace(candidate_id=uuid4())
    report = WatcherPaperScanReport(
        organization_id=uuid4(),
        scan_scope="scope",
        symbol="BTCUSDT",
        status="succeeded",
        reason_code="fixture",
        replayed=False,
        published=True,
        candidate_ids=(candidate.candidate_id,),
        kill_switch_active=False,
        discussion=SimpleNamespace(candidate=candidate, assessment=None, window=None),  # type: ignore[arg-type]
    )
    runtime = SimpleNamespace(
        _stop=threading.Event(),
        _canonical_runtime=object(),
        _settings=Settings(_env_file=None),
        _eval_clock=FrozenClock(NOW),
        _clock=FrozenClock(NOW),
    )
    evidence = SimpleNamespace(
        last_assembly=lambda: (object(), object()), market_source=lambda: source
    )
    continued = WatcherPaperRuntime._continue_paper_loop(
        runtime,  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        SimpleNamespace(organization_id=report.organization_id, scan_scope="scope"),  # type: ignore[arg-type]
        report,
        evidence,  # type: ignore[arg-type]
    )
    assert continued.paper_loop_reason == "fixture"
    assert seen == {"market_source": source}

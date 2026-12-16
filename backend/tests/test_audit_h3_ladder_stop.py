"""Audit H-3: unrelated failures no longer skip a stepped-exit trade's stop step.

The per-cycle reconcile of an open stepped-exit (ladder) BloFin demo trade
returned before the bot's stop and target step in three cases. Now:

- Entry read fails: a finished entry's recorded fills cannot change, so the
  step runs from them. Recorded fills without a finished entry: no step, one page.
- Liquidation-price hold: the hold (and any kill switch it arms) stays, and the
  exit proof and step still run; while armed the step closes only on the stop.
- Position differs from the owned fills: the kill switch arms as before, no
  step runs, and Telegram is paged once (not every cycle).

No path cancels or loosens the BloFin backup stop or places an entry.
"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest

from app.db.models import ExecutionFillFact, ExecutionProjection, VenueSubmitEffect
from app.providers.exchange.governed_blofin import DemoFill, DemoOrderEvidence
from app.providers.exchange.governed_blofin_exit import DemoPositionLineageError
from app.providers.exchange.governed_blofin_partial_exits import BloFinDemoReduceOnlyVenue
from app.schemas.execution_protocol import ExecutionReceiptState, VenueSubmitEffectState
from app.schemas.trade_plan import EntrySide
from app.services import governed_blofin_demo as mod
from app.services.governed_blofin_demo import DEMO_POLICY, GovernedBloFinDemoLoop
from tests.test_ladder_backup_stop import BackupVenue
from tests.test_partial_exit_demo import COMMAND, ORG, T0, MemoryStore, _settings
from tests.test_partial_exit_demo import four_target_payload as _ladder_payload

USER = UUID("20000000-0000-4000-8000-0000000000d2")
ACCOUNT = UUID("30000000-0000-4000-8000-0000000000d3")
RECEIPT = UUID("40000000-0000-4000-8000-0000000000d4")
ENTRY_CLIENT_ID = "ATentry1"
FILLS = (
    DemoFill("ord-1:t1", Decimal("0.500"), Decimal("99"), T0, Decimal("0"), "USDT"),
    DemoFill("ord-1:t2", Decimal("0.500"), Decimal("101"), T0, Decimal("0"), "USDT"),
)


def _single_target_payload() -> dict[str, Any]:
    payload: dict[str, Any] = _ladder_payload()
    risk = dict(payload["risk_and_exits"])
    risk["targets"] = [{**risk["targets"][0], "quantity_fraction": "1"}]
    risk["runner"] = {**risk["runner"], "enabled": False, "remaining_quantity_fraction": "0"}
    return {**payload, "risk_and_exits": risk}


class FakeSession:
    def __init__(self, world: World) -> None:
        self.world = world
        self.commits = 0

    def get(self, _model: object, _ident: object) -> Any:
        return self.world.command

    def scalar(self, statement: Any) -> Any:
        entity = statement.column_descriptions[0]["entity"]
        if entity is VenueSubmitEffect:
            return self.world.effect
        if entity is ExecutionProjection:
            return self.world.projection
        raise AssertionError(f"unexpected read: {entity}")

    def scalars(self, statement: Any) -> Any:
        assert statement.column_descriptions[0]["entity"] is ExecutionFillFact
        facts = list(self.world.facts)
        return SimpleNamespace(all=lambda: facts)

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        return None


class World:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, ladder: bool = True) -> None:
        mod._STOPPED_PAGED.clear()
        mod._MISMATCH_SINCE.clear()
        self.settings = _settings(governed_demo_ladder_backup_stop=True).model_copy(
            update={
                "governed_blofin_demo_organization_id": str(ORG),
                "governed_blofin_demo_user_id": str(USER),
                "governed_blofin_demo_account_id": str(ACCOUNT),
            }
        )
        payload = _ladder_payload() if ladder else _single_target_payload()
        self.plan = SimpleNamespace(
            side=EntrySide.BUY,
            schema_version="TradePlanRevisionV1",
            execution_instrument="BTC-USDT",
            execution_policy_version=DEMO_POLICY,
            model_dump=lambda mode="json": payload,
            risk_and_exits=SimpleNamespace(margin_assumption_id="configured-demo-leverage"),
            instrument_rules=SimpleNamespace(settlement_currency="USDT"),
            quantity=SimpleNamespace(value=Decimal("1.000")),
        )
        self.command = SimpleNamespace(
            id=COMMAND, organization_id=ORG, user_id=USER, account_id=ACCOUNT, revision_id=None
        )
        self.effect = SimpleNamespace(
            state=VenueSubmitEffectState.DISPATCH_AUTHORIZED,
            reconciliation_disposition=None,
            client_order_id=ENTRY_CLIENT_ID,
            receipt_id=RECEIPT,
        )
        self.projection: Any = SimpleNamespace(
            fees=Decimal("0"),
            version=1,
            filled_quantity=Decimal("1.000"),
            state=ExecutionReceiptState.PARTIALLY_FILLED,
        )
        self.facts: list[Any] = [
            SimpleNamespace(
                source_fill_identity=fill.identity,
                quantity=fill.quantity,
                price=fill.price,
                occurred_at=fill.occurred_at,
            )
            for fill in FILLS
        ]
        self.venue = BackupVenue(mark=Decimal("105"))
        self.store = MemoryStore()
        self.read_error: Exception | None = None
        self.exit_error: Exception | None = None
        self.exit_reads = 0
        self.liquidation: str | None = None
        self.armed: list[str] = []
        self.pages: list[Any] = []
        self.entry_venues: list[str | None] = []

        def reconcile(*, plan: object, client_order_id: str) -> DemoOrderEvidence:
            if self.read_error is not None:
                raise self.read_error
            return DemoOrderEvidence(
                "ord-1", client_order_id, "filled", FILLS, False, "missing", native_account_uid="u"
            )

        def reconcile_exit(*, plan: object, entry: object) -> None:
            self.exit_reads += 1
            if self.exit_error is not None:
                raise self.exit_error

        def partial_exit_venue(plan: object, *, entry_client_order_id: str | None = None) -> Any:
            self.entry_venues.append(entry_client_order_id)
            return self.venue

        provider = SimpleNamespace(
            reconcile=reconcile,
            reconcile_exit=reconcile_exit,
            partial_exit_venue=partial_exit_venue,
        )
        runtime = SimpleNamespace(
            bind_session=lambda _session: nullcontext(),
            plans=SimpleNamespace(get_scoped=lambda *_a, **_k: SimpleNamespace(plan=self.plan)),
        )
        loop = GovernedBloFinDemoLoop(
            runtime,  # type: ignore[arg-type]
            self.settings,
            SimpleNamespace(now=lambda: T0 + timedelta(hours=1)),
            provider=provider,  # type: ignore[arg-type]
        )
        epochs = SimpleNamespace(lock_epoch=lambda **_k: None)
        dispatcher = SimpleNamespace(
            record_demo_order=lambda **_k: None,
            apply_unique_fill=lambda **_k: None,
            record_demo_terminal=lambda **_k: None,
        )
        monkeypatch.setattr(loop, "_safety", lambda _session: epochs)
        monkeypatch.setattr(loop, "_dispatcher", lambda _session: dispatcher)
        monkeypatch.setattr(loop, "_demo_ladder_store", lambda _s, _c, _t: self.store)
        # The real hold reads the kill switch; here it follows the recorded arms.
        monkeypatch.setattr(
            loop, "_demo_ladder_hold", lambda _s, _c: "kill_switch_active" if self.armed else None
        )
        self.loop = loop
        world = self

        class Switch:
            def __init__(self, *_a: object, **_k: object) -> None:
                return None

            def activate(self, **kwargs: Any) -> None:
                world.armed.append(kwargs["payload"].reason)

        monkeypatch.setattr(mod, "KillSwitchService", Switch)
        monkeypatch.setattr(mod, "AuditService", lambda _session: None)
        monkeypatch.setattr(
            mod, "PaperAlertService", lambda *_a, **_k: SimpleNamespace(create=lambda **_k: None)
        )
        monkeypatch.setattr(
            mod,
            "CanonicalPaperExecutionService",
            lambda *_a, **_k: SimpleNamespace(project_fill=lambda **_k: None),
        )
        monkeypatch.setattr(mod, "_resolved_lifecycle", lambda _session, _command: None)
        monkeypatch.setattr(mod, "_open_page_not_due", lambda *_a: True)
        monkeypatch.setattr(mod, "_queue_trade_telegram", lambda *_a, **_k: None)
        monkeypatch.setattr(mod, "_demo_post_fill_liquidation", lambda *_a: self.liquidation)
        monkeypatch.setattr(
            "app.services.safety_alerts.queue_safety_alert",
            lambda _session, _settings, alert: self.pages.append(alert),
        )
        self.session = FakeSession(self)

    def reconcile(self) -> str:
        return self.loop.reconcile_command(self.session, command_id=COMMAND)  # type: ignore[arg-type]

    def page_problems(self) -> list[str]:
        return [alert.fields["dedup_key"].rsplit(":", 1)[1] for alert in self.pages]


def _backup_never_loosened_or_cancelled(venue: BackupVenue) -> None:
    # Only place/amend exist on the venue port; no trigger is below the 95 stop (long).
    assert all(kind in {"place", "amend"} for kind, _trigger in venue.backup_calls)
    assert all(trigger >= Decimal("95") for _kind, trigger in venue.backup_calls)
    assert venue.resting is None or venue.resting[1] >= Decimal("95")


def test_the_demo_venue_port_cancels_only_resting_targets_and_an_emptied_backup_stop() -> None:
    # H-2 added one cancel: ``cancel_closing_order``, for our own resting limit targets only
    # It refuses any id not read as a live ``r`` order (test_partial_exit_resting_targets).
    # Owner close (3 Dec 2026) added ``cancel_backup_stop``: called by the step only once an
    # owner close's fills closed the ladder and the position is flat (test_demo_owner_close).
    assert [name for name in dir(BloFinDemoReduceOnlyVenue) if "cancel" in name.lower()] == [
        "cancel_backup_stop",
        "cancel_closing_order",
    ]


# Case 1: the entry read fails.


def test_entry_read_failure_still_runs_the_step_from_the_recorded_filled_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World(monkeypatch)
    world.read_error = RuntimeError("order-detail timeout")
    world.venue.mark = Decimal("110")  # TP1
    assert world.reconcile() == "demo_reconciliation_unavailable"
    assert [(side, size) for _id, side, size in world.venue.placed] == [("sell", Decimal("0.300"))]
    assert world.venue.backup_calls == [("place", Decimal("95"))]
    assert world.entry_venues == [ENTRY_CLIENT_ID]
    assert world.pages == [] and world.armed == []
    _backup_never_loosened_or_cancelled(world.venue)


def test_entry_read_failure_with_a_crossed_stop_still_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World(monkeypatch)
    world.read_error = RuntimeError("order-detail timeout")
    world.venue.mark = Decimal("80")  # through the 95 stop
    world.reconcile()
    assert [(side, size) for _id, side, size in world.venue.placed] == [("sell", Decimal("1.000"))]
    _backup_never_loosened_or_cancelled(world.venue)


def test_entry_read_failure_after_a_partial_fill_then_cancel_uses_the_recorded_size(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World(monkeypatch)
    world.read_error = RuntimeError("order-detail timeout")
    world.facts = world.facts[:1]
    world.projection.filled_quantity = Decimal("0.500")
    world.projection.state = ExecutionReceiptState.PARTIALLY_FILLED_CANCELLED
    world.venue.position = Decimal("0.500")
    world.venue.mark = Decimal("80")
    world.reconcile()
    assert [(side, size) for _id, side, size in world.venue.placed] == [("sell", Decimal("0.500"))]


@pytest.mark.parametrize("case", ["entry_still_open", "record_disagrees"])
def test_entry_read_failure_without_a_finished_record_fails_closed_with_one_page(
    monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    world = World(monkeypatch)
    world.read_error = RuntimeError("order-detail timeout")
    if case == "entry_still_open":
        world.facts = world.facts[:1]
        world.projection.filled_quantity = Decimal("0.500")
    else:
        world.projection.filled_quantity = Decimal("0.900")
    for _ in range(3):
        assert world.reconcile() == "demo_reconciliation_unavailable"
    assert world.venue.calls == [] and world.venue.backup_calls == []
    assert world.page_problems() == ["entry_unreadable"]
    alert = world.pages[0]
    assert alert.code == "demo_trade_protection_failed" and alert.severity == "critical"
    assert "cannot read this trade's entry order" in alert.message
    assert "backup stop is left in place" in alert.message
    assert world.armed == []


def test_entry_read_failure_before_any_recorded_fill_is_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World(monkeypatch)
    world.read_error = RuntimeError("order-detail timeout")
    world.facts = []
    world.projection = None
    assert world.reconcile() == "demo_reconciliation_unavailable"
    assert world.venue.calls == [] and world.pages == []


def test_entry_read_failure_on_a_single_target_trade_is_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World(monkeypatch, ladder=False)
    world.read_error = RuntimeError("order-detail timeout")
    world.facts = None  # type: ignore[assignment]  # any record read would fail
    assert world.reconcile() == "demo_reconciliation_unavailable"
    assert world.venue.calls == [] and world.pages == [] and world.session.commits == 1


# Case 2: the liquidation-price hold.


def test_liquidation_buffer_hold_keeps_its_record_and_still_runs_the_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World(monkeypatch)
    world.liquidation = "demo_post_fill_liquidation_inside_buffer"
    world.venue.mark = Decimal("110")
    for _ in range(2):
        assert world.reconcile() == "demo_post_fill_liquidation_inside_buffer"
        assert world.effect.reconciliation_disposition == "DEMO_LIQUIDATION_INSIDE_BUFFER"
    assert world.exit_reads == 2  # the exit proof runs too
    assert [(side, size) for _id, side, size in world.venue.placed] == [("sell", Decimal("0.300"))]
    assert world.armed == []
    _backup_never_loosened_or_cancelled(world.venue)


def test_liquidation_through_the_stop_arms_and_the_step_closes_only_on_the_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World(monkeypatch)
    world.liquidation = "demo_post_fill_liquidation_inside_stop"
    world.venue.mark = Decimal("110")  # a target price: held while armed
    assert world.reconcile() == "demo_post_fill_liquidation_inside_stop"
    assert world.effect.reconciliation_disposition == "DEMO_LIQUIDATION_INSIDE_STOP"
    assert len(world.armed) == 1
    assert world.venue.placed == []
    assert world.venue.backup_calls == [("place", Decimal("95"))]
    world.venue.mark = Decimal("80")  # through the stop
    world.reconcile()
    assert [(side, size) for _id, side, size in world.venue.placed] == [("sell", Decimal("1.000"))]
    _backup_never_loosened_or_cancelled(world.venue)


def test_liquidation_hold_on_a_single_target_trade_still_returns_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World(monkeypatch, ladder=False)
    world.liquidation = "demo_post_fill_liquidation_inside_buffer"
    assert world.reconcile() == "demo_post_fill_liquidation_inside_buffer"
    assert world.exit_reads == 0 and world.venue.calls == []


# Case 3: the venue position differs from the owned fills.


def test_position_lineage_hold_fails_closed_and_pages_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World(monkeypatch)
    world.exit_error = DemoPositionLineageError("Demo position differs from owned fills.")
    for _ in range(3):
        assert world.reconcile() == "demo_position_lineage_operator_hold"
    assert len(world.armed) == 3  # the existing (idempotent) arm is unchanged
    assert world.venue.calls == [] and world.venue.backup_calls == []
    assert world.page_problems() == ["position_lineage"]
    assert "differs from the bot's own fills" in world.pages[0].message
    assert "backup stop is left in place" in world.pages[0].message


def test_position_lineage_pages_again_only_after_the_step_ran_in_between(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World(monkeypatch)
    lineage = DemoPositionLineageError("Unrelated demo account inventory.")
    world.exit_error = lineage
    world.reconcile()
    world.exit_error = None
    world.reconcile()  # back in line: the step runs
    world.exit_error = lineage
    world.reconcile()
    world.reconcile()
    assert world.page_problems() == ["position_lineage", "position_lineage"]


def test_position_lineage_on_a_single_target_trade_sends_no_ladder_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World(monkeypatch, ladder=False)
    world.exit_error = DemoPositionLineageError("Unrelated demo account inventory.")
    assert world.reconcile() == "demo_position_lineage_operator_hold"
    assert world.pages == [] and len(world.armed) == 1

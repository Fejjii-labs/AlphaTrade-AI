"""Bot page "Telegram instructions" card: owner (real rows), guest (samples), empty."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.db import models
from app.services.guest_demo_seed_common import SeedContext
from app.services.guest_demo_seed_telegram import seed_telegram_instructions
from app.telegram_trade_instructions.store import InstructionStore
from app.telegram_trade_instructions.view import telegram_instructions_view

NOW = datetime(2026, 12, 6, 14, 30, tzinfo=UTC)


def _settings(enabled: bool = True) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None, environment="local", telegram_trade_instructions_enabled=enabled
    )


@pytest.fixture
def world() -> Iterator[SimpleNamespace]:
    url = os.getenv("PHASE1_POSTGRES_URL") or os.getenv("AT028_POSTGRES_URL")
    if not url:
        pytest.skip("Requires a disposable PHASE1_POSTGRES_URL or AT028_POSTGRES_URL")
    from tests.support.postgres_template import clone_database, drop_clone

    engine = clone_database(url)
    w = SimpleNamespace(factory=sessionmaker(bind=engine), org=uuid4(), user=uuid4())
    with w.factory() as session:
        session.add(models.Organization(id=w.org, name="Owner org"))
        session.add(models.User(id=w.user, email=f"{w.user.hex}@example.com", hashed_password="x"))
        session.commit()
    yield w
    drop_clone(engine)


def _owner_row(w: SimpleNamespace, update_id: int, **fields: object) -> None:
    store = InstructionStore(w.factory)
    identity = store.claim_update(
        instruction_id=uuid4(),
        organization_id=w.org,
        user_id=w.user,
        bot_id="bot",
        update_id=update_id,
        message_id="m",
        received_at=NOW - timedelta(minutes=update_id),
        raw_text=str(fields.pop("raw_text", "long ETH now sl 3120")),
    )
    assert identity is not None
    values: dict[str, object] = {
        "outcome": "instruction",
        "state": "entered",
        "coin": "ETH",
        "side": "long",
        "kind": "now",
        "stop": Decimal("3120"),
        "expires_at": NOW + timedelta(hours=4),
        "plan": {"targets": [{"price": "3185"}, {"price": "3240"}], "conditions": {}},
        "latency_ms": {"parsed": 1, "order_acknowledged": 420},
    }
    values.update(fields)
    store.record(identity, **values)


def test_owner_sees_real_rows_active_first_without_commands(world: SimpleNamespace) -> None:
    _owner_row(world, 1)
    _owner_row(
        world,
        2,
        raw_text="short BTC @98500 sl 99200",
        state="armed",
        coin="BTC",
        side="short",
        kind="level",
        level=Decimal("98500"),
        stop=Decimal("99200"),
        trigger_direction="rises_to",
        plan={"targets": [], "conditions": {"volume_slows": True, "no_spike": True}},
        latency_ms={},
    )
    _owner_row(world, 3, state="cancelled", reason="sliced_through")
    _owner_row(world, 4, outcome="list", state="answered", coin=None)
    with world.factory() as session:
        view = telegram_instructions_view(session, _settings(), organization_id=world.org)
    assert view.enabled and not view.simulation and view.example == []
    assert [item.state for item in view.items] == ["watching", "entered", "skipped"]
    watching, entered, skipped = view.items
    assert watching.entry == "rises to 98500"
    assert watching.conditions == ["volume slows", "no big pump/dump"]
    assert entered.latency_ms == 420 and entered.targets == ["3185", "3240"]
    assert skipped.reason == "price sliced through the level (no exhaustion)"


def test_empty_and_disabled(world: SimpleNamespace) -> None:
    with world.factory() as session:
        view = telegram_instructions_view(session, _settings(False), organization_id=world.org)
    assert view.items == [] and not view.enabled and not view.simulation


def test_guest_sandbox_shows_its_samples_as_a_simulation(world: SimpleNamespace) -> None:
    guest = uuid4()
    with world.factory() as session:
        session.add(models.Organization(id=guest, name="Guest", is_guest_sandbox=True))
        session.commit()
        ctx = SeedContext(
            session, _settings(False), organization_id=guest, user_id=world.user, now=NOW
        )
        assert seed_telegram_instructions(ctx) == 9  # eight trades, one alert
        session.commit()
        view = telegram_instructions_view(session, _settings(False), organization_id=guest)
        owner = telegram_instructions_view(session, _settings(False), organization_id=world.org)
        flagged = _settings(False).model_copy(update={"telegram_strategy_control_enabled": True})
        owner_flagged = telegram_instructions_view(session, flagged, organization_id=world.org)
    assert view.simulation and view.enabled
    states = {item.state for item in view.items}
    assert {"entered", "skipped", "watching", "expired", "cancelled"} == states
    entered = next(item for item in view.items if item.state == "entered" and item.route is None)
    assert entered.latency_ms == 400
    # Option 2 (demo parity): one sample rests on BloFin as a trigger order.
    resting = next(item for item in view.items if item.route == "venue" and item.state == "entered")
    assert resting.latency_ms == 37 and resting.entry == "rises to 3300"
    # A1 (demo parity): a coin outside the bot's own list.
    assert any(item.coin == "LINK" and item.state == "entered" for item in view.items)
    watched = next(item for item in view.items if item.state == "watching")
    assert watched.route == "bot"
    texts = [line.text for line in view.example]
    assert texts[0] == "long ETH now sl 3120"
    assert view.example[1].button == "Cancel"
    assert "in 0.4 s" in texts[2]
    assert texts[3] == "long ETH @3300 sl 3240 instant"
    assert "Resting on BloFin at 3,300 (fills instantly when touched)" in texts[4]
    assert texts[5] == "✅ Entered at 3,300 (BloFin trigger, filled in 37 ms)"
    assert any(text.startswith("Skipped: price sliced through the level") for text in texts)
    # A3 (demo parity): the trade-control commands as a sample exchange.
    assert "move ETH stop to break-even" in texts and "close ETH now" in texts
    # Partial close and a two-step message (demo parity), with their sample answers.
    assert "close half ETH" in texts and "close a third and move the stop to 3,180" in texts
    assert any(text.startswith("OK: closing 0.26 ETH (half of your ETH long") for text in texts)
    assert any(text.startswith("Closed 49% of ETH long as you asked") for text in texts)
    assert any("Stop moved to break-even: 3,151.6" in text for text in texts)
    # Exchange-data conditions (demo parity): one sample with labelled sample values.
    data = next(item for item in view.items if item.message.endswith("over 1h"))
    assert data.state == "watching" and data.conditions == [
        "volume slows",
        "no big pump/dump",
        "funding is negative",
        "open interest up at least 1% over the last 1h",
    ]
    at = texts.index(data.message)
    assert "Only if: volume slows, no big pump/dump, funding is negative" in texts[at + 1]
    assert "✗ open interest +0.42% over 1h" in texts[at + 2] and "simulation" in texts[at + 2]
    # Per-coin strategy control, as a labelled sample exchange with its Undo button.
    strategy = texts.index("turn off Nested on HYPE")
    assert view.example[strategy + 1].button == "Undo"
    # A1 (demo parity): a coin outside the bot's own list.
    assert any(item.coin == "LINK" and item.state == "entered" for item in view.items)
    # The guest's samples never leak into another organization.
    assert owner.items == []
    # The sample exchange is for guests only, even with the strategy-control flag on.
    assert owner_flagged.example == [] and not owner_flagged.simulation

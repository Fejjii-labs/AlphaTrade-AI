"""A1: Telegram instructions on any live BloFin USDT perpetual (coin catalog, fakes only)."""

from __future__ import annotations

from typing import cast

import pytest

from app.core.exchange_safety import assert_demo_host
from app.telegram_trade_instructions import coin_catalog
from app.telegram_trade_instructions.coin_catalog import (
    BloFinCoinCatalog,
    live_usdt_perpetual_coins,
)
from app.telegram_trade_instructions.contracts import NotAnInstruction, TradeInstruction
from app.telegram_trade_instructions.inbound import TradeInstructionInbound
from app.telegram_trade_instructions.parser import claims, parse
from app.telegram_trade_instructions.store import InstructionStore
from tests.test_telegram_trade_instructions_inbound import (
    RECIPIENT,
    Clock,
    FakeExecutor,
    FakeReplier,
    FakeStore,
    _settings,
)

CONFIGURED = frozenset({"BTC", "ETH", "SOL", "ZEC", "TAO", "HYPE"})
LOWERCASE = frozenset(_settings().telegram_trade_lowercase_coins)


def _row(base: str, **overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "instId": f"{base}-USDT",
        "baseCurrency": base,
        "quoteCurrency": "USDT",
        "instType": "SWAP",
        "contractType": "linear",
        "state": "live",
    }
    row.update(overrides)
    return row


ROWS: list[object] = [
    _row("BTC"),
    _row("LINK"),
    _row("1000PEPE"),
    _row("NOT"),
    _row("ONE"),
    _row("NEAR"),
    _row("DOT"),
    _row("TON"),
    _row("ETC"),
    _row("ARB", state="suspend"),
    _row("INV", contractType="inverse"),
    _row("USDC", instId="USDC-USD", quoteCurrency="USD"),
    _row("FUT", instType="FUTURES"),
    "garbage",
    {"instId": "", "baseCurrency": ""},
]


class Clocked:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _catalog(rows: list[object] | None = None, **kw: object) -> tuple[BloFinCoinCatalog, list[int]]:
    calls: list[int] = []

    def fetch() -> list[object]:
        calls.append(1)
        return ROWS if rows is None else rows

    kw.setdefault("spawn", lambda job: job())  # refresh inline for a deterministic test
    return BloFinCoinCatalog(fetch=fetch, **kw), calls  # type: ignore[arg-type]


# --------------------------------------------------------------------------- catalog


def test_only_live_linear_usdt_swaps_are_listed() -> None:
    assert live_usdt_perpetual_coins(ROWS) == {
        "BTC",
        "LINK",
        "1000PEPE",
        "NOT",
        "ONE",
        "NEAR",
        "DOT",
        "TON",
        "ETC",
    }


def test_catalog_is_cached_for_the_ttl_and_refreshed_after() -> None:
    clock = Clocked()
    catalog, calls = _catalog(ttl_seconds=600, monotonic=clock)
    assert "LINK" in catalog.coins()
    assert catalog.coins() and len(calls) == 1
    clock.t += 599
    catalog.coins()
    assert len(calls) == 1
    clock.t += 2
    catalog.coins()
    assert len(calls) == 2


def test_failed_refresh_keeps_the_last_good_list_and_waits_before_retrying() -> None:
    clock = Clocked()
    state = {"fail": False}

    def fetch() -> list[object]:
        if state["fail"]:
            raise RuntimeError("down")
        return ROWS

    catalog = BloFinCoinCatalog(
        fetch=fetch, ttl_seconds=60, retry_seconds=30, monotonic=clock, spawn=lambda job: job()
    )
    assert catalog.tradable("link")
    state["fail"] = True
    clock.t += 61
    assert catalog.tradable("LINK")  # stale but kept
    assert catalog.refresh() is False
    assert catalog.coins() == live_usdt_perpetual_coins(ROWS)


def test_never_read_catalog_adds_nothing() -> None:
    def fetch() -> list[object]:
        raise RuntimeError("blocked")

    catalog = BloFinCoinCatalog(fetch=fetch, spawn=lambda job: job())
    assert catalog.coins() == frozenset()
    assert catalog.loaded is False
    assert catalog.coins_for("long LINK now sl 14", CONFIGURED) == CONFIGURED


def test_empty_answer_is_not_trusted() -> None:
    catalog, _ = _catalog(rows=[])
    assert catalog.refresh() is False
    assert catalog.coins() == frozenset()


def test_public_read_targets_the_demo_host_only() -> None:
    assert_demo_host(coin_catalog.DEMO_PUBLIC_REST_URL)
    with pytest.raises(ValueError):
        assert_demo_host("https://openapi.blofin.com")


@pytest.mark.parametrize(
    ("text", "included", "excluded"),
    [
        ("long LINK now sl 14", {"LINK"}, set()),
        ("long link now sl 14", {"LINK"}, set()),
        ("long 1000PEPE now sl 0.009", {"1000PEPE"}, set()),
        ("long NOT now sl 0.004", {"NOT"}, set()),
        ("long not now sl 0.004", set(), {"NOT"}),
        ("Not now, sl 0.004", set(), {"NOT"}),
        ("long Not now sl 0.004", set(), {"NOT"}),
        ("buy me one now", set(), {"ONE"}),
        ("long notusdt now sl 0.004", {"NOT"}, set()),
        ("long not-perp now sl 0.004", {"NOT"}, set()),
        ("buy one at 0.02 sl 0.018", set(), {"ONE"}),
        ("buy ONE at 0.02 sl 0.018", {"ONE"}, set()),
        ("long ARB now sl 0.5", set(), {"ARB"}),  # suspended on BloFin
        # Everyday words that are also coins need capitals or a pair suffix.
        ("long near now sl 4", set(), {"NEAR"}),
        ("close it, ton of risk, dot the i, etc", set(), {"TON", "DOT", "ETC"}),
        ("long NEAR now sl 4", {"NEAR"}, set()),
        ("long dotusdt now sl 6", {"DOT"}, set()),
        ("long TON now sl 3", {"TON"}, set()),
    ],
)
def test_coins_for_a_message(text: str, included: set[str], excluded: set[str]) -> None:
    catalog, _ = _catalog()
    coins = catalog.coins_for(text, CONFIGURED, LOWERCASE)
    assert coins >= CONFIGURED
    assert included <= coins
    assert not excluded & coins


# --------------------------------------------------------------------------- parser


def test_parser_reads_a_catalog_coin() -> None:
    coins = CONFIGURED | {"LINK", "1000PEPE"}
    parsed = parse("long LINK now sl 14.2", coins)
    assert isinstance(parsed, TradeInstruction) and parsed.coin == "LINK"
    assert parsed.instrument == "LINK-USDT"
    parsed = parse("short 1000pepe @0.0125 sl 0.013", coins)
    assert isinstance(parsed, TradeInstruction) and parsed.coin == "1000PEPE"


def test_parser_still_refuses_unlisted_coins_and_numbers_as_coins() -> None:
    assert not claims("long LINK now sl 14", CONFIGURED)
    assert isinstance(parse("long 98k now sl 97k", CONFIGURED), NotAnInstruction)


# --------------------------------------------------------------------------- inbound


def _inbound(
    catalog: BloFinCoinCatalog | None, **settings: object
) -> tuple[TradeInstructionInbound, FakeExecutor, FakeReplier]:
    executor = FakeExecutor(price="14.5")
    replier = FakeReplier()
    inbound = TradeInstructionInbound(
        settings=_settings(**settings),
        store=cast(InstructionStore, FakeStore()),
        replier=replier,
        recipient=RECIPIENT,
        executor=executor,
        clock=Clock(),
        catalog=catalog,
    )
    return inbound, executor, replier


def test_flag_off_keeps_the_fixed_list() -> None:
    catalog, calls = _catalog()
    inbound, executor, _ = _inbound(catalog, telegram_trade_any_coin_enabled=False)
    assert inbound.claims_message("long LINK now sl 14") is False
    assert inbound.handle_message(update_id=1, message_id="m", text="long LINK now sl 14") is False
    assert executor.armed == [] and calls == []


def test_flag_on_arms_a_catalog_coin_with_unchanged_sizing() -> None:
    catalog, _ = _catalog()
    inbound, executor, replier = _inbound(catalog, telegram_trade_any_coin_enabled=True)
    assert inbound.claims_message("long LINK now sl 14")
    assert inbound.handle_message(update_id=1, message_id="m", text="long LINK now sl 14")
    assert [plan.instruction.instrument for plan in executor.armed] == ["LINK-USDT"]
    # Risk unchanged: 0.5% of 10,000 = $50 (FakeExecutor's budget).
    assert "risk $50.00" in replier.sent[-1][0]


def test_flag_on_leaves_english_words_to_the_agent() -> None:
    catalog, _ = _catalog()
    inbound, executor, _ = _inbound(catalog, telegram_trade_any_coin_enabled=True)
    assert (
        inbound.handle_message(update_id=1, message_id="m", text="buy one at 0.02 sl 0.018")
        is False
    )
    assert executor.armed == []


def test_unreadable_catalog_falls_back_to_the_list() -> None:
    def fetch() -> list[object]:
        raise RuntimeError("down")

    inbound, _, _ = _inbound(BloFinCoinCatalog(fetch=fetch), telegram_trade_any_coin_enabled=True)
    assert inbound.claims_message("long LINK now sl 14") is False
    assert inbound.claims_message("long ETH now sl 3120")


def test_activation_warms_the_catalog() -> None:
    catalog, calls = _catalog()
    inbound, _, _ = _inbound(catalog, telegram_trade_any_coin_enabled=True)
    inbound.set_active(True)
    assert calls == [1] and catalog.loaded
    inbound.set_active(False)
    assert calls == [1]


def test_composition_attaches_a_catalog_only_with_the_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.telegram_trade_instructions.composition import build_trade_instruction_inbound

    def build(**flags: object) -> TradeInstructionInbound:
        built = build_trade_instruction_inbound(
            _settings(**flags),
            cast(object, None),  # type: ignore[arg-type]
            organization_id=RECIPIENT.organization_id,
            user_id=RECIPIENT.user_id,
            bot_id="bot",
            chat_id="42",
        )
        assert built is not None
        return built

    assert build()._catalog is None
    with_catalog = build(telegram_trade_any_coin_enabled=True)
    assert isinstance(with_catalog._catalog, BloFinCoinCatalog)


def test_lower_case_needs_the_allowlist_or_a_suffix_or_capitals() -> None:
    rows = [_row(c) for c in ("LINK", "WIF", "DOGS", "ME", "UP", "MOVE", "1000PEPE")]
    catalog, _ = _catalog(rows=rows)
    allow = frozenset({"link", "wif"})
    pick = lambda text: catalog.coins_for(text, frozenset(), allow)  # noqa: E731
    assert pick("long link now sl 14") == {"LINK"}
    assert pick("long dogs now sl 1") == frozenset()  # a word, not on the allowlist
    assert pick("long DOGS now sl 1") == {"DOGS"}
    assert pick("long dogsusdt now sl 1") == {"DOGS"}
    assert pick("move me up") == frozenset()
    assert pick("long 1000pepe now sl 1") == {"1000PEPE"}
    # The allowlist is config: an owner who removes a name stops it counting.
    assert catalog.coins_for("long link now sl 14", frozenset(), frozenset()) == frozenset()


def test_lowercase_allowlist_setting_is_parsed_lower_case() -> None:
    assert "link" in _settings().telegram_trade_lowercase_coins
    custom = _settings(telegram_trade_lowercase_coins="BTC, Eth ,link")
    assert custom.telegram_trade_lowercase_coins == ["btc", "eth", "link"]


def test_an_expired_catalog_is_served_stale_and_never_read_inline() -> None:
    clock = Clocked()
    jobs: list[object] = []
    state = {"rows": ROWS}
    catalog = BloFinCoinCatalog(
        fetch=lambda: state["rows"],
        ttl_seconds=60,
        retry_seconds=30,
        monotonic=clock,
        spawn=jobs.append,
    )
    assert catalog.coins() == frozenset() and len(jobs) == 1  # first call: nothing yet
    jobs.pop()()  # the background refresh runs
    assert "LINK" in catalog.coins() and not jobs
    clock.t += 61
    state["rows"] = [_row("BTC")]
    assert "LINK" in catalog.coins()  # expired: the last good list, immediately
    assert len(jobs) == 1
    assert "LINK" in catalog.coins() and len(jobs) == 1  # one refresh in flight at a time
    jobs.pop()()
    assert catalog.coins() == {"BTC"}


def test_claims_message_does_not_block_on_the_network() -> None:
    import threading

    release = threading.Event()
    started = threading.Event()

    def slow() -> list[object]:
        started.set()
        release.wait(5)
        return ROWS

    catalog = BloFinCoinCatalog(fetch=slow, ttl_seconds=60)
    inbound, _, _ = _inbound(catalog, telegram_trade_any_coin_enabled=True)
    import time

    begun = time.monotonic()
    assert inbound.claims_message("long LINK now sl 14") is False  # list not loaded yet
    assert time.monotonic() - begun < 1.0
    assert started.wait(2)
    release.set()

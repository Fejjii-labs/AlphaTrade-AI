"""Shared pieces of the guest demo seeder: context, markets, lanes, number helpers.

Everything here is synthetic and deterministic. Ids are ``uuid5`` values derived from the
sandbox organization id, so many sandboxes coexist and one sandbox re-derives the same ids.
"""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from math import sin

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.schemas.common import StrategyId

GUEST_SEED_RNG_SEED = 20261201
SEED_DAYS = 58  # closed trades are spread over the last ~58 days
ACCOUNT_BALANCE = Decimal("10000")
DEMO_VENUE = "BLOFIN_DEMO"
LIVE_VENUE = "BLOFIN_LIVE"
PAPER_VENUE = "paper"
TAKER_FEE_RATE = Decimal("0.0006")


@dataclass(frozen=True, slots=True)
class Market:
    symbol: str
    base_price: Decimal
    tick: Decimal
    size_step: Decimal
    phase: float


# Plausible but fictional price levels.
MARKETS: dict[str, Market] = {
    m.symbol: m
    for m in (
        Market("BTCUSDT", Decimal("92000"), Decimal("0.1"), Decimal("0.0001"), 0.0),
        Market("ETHUSDT", Decimal("3300"), Decimal("0.01"), Decimal("0.001"), 1.3),
        Market("ZECUSDT", Decimal("480"), Decimal("0.01"), Decimal("0.01"), 2.1),
        Market("TAOUSDT", Decimal("330"), Decimal("0.01"), Decimal("0.01"), 3.4),
        Market("HYPEUSDT", Decimal("31"), Decimal("0.001"), Decimal("0.1"), 4.2),
    )
}


@dataclass(frozen=True, slots=True)
class Lane:
    """One strategy variant and the bot trades it produced (family, coin, side, timeframe)."""

    key: str
    family: str  # "D-line", "Nested", "SFP", "Manual"
    setup_type: StrategyId
    symbol: str
    direction: str  # "long" | "short"
    timeframe: str
    bot_closed: int
    win_rate: float
    versions: int = 1

    @property
    def coin(self) -> str:
        return self.symbol.removesuffix("USDT")

    @property
    def name(self) -> str:
        """Library template name; ``strategy_label()`` turns it into "D-line · BTC short · 30m"."""
        return f"{self.family} {self.symbol} {self.direction} {self.timeframe}"

    @property
    def label(self) -> str:
        return f"{self.family} · {self.coin} {self.direction} · {self.timeframe}"


LANES: tuple[Lane, ...] = (
    Lane("dl_btc", "D-line", StrategyId.D_LINE, "BTCUSDT", "short", "30m", 9, 0.62, versions=2),
    Lane("dl_eth", "D-line", StrategyId.D_LINE, "ETHUSDT", "long", "1h", 7, 0.57),
    Lane("dl_zec", "D-line", StrategyId.D_LINE, "ZECUSDT", "short", "30m", 5, 0.40),
    Lane("ne_eth", "Nested", StrategyId.NESTED_CONTINUATION, "ETHUSDT", "long", "15m", 8, 0.55),
    Lane("ne_btc", "Nested", StrategyId.NESTED_CONTINUATION, "BTCUSDT", "long", "30m", 6, 0.50, 2),
    Lane("ne_hype", "Nested", StrategyId.NESTED_CONTINUATION, "HYPEUSDT", "long", "15m", 5, 0.60),
    Lane("sfp_btc", "SFP", StrategyId.SFP, "BTCUSDT", "long", "15m", 6, 0.50),
    Lane("sfp_tao", "SFP", StrategyId.SFP, "TAOUSDT", "short", "15m", 5, 0.40),
    Lane("sfp_zec", "SFP", StrategyId.SFP, "ZECUSDT", "short", "15m", 3, 0.34),
)
MANUAL_STRATEGY_NAME = "Manual discretionary"
MANUAL_LABEL = "Manual discretionary"
FAMILY_TAGS = {"D-line": "d-line", "Nested": "nested", "SFP": "sfp"}


class SeedContext:
    """Session, settings, tenant ids, the clock and deterministic helpers for one seed run."""

    def __init__(
        self,
        session: Session,
        settings: Settings,
        *,
        organization_id: uuid.UUID,
        user_id: uuid.UUID,
        now: datetime,
    ) -> None:
        self.session = session
        self.settings = settings
        self.organization_id = organization_id
        self.user_id = user_id
        self.now = now

    def uid(self, *parts: object) -> uuid.UUID:
        """Deterministic id for a seeded row, unique per sandbox."""
        return uuid.uuid5(self.organization_id, "guest-demo-seed|" + "|".join(map(str, parts)))

    @staticmethod
    def rng(area: str) -> random.Random:
        """An independent, reproducible random stream per seeded area."""
        return random.Random(f"{GUEST_SEED_RNG_SEED}:{area}")


def quantize(value: Decimal, step: Decimal) -> Decimal:
    return (value / step).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * step


def money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def price_at(symbol: str, days_ago: float, rng: random.Random) -> Decimal:
    """A slowly drifting synthetic price for ``symbol`` about ``days_ago`` days back."""
    market = MARKETS[symbol]
    drift = 0.07 * sin(days_ago / 11.0 + market.phase) + rng.uniform(-0.012, 0.012)
    return quantize(market.base_price * Decimal(str(round(1 + drift, 5))), market.tick)


def is_long(direction: str) -> bool:
    return direction == "long"


def spread_days(rng: random.Random, count: int, *, per_day_cap: int = 3) -> list[int]:
    """``count`` day offsets (1..SEED_DAYS days ago), at most ``per_day_cap`` per day."""
    used: dict[int, int] = {}
    days: list[int] = []
    while len(days) < count:
        day = rng.randint(1, SEED_DAYS)
        if used.get(day, 0) >= per_day_cap:
            continue
        used[day] = used.get(day, 0) + 1
        days.append(day)
    return days


@dataclass(frozen=True, slots=True)
class StrategyHandle:
    """A seeded strategy and its version ids (index 0 is version 1)."""

    strategy_id: uuid.UUID
    version_ids: tuple[uuid.UUID, ...]
    lane: Lane | None

    def version_for(self, days_ago: int, *, cutoff_days: int = 30) -> uuid.UUID:
        """Older trades ran on version 1, newer ones on the latest version."""
        if len(self.version_ids) == 1 or days_ago > cutoff_days:
            return self.version_ids[0]
        return self.version_ids[-1]

"""Sample Telegram trade instructions and one market alert for the guest demo.

A clearly labelled simulation: no Telegram message is sent, no order exists, and the
rows only feed the Bot page "Telegram instructions" card in this sandbox. The bot id
is the sandbox's own, so the unique (bot, update) key never collides across sandboxes.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from app.candidate_alerts.content import ALERT_TIMEZONE
from app.db.telegram_trade_instructions import TelegramTradeInstructionRow
from app.services.guest_demo_seed_common import SeedContext
from app.telegram_trade_instructions.alerts import KIND_ALERT, AlertArgs, AlertKind

# (message, coin, side, kind, level, stop, direction, targets, state, reason, minutes ago,
#  conditions, latency to order acknowledged in ms, route: "venue" = resting on BloFin as
#  a trigger order, "watch" = watched by the bot, None for "now")
# Exchange-data conditions (docs/telegram_market_conditions.md), stored as on a real row.
DATA_SAMPLE_CONDITIONS: list[dict[str, object]] = [
    {"kind": "funding", "comparator": "below", "threshold": "0", "window_minutes": None,
     "candles": None, "timeframe": None, "coin": None},
    {"kind": "open_interest_change", "comparator": "rising", "threshold": "1",
     "window_minutes": 60, "candles": None, "timeframe": None, "coin": None},
]  # fmt: skip
DATA_SAMPLE_MESSAGE = "long ETH @2750 sl 2690 only if funding is negative and OI rising 1% over 1h"
_SAMPLES: tuple[tuple[object, ...], ...] = (
    (
        "long ETH now sl 2720",
        "ETH",
        "long",
        "now",
        None,
        "2720",
        None,
        ("2785", "2840", "2910"),
        "entered",
        None,
        95,
        {},
        400,
        None,
    ),
    (
        "when BTC reaches 86,500 short, only if volume slows down, stop 87,200",
        "BTC",
        "short",
        "level",
        "86500",
        "87200",
        "rises_to",
        ("85800", "84900"),
        "cancelled",
        "sliced_through",
        240,
        {"volume_slows": True, "no_spike": True},
        None,
        "watch",
    ),
    (
        "long SOL @144 sl 141 exp 4h",
        "SOL",
        "long",
        "level",
        "144",
        "141",
        "falls_to",
        ("147", "150"),
        "armed",
        None,
        20,
        {"volume_slows": True, "no_spike": True},
        None,
        "watch",
    ),
    (
        "short ETH @2860 sl 2900 instant",
        "ETH",
        "short",
        "level",
        "2860",
        "2900",
        "rises_to",
        ("2810", "2760"),
        "expired",
        "expired",
        1440,
        {"raw": True},
        None,
        "venue",
    ),
    (
        "long BTC 85,400 sl 84,800 tp 86,600",
        "BTC",
        "long",
        "level",
        "85400",
        "84800",
        "falls_to",
        ("86600",),
        "cancelled",
        "owner_cancelled",
        2880,
        {},
        None,
        "watch",
    ),
    (
        "long ETH @2900 sl 2840 instant",
        "ETH",
        "long",
        "level",
        "2900",
        "2840",
        "rises_to",
        ("2960", "3020"),
        "entered",
        None,
        60,
        {"raw": True},
        37,
        "venue",
    ),
    # A1 (any BloFin coin): LINK is not on the bot's own list.
    (
        "long LINK now sl 14.2",
        "LINK",
        "long",
        "now",
        None,
        "14.2",
        None,
        ("14.9", "15.4"),
        "entered",
        None,
        300,
        {},
        450,
        None,
    ),
    (
        DATA_SAMPLE_MESSAGE,
        "ETH",
        "long",
        "level",
        "2750",
        "2690",
        "falls_to",
        ("2810", "2870"),
        "armed",
        None,
        35,
        {"volume_slows": True, "no_spike": True, "data": DATA_SAMPLE_CONDITIONS},
        None,
        "watch",
    ),
)


def seed_telegram_instructions(ctx: SeedContext) -> int:
    rows: list[TelegramTradeInstructionRow] = []
    bot_id = f"guest-{ctx.organization_id.hex[:24]}"
    for index, sample in enumerate(_SAMPLES):
        (message, coin, side, kind, level, stop, direction, targets, state, reason, ago,
         conditions, latency, route) = sample  # fmt: skip
        received = ctx.now - timedelta(minutes=int(str(ago)))
        rows.append(
            TelegramTradeInstructionRow(
                id=ctx.uid("telegram-instruction", index),
                organization_id=ctx.organization_id,
                user_id=ctx.user_id,
                bot_id=bot_id,
                telegram_update_id=index + 1,
                telegram_message_id=None,
                received_at=received,
                raw_text=str(message),
                parser="grammar",
                outcome="instruction",
                parsed={"conditions": conditions},
                state=str(state),
                reason=None if reason is None else str(reason),
                coin=str(coin),
                side=str(side),
                kind=str(kind),
                level=None if level is None else Decimal(str(level)),
                stop=Decimal(str(stop)),
                trigger_direction=None if direction is None else str(direction),
                plan={
                    "targets": [{"price": price} for price in targets],  # type: ignore[union-attr]
                    "conditions": conditions,
                    "route": route,
                },
                risk_usd=Decimal("50"),
                expires_at=received + timedelta(hours=4),
                armed_at=received,
                finished_at=None if state == "armed" else received + timedelta(minutes=30),
                latency_ms=_latency(latency, route),
            )
        )
    rows.append(_sample_alert(ctx, bot_id, index=len(rows)))
    ctx.session.add_all(rows)
    ctx.session.flush()
    return len(rows)


def _sample_alert(ctx: SeedContext, bot_id: str, *, index: int) -> TelegramTradeInstructionRow:
    """One market alert (notify only, never trades) that has already sent its message."""

    received = ctx.now - timedelta(minutes=50)
    sent_at = received + timedelta(minutes=22)
    clock = sent_at.astimezone(ALERT_TIMEZONE).strftime("%a %H:%M %Z")
    args = AlertArgs(
        coin="SOL", kind=AlertKind.PRICE_CROSS, price=Decimal("148"), direction="above"
    )
    return TelegramTradeInstructionRow(
        id=ctx.uid("telegram-instruction", index),
        organization_id=ctx.organization_id,
        user_id=ctx.user_id,
        bot_id=bot_id,
        telegram_update_id=index + 1,
        telegram_message_id=None,
        received_at=received,
        raw_text="tell me when SOL hits 148",
        parser="grammar",
        outcome="instruction",
        parsed=args.to_payload(),
        state="closed",
        reason="alert_sent",
        coin="SOL",
        kind=KIND_ALERT,
        level=Decimal("148"),
        trigger_direction="rises_to",
        plan={
            "alert": {
                "phase": "rearm",
                "last_sent_at": sent_at.isoformat(),
                "sent": 1,
                "last_message": f"🔔 SOL rose to $148\nPrice $148.06 at {clock}\nAlert done.",
            }
        },
        expires_at=received + timedelta(hours=8),
        armed_at=received,
        finished_at=sent_at,
        latency_ms={"parsed": 1, "replied": 240},
    )


def _latency(latency: object, route: object) -> dict[str, int]:
    if latency is None:
        return {}
    if route == "venue":
        # A BloFin trigger: armed in ~0.4 s, filled on BloFin ``latency`` ms after the touch.
        return {"parsed": 1, "order_acknowledged": 380, "venue_fill_ms": int(str(latency))}
    return {"parsed": 1, "order_acknowledged": int(str(latency))}

"""A compact picture of the account for the brain: what is open, armed and risky.

Read-only and best-effort: each source may be missing or fail, and the snapshot
then simply leaves that part out. It is data for the brain to quote ("how's my
ETH trade?"); nothing in it is an instruction.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import structlog

from app.telegram_conversation.open_trade_facts import REF_KEY
from app.telegram_conversation.services import ConversationServices
from app.telegram_conversation.trade_refs import TradeRef, instruction, journal_trade
from app.telegram_trade_instructions import messages

logger = structlog.get_logger(__name__)

_MAX_PRICE_COINS = 4
_MAX_ITEMS = 12

PositionsSource = Callable[[], list[dict[str, Any]]]
HoldSource = Callable[[], str | None]
AccountSource = Callable[[], dict[str, Any]]


def _trade_line(trade: dict[str, Any]) -> str:
    line = f"{trade['coin']} {trade['side']}, entry {trade['entry']}, stop {trade['stop']}"
    pnl = trade.get("unrealized_pnl_usd")
    if pnl is not None:
        sign, amount = ("-", pnl[1:]) if pnl.startswith("-") else ("+", pnl.lstrip("+"))
        line += f", P&L {sign}${amount}"
        if trade.get("r_so_far") is not None:
            line += f", {trade['r_so_far']}R"
    elif trade.get("unavailable"):
        line += f" (P&L not available: {trade['unavailable']})"
    return line


@dataclass(slots=True)
class Snapshot:
    data: dict[str, Any] = field(default_factory=dict)
    # The trades behind ``data`` (armed instructions, open journal trades). Server-side
    # only: never part of ``data``, so never in the model payload.
    refs: tuple[TradeRef, ...] = ()

    def summary(self) -> str:
        """The same facts as plain words (used when a model reply quotes a number it
        cannot back)."""

        lines: list[str] = []
        armed = self.data.get("armed") or []
        trades = self.data.get("open_trades") or []
        if armed:
            lines.append("Armed: " + "; ".join(str(item["text"]) for item in armed))
        if trades:
            lines.append("Open trades: " + "; ".join(_trade_line(t) for t in trades))
        if not armed and not trades:
            lines.append("Nothing armed and no open trades.")
        account = self.data.get("account") or {}
        if account.get("practice_account_equity_usd"):
            lines.append(f"Practice account equity: ${account['practice_account_equity_usd']}")
        if self.data.get("kill_switch"):
            lines.append("The kill switch is on: no new entries.")
        if self.data.get("daily_loss_limit_reached"):
            lines.append("The daily loss limit is reached: no new entries today.")
        return "\n".join(lines)


class SnapshotBuilder:
    def __init__(
        self,
        *,
        services: ConversationServices,
        clock: Callable[[], datetime],
        positions: PositionsSource | None = None,
        hold_reason: HoldSource | None = None,
        account: AccountSource | None = None,
    ) -> None:
        self._services = services
        self._clock = clock
        self._positions = positions
        self._hold_reason = hold_reason
        self._account = account

    def build(self, mentioned: set[str]) -> Snapshot:
        services = self._services
        data: dict[str, Any] = {
            "time_utc": self._clock().strftime("%Y-%m-%d %H:%M"),
            "watched_coins": sorted(services.coins),
        }
        coins: list[str] = sorted(mentioned)
        try:
            views = services.open_views()
        except Exception:
            logger.warning("telegram_conversation_snapshot_armed_failed", exc_info=True)
            views = []
        data["armed"] = [
            {
                "coin": view.coin,
                "side": view.side,
                "state": view.state,
                "text": messages.summary(view),
            }
            for view in views[:_MAX_ITEMS]
        ]
        refs: list[TradeRef] = [instruction(view.instruction_id) for view in views[:_MAX_ITEMS]]
        trades: list[dict[str, Any]] = []
        if self._positions is not None:
            try:
                trades = self._positions()[:_MAX_ITEMS]
            except Exception:
                logger.warning("telegram_conversation_snapshot_positions_failed", exc_info=True)
        visible: list[dict[str, Any]] = []
        for trade in trades:
            item = dict(trade)
            identity = item.pop(REF_KEY, None)
            if identity is not None:
                refs.append(journal_trade(identity))
            visible.append(item)
        trades = visible
        data["open_trades"] = trades
        for coin in [v.coin for v in views] + [str(t.get("coin", "")) for t in trades]:
            if coin and coin not in coins:
                coins.append(coin)
        prices: dict[str, str] = {}
        for coin in coins[:_MAX_PRICE_COINS]:
            price = services.reference_price(coin)
            if price is not None:
                prices[coin] = messages.format_price(price)
        data["prices"] = prices
        hold = None
        if self._hold_reason is not None:
            try:
                hold = self._hold_reason()
            except Exception:
                logger.warning("telegram_conversation_snapshot_hold_failed", exc_info=True)
        data["kill_switch"] = hold == "kill_switch"
        data["daily_loss_limit_reached"] = hold == "daily_loss_lock"
        if self._account is not None:
            try:
                account = self._account()
            except Exception:
                logger.warning("telegram_conversation_snapshot_account_failed", exc_info=True)
                account = {}
            if account:
                data["account"] = account
        return Snapshot(data, tuple(dict.fromkeys(refs)))

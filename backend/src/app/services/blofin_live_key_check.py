"""Runtime check that the live BloFin journal key is read-only.

Official contract, read 2026-12-01 from
https://docs.blofin.com/index.html#get-api-key-info :

``GET /api/v1/user/query-apikey`` returns ``uid``, ``apiName``, ``apiKey``,
``readOnly`` ("0: Read and Write. 1: Read only"), ``type``, ``expireTime``,
``createTime``, ``ips`` and ``parentUid``. The page has no separate transfer or
withdraw field. A key created with the TRANSFER permission is therefore not
distinguishable from this response alone; the documented ``readOnly`` flag is
the only permission signal, so the key must be created with Read permission
only (see docs/blofin_live_manual_journal.md).

The rule is fail-closed: the key is accepted only when ``readOnly`` is present
and equals 1 *and* no other field claims a trade, transfer or withdraw
permission. A missing, malformed or unexpected response is a refusal.
"""

from __future__ import annotations

from typing import Any

from app.providers.exchange.blofin_account import parse_account_permissions

# Static reason tokens. Safe to log and to send to Telegram (no key material).
LIVE_KEY_REFUSAL_REASONS = frozenset(
    {
        "key_info_unavailable",
        "key_permission_unclear",
        "key_not_read_only",
        "key_trade_permission",
        "key_transfer_permission",
        "key_withdraw_permission",
    }
)


def live_key_refusal(payload: Any) -> str | None:
    """Return a refusal reason token, or ``None`` when the key is provably read-only."""
    row = payload[0] if isinstance(payload, list) and len(payload) == 1 else payload
    if not isinstance(row, dict):
        return "key_info_unavailable"
    permissions = parse_account_permissions(row)
    if permissions.can_withdraw:
        return "key_withdraw_permission"
    if permissions.can_transfer:
        return "key_transfer_permission"
    flag = row.get("readOnly", row.get("read_only"))
    if isinstance(flag, bool) or flag is None:
        return "key_permission_unclear"
    if isinstance(flag, int | str):
        text = str(flag).strip()
        if text == "0":
            return "key_not_read_only"
        if text != "1":
            return "key_permission_unclear"
    else:
        return "key_permission_unclear"
    if permissions.can_trade:
        return "key_trade_permission"
    return None

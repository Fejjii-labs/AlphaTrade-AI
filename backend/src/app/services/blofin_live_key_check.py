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
and equals 1, no other field claims a trade, transfer or withdraw permission,
and ``ips`` lists at least one bound IP. A missing, malformed or unexpected
response is a refusal.
"""

from __future__ import annotations

from datetime import UTC, datetime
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
        "key_not_ip_bound",
    }
)


def key_expires_at(payload: Any) -> datetime | None:
    """``expireTime`` (Unix ms) as an aware datetime, or None when absent, zero or invalid."""
    row = payload[0] if isinstance(payload, list) and len(payload) == 1 else payload
    if not isinstance(row, dict):
        return None
    raw = row.get("expireTime")
    if isinstance(raw, bool) or not isinstance(raw, int | str):
        return None
    text = str(raw).strip()
    if not text.isascii() or not text.isdecimal() or len(text) > 15 or int(text) <= 0:
        return None
    return datetime.fromtimestamp(int(text) / 1000, UTC)


def live_key_refusal(payload: Any, *, allow_unbound: bool = False) -> str | None:
    """Return a refusal reason token, or ``None`` when the key is provably read-only.

    ``allow_unbound`` (``BLOFIN_LIVE_ALLOW_UNBOUND_KEY``, default off) accepts a key whose
    ``ips`` is absent or an empty list. Every other rule still applies, and a malformed
    ``ips`` value is still refused.
    """
    row = payload[0] if isinstance(payload, list) and len(payload) == 1 else payload
    if not isinstance(row, dict):
        return "key_info_unavailable"
    permissions = parse_account_permissions(row)
    if permissions.can_withdraw:
        return "key_withdraw_permission"
    if permissions.can_transfer:
        return "key_transfer_permission"
    if "readOnly" in row and "read_only" in row and str(row["readOnly"]) != str(row["read_only"]):
        return "key_permission_unclear"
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
    # A key that is not bound to IPs can be used from anywhere if it leaks, and BloFin
    # expires such keys. Missing, empty or malformed ``ips`` is a refusal.
    ips = row.get("ips")
    if allow_unbound and (ips is None or ips == []):
        return None
    if (
        not isinstance(ips, list)
        or not ips
        or any(not isinstance(ip, str) or not ip.strip() for ip in ips)
    ):
        return "key_not_ip_bound"
    return None

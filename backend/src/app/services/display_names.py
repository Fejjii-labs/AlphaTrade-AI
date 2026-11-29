"""Trader-facing display names: "Nested · BTC long · 15m".

Pure formatting over fields a record already carries. Never includes ids or hashes;
missing parts are left out rather than replaced with placeholders.
"""

from __future__ import annotations

import re

SEPARATOR = " · "
_FAMILY_LABELS = {
    "nested": "Nested",
    "nested_continuation": "Nested",
    "sfp": "SFP",
    "d_line": "D-line",
}


def _text(value: object) -> str:
    raw = getattr(value, "value", value)
    return str(raw).strip() if raw is not None else ""


def family_label(family: object) -> str:
    text = _text(family)
    return _FAMILY_LABELS.get(text.lower(), text.replace("_", " ").capitalize())


# Library template names: "D-line BTCUSDT short 30m c0b13a09802b" (older rows carry a
# content-hash token) or "D-line BTCUSDT short 30m (2)" (a plain counter for a second
# variant). Rows are never renamed; only what people see is cleaned.
_TEMPLATE_NAME = re.compile(
    r"^(?P<family>D-line|SFP|Nested)\s+(?P<symbol>[A-Za-z0-9-]+)\s+"
    r"(?P<direction>long|short)\s+(?P<timeframe>\d+[mhdwM])"
    r"(?:\s+[0-9a-fA-F]{8,})?(?:\s+\((?P<variant>\d+)\))?$",
    re.IGNORECASE,
)
# A standalone run of 8+ hex characters (a uuid, uuid slice or content hash) is internal.
_HEX_TOKEN = re.compile(r"\b[0-9a-fA-F]{8,}(?:-[0-9a-fA-F]{4,})*\b")
_QUOTE_SUFFIXES = ("-USDT", "-USDC", "USDT", "USDC", "-SWAP")


def strip_internal_tokens(name: object) -> str:
    """Remove hash/id tokens from a stored name and tidy the spacing."""
    return " ".join(_HEX_TOKEN.sub(" ", _text(name)).split())


def coin_label(symbol: object) -> str:
    """ "BTCUSDT" / "BTC-USDT" -> "BTC"; anything else is upper-cased as is."""
    text = _text(symbol).upper()
    for suffix in _QUOTE_SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix):
            return coin_label(text[: -len(suffix)])
    return text


def strategy_label(
    name: object = None,
    *,
    family: object = None,
    symbol: object = None,
    direction: object = None,
    timeframe: object = None,
) -> str:
    """The one trader-facing strategy label: "D-line · BTC short · 30m".

    Explicit fields win over what a generated library name encodes. A custom name is kept
    (with any hash/id token removed) and followed by the coin, side and timeframe given.
    Missing parts are left out. Never contains ids or hashes.
    """
    match = _TEMPLATE_NAME.match(_text(name))
    parsed = match.groupdict() if match else {}
    fam = family_label(family if _text(family) else parsed.get("family"))
    coin = coin_label(symbol if _text(symbol) else parsed.get("symbol"))
    side = (_text(direction) or parsed.get("direction") or "").lower()
    frame = _text(timeframe) or parsed.get("timeframe") or ""
    head = fam if fam and coin else strip_internal_tokens(name)
    label = SEPARATOR.join(part for part in (head, f"{coin} {side}".strip(), frame) if part)
    variant = parsed.get("variant")
    return f"{label} ({variant})" if variant else label

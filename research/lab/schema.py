"""Candidate schema: one small JSON file = one change. Strict: unknown keys are errors.

See research/lab/README.md for the field table. Everything defaults to "same as baseline",
so an empty candidate ({"id": "x", "hypothesis": "y"}) replays the baseline exactly.
"""

from __future__ import annotations

import hashlib
import json

SCHEMA_VERSION = 1
TOP = {"schema", "id", "hypothesis", "tp", "legs", "stop", "filters", "skip", "enforce_live_checks",
       "tp1_shift",
       # PREREG_entry_targets_2026-12-06.md (the entry extension; each is absent unless used)
       "tp2_min_gap_r", "admit_refused", "entry", "planned_reward",
       # owner-confirmed exit study of 2026-12-08 (PREREG_exit_study_2026-12-08.md); absent unless used
       "tp3_cap_r", "limit_entry",
       # owner-confirmed TP placement and planned-reward floor of 2026-12-09
       # (PREREG_tp_placement_2026-12-09.md); absent unless used
       "tp_place", "planned_reward_floor"}
ENTRY_BEYOND = {"skip", "retest"}  # what happens to a trade that closed too far past its break level
PLANNED_REWARD_REFERENCES = {"next_level"}
TP_MODES = {"baseline", "fixed_r", "swing"}
STOP_MODES = {"baseline", "none", "be_after_tp1", "minus_half_r_after_tp1", "be_at_r", "structure",
              "runner",
              # PREREG_stop_after_tp1_2026-12-04.md (fixed numbers live in replay.py)
              "be_on_close_beyond_tp1", "be_after_tp2", "tp2_time_exit"}
STRUCTURE_LEVELS = {"swing", "range", "step"}  # see replay.structure_stop
STRUCTURE_TFS = {"trade", "x4"}  # the trigger timeframe, or the chart 4x up
LEVEL_TFS = {"trade", "1h", "4h"}
FILTER_KEYS = {"trend_4h", "vol_pct", "hours_utc", "min_opposing_level_r",
               "max_stop_pct"}  # PREREG_exit_study_2026-12-08.md
TRADE_TFS = {"15m", "30m", "1h"}
LIMIT_PRICES = {"signal_close"}  # limit_entry.price: the close of the confirmation candle
LIMIT_UNTIL = {"signal_expiry"}  # limit_entry.until: the detector's own expires_at
SKIP_KEYS = {"symbols", "families", "timeframes", "directions", "stages"}
FAMILIES = {"nested", "dline", "live"}
HASH_EXCLUDED = {"id", "hypothesis"}  # the hash covers behaviour only


class CandidateError(ValueError):
    pass


def _keys(obj, allowed, where):
    if not isinstance(obj, dict):
        raise CandidateError(f"{where} must be an object")
    extra = set(obj) - allowed
    if extra:
        raise CandidateError(f"{where}: unknown keys {sorted(extra)}")


def _num(value, where, lo=None, hi=None):
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise CandidateError(f"{where} must be a number")
    if (lo is not None and value < lo) or (hi is not None and value > hi):
        raise CandidateError(f"{where} must be within [{lo}, {hi}]")
    return float(value)


STRUCTURE_KEYS = {"level", "tf", "be_after_tp1", "from_tp", "families"}


def _structure(stop: dict) -> dict:
    """stop.mode = structure: move the stop to market structure after filled targets.

    level: swing | range | step; tf: trade | x4; be_after_tp1: bool (default true);
    from_tp: 1-3 (first target after which structure moves apply, default 1);
    families: the families the rule applies to (default all; others replay the baseline stop).
    The fixed numbers (pivot width 2, 0.1 ATR buffer, 6-candle range under 1.5 ATR) live in
    replay.py and are not candidate parameters (no sweeping).
    """
    level = stop.get("level")
    if level not in STRUCTURE_LEVELS:
        raise CandidateError(f"stop.level must be one of {sorted(STRUCTURE_LEVELS)}")
    tf = stop.get("tf", "trade")
    if tf not in STRUCTURE_TFS:
        raise CandidateError(f"stop.tf must be one of {sorted(STRUCTURE_TFS)}")
    be = stop.get("be_after_tp1", True)
    if not isinstance(be, bool):
        raise CandidateError("stop.be_after_tp1 must be true or false")
    from_tp = stop.get("from_tp", 1)
    if isinstance(from_tp, bool) or not isinstance(from_tp, int) or not 1 <= from_tp <= 3:
        raise CandidateError("stop.from_tp must be an integer 1-3")
    fams = stop.get("families", sorted(FAMILIES))
    if not isinstance(fams, list) or not fams or not set(fams) <= FAMILIES:
        raise CandidateError(f"stop.families must be a non-empty list within {sorted(FAMILIES)}")
    return {"level": level, "tf": tf, "be_after_tp1": be, "from_tp": from_tp,
            "families": sorted(set(fams))}


RUNNER_KEYS = {"be_after_tp1", "trail", "trail_tf", "trail_from", "lock", "families",
               "fractions", "ext_half", "time_stop"}
RUNNER_TRAILS = {"candles", "swing", "atr"}
RUNNER_TRAIL_FROM = {"last", "tp2"}


def _runner(stop: dict) -> dict:
    """stop.mode = runner (PREREG_runner_rules.md): how the trade is managed once in profit.

    be_after_tp1: bool (default false); trail: candles (the baseline 5-candle trail) | swing;
    trail_tf: trade | x4 (swing only); trail_from: last (after the last target, as baseline) | tp2;
    lock: bool (give-back lock); families: as for structure (default all).
    PREREG_exit_ideas_2026-12-03.md adds: trail = atr (3 x ATR(14) of the trigger chart from the
    best price since entry); fractions: 1-3 leg fractions for the families in scope (the runner is
    the rest; merged on shorter ladders); ext_half: half of the runner exits at the 1.618 extension
    of the Nested impulse; time_stop: the runner closes after 12 closed trigger candles without a new
    best price. These keys appear in the normalized candidate only when used, so earlier hashes are
    unchanged. The fixed numbers (pivot width 2, 0.1 ATR buffer, lock from +2R keeping 50%, 3 x ATR,
    half the runner, 12 candles) live in replay.py.
    """
    be = stop.get("be_after_tp1", False)
    lock = stop.get("lock", False)
    if not isinstance(be, bool) or not isinstance(lock, bool):
        raise CandidateError("stop.be_after_tp1 and stop.lock must be true or false")
    trail = stop.get("trail", "candles")
    if trail not in RUNNER_TRAILS:
        raise CandidateError(f"stop.trail must be one of {sorted(RUNNER_TRAILS)}")
    tf = stop.get("trail_tf", "trade")
    if tf not in STRUCTURE_TFS:
        raise CandidateError(f"stop.trail_tf must be one of {sorted(STRUCTURE_TFS)}")
    start = stop.get("trail_from", "last")
    if start not in RUNNER_TRAIL_FROM:
        raise CandidateError(f"stop.trail_from must be one of {sorted(RUNNER_TRAIL_FROM)}")
    if trail != "swing" and (tf != "trade" or start != "last"):
        raise CandidateError("stop.trail_tf / trail_from need stop.trail = swing")
    ext_half, time_stop = stop.get("ext_half", False), stop.get("time_stop", False)
    if not isinstance(ext_half, bool) or not isinstance(time_stop, bool):
        raise CandidateError("stop.ext_half and stop.time_stop must be true or false")
    fractions = stop.get("fractions")
    if fractions is not None:
        if not isinstance(fractions, list) or not 1 <= len(fractions) <= 3:
            raise CandidateError("stop.fractions must be a list of 1-3 fractions (the runner is the rest)")
        fractions = [_num(x, "stop.fractions[]", 0.01, 1.0) for x in fractions]
        if sum(fractions) > 1.0 + 1e-9:
            raise CandidateError("stop.fractions must sum to at most 1")
    fams = stop.get("families", sorted(FAMILIES))
    if not isinstance(fams, list) or not fams or not set(fams) <= FAMILIES:
        raise CandidateError(f"stop.families must be a non-empty list within {sorted(FAMILIES)}")
    out = {"be_after_tp1": be, "trail": trail, "trail_tf": tf, "trail_from": start, "lock": lock,
           "families": sorted(set(fams))}
    if fractions is not None:  # new keys only when used: earlier candidate hashes stay unchanged
        out["fractions"] = fractions
    if ext_half:
        out["ext_half"] = True
    if time_stop:
        out["time_stop"] = True
    return out


def normalize(raw: dict) -> dict:
    """Validate and fill defaults. Returns the normalized candidate (a new dict)."""
    _keys(raw, TOP, "candidate")
    if raw.get("schema", SCHEMA_VERSION) != SCHEMA_VERSION:
        raise CandidateError(f"schema must be {SCHEMA_VERSION}")
    cid = raw.get("id")
    if not isinstance(cid, str) or not cid or len(cid) > 60 or not all(
        ch.isalnum() or ch in "-_" for ch in cid
    ):
        raise CandidateError("id must be 1-60 chars of letters, digits, - or _")
    hyp = raw.get("hypothesis")
    if not isinstance(hyp, str) or len(hyp.strip()) < 10:
        raise CandidateError("hypothesis must be a plain-words sentence (>= 10 chars)")

    tp = dict(raw.get("tp") or {"mode": "baseline"})
    _keys(tp, {"mode", "r", "tf", "min_r", "max_r"}, "tp")
    mode = tp.get("mode", "baseline")
    if mode not in TP_MODES:
        raise CandidateError(f"tp.mode must be one of {sorted(TP_MODES)}")
    out_tp: dict = {"mode": mode}
    if mode == "fixed_r":
        r = tp.get("r")
        if not isinstance(r, list) or not 1 <= len(r) <= 3:
            raise CandidateError("tp.r must be a list of 1-3 R multiples")
        r = [_num(x, "tp.r[]", 0.1, 20) for x in r]
        if r != sorted(r):
            raise CandidateError("tp.r must be ascending")
        out_tp["r"] = r
    elif mode == "swing":
        if tp.get("tf", "trade") not in LEVEL_TFS:
            raise CandidateError(f"tp.tf must be one of {sorted(LEVEL_TFS)}")
        lo = _num(tp.get("min_r", 0.5), "tp.min_r", 0.1, 20)
        hi = _num(tp.get("max_r", 4.0), "tp.max_r", 0.1, 20)
        if lo > hi:
            raise CandidateError("tp.min_r must be <= tp.max_r")
        out_tp.update({"tf": tp.get("tf", "trade"), "min_r": lo, "max_r": hi})
    elif set(tp) - {"mode"}:
        raise CandidateError("tp.baseline takes no other keys")

    legs = raw.get("legs")
    if legs is not None:
        if not isinstance(legs, list) or not 1 <= len(legs) <= 3:
            raise CandidateError("legs must be a list of 1-3 fractions (the runner is the rest)")
        legs = [_num(x, "legs[]", 0.01, 1.0) for x in legs]
        if sum(legs) > 1.0 + 1e-9:
            raise CandidateError("legs must sum to at most 1")
        if mode == "fixed_r" and len(legs) != len(out_tp["r"]):
            raise CandidateError("legs and tp.r must have the same length")

    stop = dict(raw.get("stop") or {"mode": "baseline"})
    _keys(stop, {"mode", "x", *STRUCTURE_KEYS, *RUNNER_KEYS}, "stop")
    smode = stop.get("mode", "baseline")
    if smode not in STOP_MODES:
        raise CandidateError(f"stop.mode must be one of {sorted(STOP_MODES)}")
    out_stop: dict = {"mode": smode}
    if smode == "be_at_r":
        out_stop["x"] = _num(stop.get("x"), "stop.x", 0.1, 10)
    elif "x" in stop:
        raise CandidateError("stop.x is only valid with stop.mode = be_at_r")
    if smode == "structure":
        if set(stop) & (RUNNER_KEYS - STRUCTURE_KEYS):
            raise CandidateError(f"stop.{sorted(set(stop) & (RUNNER_KEYS - STRUCTURE_KEYS))} "
                                 "only valid with stop.mode = runner")
        out_stop.update(_structure(stop))
    elif smode == "runner":
        if set(stop) & (STRUCTURE_KEYS - RUNNER_KEYS):
            raise CandidateError(f"stop.{sorted(set(stop) & (STRUCTURE_KEYS - RUNNER_KEYS))} "
                                 "only valid with stop.mode = structure")
        out_stop.update(_runner(stop))
    elif set(stop) & (STRUCTURE_KEYS | RUNNER_KEYS):
        raise CandidateError(f"stop.{sorted(set(stop) & (STRUCTURE_KEYS | RUNNER_KEYS))} "
                             "only valid with stop.mode = structure or runner")

    filters = dict(raw.get("filters") or {})
    _keys(filters, FILTER_KEYS, "filters")
    out_f: dict = {}
    tr = filters.get("trend_4h")
    if isinstance(tr, dict):  # PREREG_exit_study_2026-12-08.md: only for these families and timeframes
        _keys(tr, {"families", "timeframes"}, "filters.trend_4h")
        fams, tfs = tr.get("families"), tr.get("timeframes")
        if not isinstance(fams, list) or not fams or not set(fams) <= FAMILIES:
            raise CandidateError(f"filters.trend_4h.families must be a non-empty list within {sorted(FAMILIES)}")
        if not isinstance(tfs, list) or not tfs or not set(tfs) <= TRADE_TFS:
            raise CandidateError(f"filters.trend_4h.timeframes must be a non-empty list within {sorted(TRADE_TFS)}")
        out_f["trend_4h"] = {"families": sorted(set(fams)), "timeframes": sorted(set(tfs))}
    elif tr is not None and not isinstance(tr, bool):
        raise CandidateError("filters.trend_4h must be true, false or {families, timeframes}")
    elif tr:
        out_f["trend_4h"] = True
    if filters.get("vol_pct") is not None:
        v = filters["vol_pct"]
        _keys(v, {"min", "max"}, "filters.vol_pct")
        lo, hi = _num(v.get("min", 0), "vol_pct.min", 0, 100), _num(v.get("max", 100), "vol_pct.max", 0, 100)
        if lo >= hi:
            raise CandidateError("vol_pct.min must be < vol_pct.max")
        out_f["vol_pct"] = {"min": lo, "max": hi}
    if filters.get("hours_utc") is not None:
        h = filters["hours_utc"]
        _keys(h, {"allow", "deny"}, "filters.hours_utc")
        if bool(h.get("allow")) == bool(h.get("deny")):
            raise CandidateError("hours_utc needs exactly one of allow / deny")
        key = "allow" if h.get("allow") else "deny"
        hours = h[key]
        if not isinstance(hours, list) or not all(isinstance(x, int) and 0 <= x <= 23 for x in hours):
            raise CandidateError("hours_utc hours must be integers 0-23")
        out_f["hours_utc"] = {key: sorted(set(hours))}
    if filters.get("min_opposing_level_r") is not None:
        o = filters["min_opposing_level_r"]
        _keys(o, {"tf", "min_r"}, "filters.min_opposing_level_r")
        if o.get("tf", "trade") not in LEVEL_TFS:
            raise CandidateError(f"min_opposing_level_r.tf must be one of {sorted(LEVEL_TFS)}")
        out_f["min_opposing_level_r"] = {"tf": o.get("tf", "trade"),
                                         "min_r": _num(o.get("min_r"), "min_r", 0.1, 20)}

    if filters.get("max_stop_pct") is not None:  # PREREG_exit_study_2026-12-08.md
        out_f["max_stop_pct"] = _num(filters["max_stop_pct"], "filters.max_stop_pct", 0.1, 50)

    skip = dict(raw.get("skip") or {})
    _keys(skip, SKIP_KEYS, "skip")
    out_skip: dict = {}
    for key in SKIP_KEYS:
        if skip.get(key):
            vals = skip[key]
            if not isinstance(vals, list) or not all(isinstance(x, str) for x in vals):
                raise CandidateError(f"skip.{key} must be a list of strings")
            if key == "families" and not set(vals) <= FAMILIES:
                raise CandidateError(f"skip.families must be within {sorted(FAMILIES)}")
            out_skip[key] = sorted(set(vals))

    enforce = raw.get("enforce_live_checks", True)
    if not isinstance(enforce, bool):
        raise CandidateError("enforce_live_checks must be true or false")
    out = {"schema": SCHEMA_VERSION, "id": cid, "hypothesis": hyp.strip(), "tp": out_tp,
           "legs": legs, "stop": out_stop, "filters": out_f, "skip": out_skip,
           "enforce_live_checks": enforce}
    # PREREG_stop_after_tp1_2026-12-04.md: move this fraction from the TP2 leg to the TP1 leg of
    # every trade's own ladder (same prices). In the normalized candidate only when used, so
    # earlier candidate hashes stay unchanged.
    if raw.get("tp1_shift") is not None:
        if mode != "baseline" or legs is not None or out_stop.get("fractions") is not None:
            raise CandidateError("tp1_shift needs the baseline ladder (no tp, legs or stop.fractions)")
        out["tp1_shift"] = _num(raw["tp1_shift"], "tp1_shift", 0.01, 0.5)
    _entry_extension(raw, out)
    _exit_study(raw, out)
    _tp_placement(raw, out)
    return out


def _exit_study(raw: dict, out: dict) -> None:
    """PREREG_exit_study_2026-12-08.md (owner-confirmed one-off of 8 Dec 2026).

    ``tp3_cap_r``: on the trade's own ladder, TP3 sits at the nearer of its chart level and this
    many R from the entry, never before TP2 (when TP2 is already beyond the cap, TP3 fills with
    TP2 at TP2's price). Trades without a TP3 are unchanged. ``limit_entry``:
    ``{"price": "signal_close", "until": "signal_expiry", "families": ["nested"]}``: for the
    trades of these families, a resting limit at the close of the confirmation candle (the
    detector's own entry) replaces the market entry. It rests from the market-entry time until
    the detector's ``expires_at`` (the impulse candle's close plus ``confirmation_window`` = 24
    trigger candles) and fills only in a minute that trades strictly through it; no fill = no
    trade. The maker fee and no slippage apply to the entry; the ladder is rebuilt from the fill
    (``replay.rebuilt_ladder``). Both need the trade's own ladder, do not combine with each other
    or with the entry-extension options, and are in the normalized candidate only when used, so
    every earlier candidate hash is unchanged.
    """
    used = [k for k in ("tp3_cap_r", "limit_entry") if raw.get(k) is not None]
    if not used:
        return
    if len(used) > 1 or any(k in out for k in ("tp2_min_gap_r", "entry", "planned_reward")):
        raise CandidateError(f"{used} do not combine with each other or with an entry-extension option")
    if (out["tp"]["mode"] != "baseline" or out["legs"] is not None or "tp1_shift" in out
            or out["stop"].get("fractions") is not None):
        raise CandidateError(f"{used[0]} needs the baseline ladder (no tp, legs, tp1_shift or stop.fractions)")
    if used[0] == "tp3_cap_r":
        out["tp3_cap_r"] = _num(raw["tp3_cap_r"], "tp3_cap_r", 0.5, 20)
        return
    lim = raw["limit_entry"]
    _keys(lim, {"price", "until", "families"}, "limit_entry")
    if lim.get("price") not in LIMIT_PRICES:
        raise CandidateError(f"limit_entry.price must be one of {sorted(LIMIT_PRICES)}")
    if lim.get("until") not in LIMIT_UNTIL:
        raise CandidateError(f"limit_entry.until must be one of {sorted(LIMIT_UNTIL)}")
    fams = lim.get("families")
    if fams != ["nested"]:
        raise CandidateError('limit_entry.families must be ["nested"] (the expiry is the Nested detector\'s)')
    out["limit_entry"] = {"price": lim["price"], "until": lim["until"], "families": ["nested"]}


TP2_LEVELS = {"first", "second"}  # tp_place.tp2: the nearest qualifying level beyond TP1, or the one after


def _tp_placement(raw: dict, out: dict) -> None:
    """PREREG_tp_placement_2026-12-09.md (owner-confirmed one-off of 9 Dec 2026).

    ``tp_place``: ``{"tp1_r": 1.0, "tp2": "first" | "second"}``. ``tp1_r`` puts the Nested TP1 at
    that many R from the entry (live 0.75R) and rebuilds TP2 and TP3 from it as live does (first
    level beyond TP1, then the next); D-line keeps its TP1. ``tp2 = "second"`` (every family)
    skips the nearest qualifying level beyond TP1: TP2 sits at the second, TP3 at the third; with
    fewer than two levels the live ladder stands. Leg sizes and the stop are unchanged. With
    ``"admit_refused": true`` the new ladder goes through the live 1:1 check as live would: a
    signal that check refused (the registered companion set) is taken when its new ladder passes.
    ``planned_reward_floor``: refuse a trade whose planned reward (the live 1:1 check's arithmetic,
    the runner counted as zero) is under this many R instead of 1R. Both need the trade's own
    ladder, do not combine with each other, the entry extension or the 8 Dec options, and are in
    the normalized candidate only when used, so every earlier candidate hash is unchanged.
    """
    used = [k for k in ("tp_place", "planned_reward_floor") if raw.get(k) is not None]
    if not used:
        return
    others = ("tp2_min_gap_r", "entry", "planned_reward", "tp3_cap_r", "limit_entry")
    if len(used) > 1 or any(k in out for k in others):
        raise CandidateError(f"{used} do not combine with each other, the entry extension or the 8 Dec options")
    if (out["tp"]["mode"] != "baseline" or out["legs"] is not None or "tp1_shift" in out
            or out["stop"].get("fractions") is not None):
        raise CandidateError(f"{used[0]} needs the baseline ladder (no tp, legs, tp1_shift or stop.fractions)")
    if used[0] == "planned_reward_floor":
        if raw.get("admit_refused"):
            raise CandidateError("admit_refused does not combine with planned_reward_floor")
        out["planned_reward_floor"] = _num(raw["planned_reward_floor"], "planned_reward_floor", 1.0, 5.0)
        return
    place = raw["tp_place"]
    _keys(place, {"tp1_r", "tp2"}, "tp_place")
    tp1_r = _num(place.get("tp1_r", 0.75), "tp_place.tp1_r", 0.25, 3.0)
    tp2 = place.get("tp2", "first")
    if tp2 not in TP2_LEVELS:
        raise CandidateError(f"tp_place.tp2 must be one of {sorted(TP2_LEVELS)}")
    if tp1_r == 0.75 and tp2 == "first":
        raise CandidateError("tp_place must change something (tp1_r other than 0.75 or tp2 = second)")
    out["tp_place"] = {"tp1_r": tp1_r, "tp2": tp2}
    if raw.get("admit_refused"):
        out["admit_refused"] = True


def _entry_extension(raw: dict, out: dict) -> None:
    """PREREG_entry_targets_2026-12-06.md: three options that read the per-trade entry detail.

    ``tp2_min_gap_r``: a ladder level less than this many R beyond TP1 is not used as TP2; the next
    level is. With ``"admit_refused": true`` the rule is applied as live would apply it, before the
    1:1 planned-reward check: a signal that check refused (the registered companion set) is taken
    when its ladder under the rule passes the live checks. ``entry``: ``{"max_break_distance_r": 0.5, "beyond": "skip"}`` skips a trade whose
    confirmation candle closed more than that many R past the break level;
    ``"beyond": "retest", "retest_bars": 4`` replaces its market entry by a limit at the break
    level, filled only when price trades back to it within that many trigger candles (else no
    trade). ``planned_reward``: ``{"reference": "next_level"}`` admits the trades the live 1:1
    planned-reward check refused (the registered companion set) when the check passes with the
    next level in place of the first one; the trade keeps its first-level ladder.

    Each needs the trade's own (baseline) ladder, so none combines with ``tp``, ``legs``,
    ``tp1_shift`` or ``stop.fractions``, and they do not combine with each other. A key is in the
    normalized candidate only when used, so every earlier candidate hash stays unchanged.
    """
    used = [k for k in ("tp2_min_gap_r", "entry", "planned_reward") if raw.get(k) is not None]
    admit = raw.get("admit_refused", False)
    if not isinstance(admit, bool):
        raise CandidateError("admit_refused must be true or false")
    if admit and used != ["tp2_min_gap_r"] and (used or raw.get("tp_place") is None):
        raise CandidateError("admit_refused is only valid with tp2_min_gap_r or tp_place "
                             "(planned_reward always admits)")
    if not used:
        return
    if len(used) > 1:
        raise CandidateError(f"{used} do not combine: one entry-extension option per candidate")
    if (out["tp"]["mode"] != "baseline" or out["legs"] is not None or "tp1_shift" in out
            or out["stop"].get("fractions") is not None):
        raise CandidateError(f"{used[0]} needs the baseline ladder (no tp, legs, tp1_shift or stop.fractions)")
    if used[0] == "tp2_min_gap_r":
        out["tp2_min_gap_r"] = _num(raw["tp2_min_gap_r"], "tp2_min_gap_r", 0.05, 5)
        if admit:
            out["admit_refused"] = True
    elif used[0] == "entry":
        entry = raw["entry"]
        _keys(entry, {"max_break_distance_r", "beyond", "retest_bars"}, "entry")
        beyond = entry.get("beyond")
        if beyond not in ENTRY_BEYOND:
            raise CandidateError(f"entry.beyond must be one of {sorted(ENTRY_BEYOND)}")
        block = {"max_break_distance_r": _num(entry.get("max_break_distance_r"),
                                              "entry.max_break_distance_r", 0.05, 5),
                 "beyond": beyond}
        bars = entry.get("retest_bars")
        if beyond == "retest":
            if isinstance(bars, bool) or not isinstance(bars, int) or not 1 <= bars <= 24:
                raise CandidateError("entry.retest_bars must be an integer 1-24")
            block["retest_bars"] = bars
        elif bars is not None:
            raise CandidateError("entry.retest_bars is only valid with entry.beyond = retest")
        out["entry"] = block
    else:
        planned = raw["planned_reward"]
        _keys(planned, {"reference"}, "planned_reward")
        if planned.get("reference") not in PLANNED_REWARD_REFERENCES:
            raise CandidateError(f"planned_reward.reference must be one of {sorted(PLANNED_REWARD_REFERENCES)}")
        out["planned_reward"] = {"reference": planned["reference"]}


def needs_entry_detail(cand: dict) -> bool:
    """True when the candidate reads the per-trade entry detail (the registered side file)."""
    return any(k in cand for k in ("tp2_min_gap_r", "entry", "planned_reward", "limit_entry", "tp_place"))


def admits_refused(cand: dict) -> bool:
    """True when the candidate scores the registered "refused by planned reward" companion set."""
    return "planned_reward" in cand or bool(cand.get("admit_refused"))


def candidate_hash(cand: dict) -> str:
    """SHA-256 of the behavioural part of a normalized candidate (not id or hypothesis)."""
    body = {k: v for k, v in cand.items() if k not in HASH_EXCLUDED}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def load_candidate(path: str) -> dict:
    with open(path) as handle:
        try:
            raw = json.load(handle)
        except json.JSONDecodeError as exc:
            raise CandidateError(f"{path}: not valid JSON ({exc})") from exc
    return normalize(raw)

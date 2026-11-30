/**
 * Bot decision reason codes as one plain sentence. Exact codes first, then
 * keyword families; anything unknown reads as a generic safety-check skip so a
 * raw code never reaches the screen.
 */
const EXACT: Record<string, string> = {
  insufficient_daily_loss_allocation: "Daily loss budget used up.",
  // Older decisions only: the risk profile no longer caps demo leverage.
  demo_leverage_exceeds_profile_max: "Leverage was above the old risk profile cap (no longer applied).",
  demo_leverage_exceeds_ceiling: "Leverage must be between 1× and 10×.",
  demo_leverage_above_ceiling: "BloFin demo leverage is above 10×.",
  demo_liquidation_inside_stop: "Liquidation would hit before the stop.",
  demo_liquidation_inside_stop_buffer: "Liquidation would be too close to the stop.",
  demo_liquidation_estimate_invalid: "Could not estimate the liquidation price.",
  demo_maintenance_tiers_unavailable: "BloFin margin tiers were unavailable.",
  risk_limits_unverified: "Risk limits could not be checked.",
  kill_switch_unverified: "Kill switch state could not be checked.",
  stale_evidence: "Market data was too old.",
  no_trade_rules: "The strategy has no trade rules.",
};

const FAMILIES: Array<[RegExp, string]> = [
  [/kill_switch/, "Paused by the kill switch."],
  [/daily_loss|daily_target/, "Daily loss limit reached."],
  [/trades_per_day|daily_trade|trade_cap|bot_cap/, "Daily trade limit reached."],
  [/trade_slots|open_positions/, "Too many open positions."],
  [/exposure/, "Too much open exposure."],
  [/notional|position_size/, "Position would be too large."],
  [/liquidation/, "Liquidation would be too close to the stop."],
  [/leverage/, "Leverage setting does not match."],
  [/stop/, "Stop distance not allowed."],
  [/grade/, "Setup grade not allowed."],
  [/credential|not_connected|exchange_mode/, "BloFin demo is not connected."],
  [/stale|fresh/, "Market data was too old."],
  [/unreconciled|duplicate|already_open/, "A previous trade is still open."],
];

export function botReasonSentence(code: string | null | undefined): string | null {
  if (!code) return null;
  const key = code.trim().toLowerCase();
  if (EXACT[key]) return EXACT[key];
  for (const [pattern, sentence] of FAMILIES) if (pattern.test(key)) return sentence;
  return "Skipped by a safety check.";
}

/**
 * Why a confirmed setup was not traded, as a short phrase for the Strategies
 * cards. The loop's own skip codes first, then the decision sentences above
 * without their full stop; an unknown code reads as a generic phrase.
 */
const SKIP: Record<string, string> = {
  nested_timeframe_disabled_on_demo: "Timeframe not traded",
  dline_timeframe_disabled_on_demo: "Timeframe not traded",
  nested_stage_below_minimum_on_demo: "Stage below the minimum",
  nested_against_4h_trend: "Against the 4h trend",
  sfp_execution_plan_not_authorized: "SFP trading is off",
  dline_requires_demo_data_mode: "D-line trading is off",
  dline_requires_demo_partial_exits: "D-line trading is off",
  dline_retest_entry_unsupported_on_demo: "Retest entries not supported",
  demo_prior_entry_requires_reconciliation: "Coin already in a trade",
  blocked_portfolio_conflict: "Coin already in a trade",
  open_journal: "Coin already in a trade",
  demo_price_invalidates_setup: "Entry zone missed",
  dline_quote_reward_risk_below_minimum: "Reward too small for the risk",
  dline_stop_too_close_for_fees: "Stop too close after fees",
  demo_size_below_minimum: "Position too small for the exchange",
  blocked_cooldown: "Cooling down after a trade",
  breaker_active: "Paused after losses",
  risk_block: "Blocked by a risk limit",
  autonomous_mode_disarmed: "Bot was switched off",
  governed_demo_disarmed: "Bot was switched off",
  kill_switch_active: "Paused by the kill switch",
  unknown: "Reason not recorded",
};

export function skipReasonLabel(code: string): string {
  const key = code.trim().toLowerCase();
  return SKIP[key] ?? (botReasonSentence(key) ?? "Skipped by a safety check.").replace(/\.$/, "");
}

/** The most frequent skip reasons as plain phrases; codes with the same phrase are added up. */
export function topSkipReasons(
  reasons: ReadonlyArray<{ reason_code: string; count: number }>,
  limit = 5,
): Array<{ label: string; count: number }> {
  const totals = new Map<string, number>();
  for (const { reason_code, count } of reasons) {
    const label = skipReasonLabel(reason_code);
    totals.set(label, (totals.get(label) ?? 0) + count);
  }
  return [...totals]
    .map(([label, count]) => ({ label, count }))
    .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label))
    .slice(0, limit);
}

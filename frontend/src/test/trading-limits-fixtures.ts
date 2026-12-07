import type { TradingLimitsOverview } from "@/lib/api/types";

/** Owner view: 1% risk, 5% budget, a fifth of it used, equity down 1% on the day. */
export const demoLimits: TradingLimitsOverview = {
  is_sample: false,
  risk_model: "demo_v2",
  practice_account_linked: true,
  can_edit_risk: true,
  equity: "125430.00000000",
  equity_as_of: "2026-12-06T14:28:00Z",
  equity_source: "blofin_demo",
  equity_stale: false,
  day_start_equity: "126702.00000000",
  pnl_today: "-1272.00000000",
  pnl_today_percent: "-1.00",
  risk_per_trade_percent: "1",
  grade_risk_overrides: {},
  grades_gate_entries: false,
  sfp_risk_percent: "0.25",
  daily_loss_budget_percent: "5",
  daily_loss_used: "1254.30000000",
  daily_loss_used_percent: "1.00",
  daily_budget_reached: false,
  room_for_full_trade: true,
  kill_switch_threshold_percent: "5",
  kill_switch_basis: "demo_equity",
  kill_switch_tripped_today: false,
  simulator_equity_stop_percent: "10",
  limitations: [],
};

/** What a guest demo sandbox gets: the same shape, flagged as sample data. */
export const sampleLimits: TradingLimitsOverview = {
  ...demoLimits,
  is_sample: true,
  can_edit_risk: false,
  equity_source: "sample",
};

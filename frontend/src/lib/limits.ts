/**
 * Display helpers for limits measured in percent of account equity.
 *
 * Honesty rule: a figure that cannot be computed is null (shown as
 * "Unavailable"), never zero.
 */
import type { TradingLimitsOverview } from "@/lib/api/types";

type Numeric = string | number | null | undefined;

function finite(value: Numeric): number | null {
  if (value === null || value === undefined || value === "") return null;
  const numeric = typeof value === "number" ? value : Number(value);
  return Number.isFinite(numeric) ? numeric : null;
}

/** "50.00000000" → "50", "0.50000000" → "0.5". Unparseable text is returned as typed. */
export function plainNumber(value: Numeric): string {
  if (value === null || value === undefined) return "";
  const text = String(value).trim();
  if (!/^-?\d+(\.\d+)?$/.test(text)) return text;
  if (!text.includes(".")) return text;
  const [whole, fraction] = text.split(".");
  let end = fraction.length;
  while (end > 0 && fraction[end - 1] === "0") end -= 1;
  return end === 0 ? whole : `${whole}.${fraction.slice(0, end)}`;
}

/** "1%", "0.5%". Null when there is no value. */
export function plainPercent(value: Numeric): string | null {
  return finite(value) === null ? null : `${plainNumber(value)}%`;
}

/** "−1.0%", "+0.4%", "0.0%". */
export function signedPercent(value: Numeric, digits = 1): string | null {
  const numeric = finite(value);
  if (numeric === null) return null;
  const sign = numeric > 0 ? "+" : numeric < 0 ? "−" : "";
  return `${sign}${Math.abs(numeric).toFixed(digits)}%`;
}

/** "$1,254", "−$1,272". Whole dollars: these are helper figures, not ledger entries. */
export function wholeDollars(value: Numeric, options?: { signed?: boolean }): string | null {
  const numeric = finite(value);
  if (numeric === null) return null;
  const amount = Math.round(Math.abs(numeric)).toLocaleString("en-US");
  const sign = numeric < 0 ? "−" : options?.signed && numeric > 0 ? "+" : "";
  return `${sign}$${amount}`;
}

/** Dollar value of a percent of equity: (1, 125430) → "≈ $1,254 today". */
export function percentOfEquity(percent: Numeric, equity: Numeric): string | null {
  const p = finite(percent);
  const e = finite(equity);
  if (p === null || e === null || e <= 0) return null;
  return `≈ ${wholeDollars((e * p) / 100)} today`;
}

/** Amount as a percent of a balance, for fields stored as amounts: (50, 10000) → "0.5". */
export function amountAsPercent(amount: Numeric, balance: Numeric): string {
  const a = finite(amount);
  const b = finite(balance);
  if (a === null || b === null || b <= 0) return "";
  return plainNumber(((a / b) * 100).toFixed(4));
}

/** The reverse: (0.5, 10000) → "50". Null when the percent or balance is not a positive number. */
export function percentAsAmount(percent: Numeric, balance: Numeric): string | null {
  const p = finite(percent);
  const b = finite(balance);
  if (p === null || b === null || b <= 0 || p <= 0) return null;
  return plainNumber(((b * p) / 100).toFixed(8));
}

export type BudgetUse = {
  /** Share of the daily budget used, rounded down (99.6 reads 99, never 100 before it is used up). */
  share: number;
  /**
   * From the server's own refusal rule: "reached" when the budget is used up,
   * "near" when used + one full trade's risk would pass it (a full-size trade
   * would be refused now), "ok" otherwise.
   */
  tone: "ok" | "near" | "reached";
  /** "Daily budget used 1% of 5%": percent of equity used, against the budget. Same units on both sides. */
  label: string;
  /** "No new trades today" / "No room for another full-size trade"; null when there is room. */
  note: string | null;
};

export function budgetUse(limits: TradingLimitsOverview | null | undefined): BudgetUse | null {
  const used = finite(limits?.daily_loss_used_percent);
  const budget = finite(limits?.daily_loss_budget_percent);
  if (!limits || used === null || budget === null || budget <= 0) return null;
  const share = Math.max(0, Math.floor((used / budget) * 100));
  const tone = limits.daily_budget_reached === true ? "reached" : limits.room_for_full_trade === false ? "near" : "ok";
  return {
    share,
    tone,
    label: `Daily budget used ${plainNumber(limits.daily_loss_used_percent)}% of ${plainNumber(limits.daily_loss_budget_percent)}%`,
    note: tone === "reached" ? "No new trades today" : tone === "near" ? "No room for another full-size trade" : null,
  };
}

/** "−1.0% · −$1,272"; null when either figure is missing. */
export function todayPnlLabel(limits: TradingLimitsOverview | null | undefined): string | null {
  const percent = signedPercent(limits?.pnl_today_percent);
  const dollars = wholeDollars(limits?.pnl_today, { signed: true });
  return percent && dollars ? `${percent} · ${dollars}` : null;
}

/** "−1.0% of 5%": today's equity change against the kill-switch level. */
export function killSwitchProgress(limits: TradingLimitsOverview | null | undefined): string | null {
  const today = signedPercent(limits?.pnl_today_percent);
  const level = plainPercent(limits?.kill_switch_threshold_percent);
  return today && level ? `${today} of ${level}` : null;
}

/** "Practice account · as of 14:28 UTC", "Sample data", or null when there is no reading. */
export function limitsSourceLabel(limits: TradingLimitsOverview | null | undefined): string | null {
  if (!limits) return null;
  if (limits.is_sample) return "Sample data";
  if (!limits.equity_source || !limits.equity_as_of) return null;
  const at = new Date(limits.equity_as_of);
  if (Number.isNaN(at.getTime())) return null;
  const time = at.toISOString().slice(11, 16);
  return `Practice account · as of ${time} UTC${limits.equity_stale ? " (stale)" : ""}`;
}

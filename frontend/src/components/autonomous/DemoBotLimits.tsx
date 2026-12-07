"use client";

import type { ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import type { TradingLimitsOverview } from "@/lib/api/types";
import {
  budgetUse,
  killSwitchProgress,
  limitsSourceLabel,
  percentOfEquity,
  plainNumber,
  plainPercent,
  wholeDollars,
} from "@/lib/limits";

const UNAVAILABLE = "Unavailable";

function LimitRow({
  testId,
  label,
  value,
  equivalent,
  children,
}: {
  testId: string;
  label: string;
  value: ReactNode;
  /** "≈ $1,254 today": the percent in dollars at live equity. */
  equivalent?: string | null;
  children?: ReactNode;
}) {
  return (
    <div className="grid gap-1 py-3 md:grid-cols-[14rem_1fr]" data-testid={testId}>
      <dt className="text-text-secondary">{label}</dt>
      <dd className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-data text-text-primary">{value}</span>
          {equivalent ? <span className="text-xs text-text-muted">{equivalent}</span> : null}
        </div>
        {children ? <div className="space-y-1 text-xs text-text-muted">{children}</div> : null}
      </dd>
    </div>
  );
}

/** Read-only risk overrides under the risk per trade: per grade and per strategy family. */
function overrideLines(limits: TradingLimitsOverview): string[] {
  const lines = Object.entries(limits.grade_risk_overrides)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([grade, percent]) => `Grade ${grade}: ${plainNumber(percent)}%`);
  if (limits.sfp_risk_percent != null) lines.push(`SFP forward test: ${plainNumber(limits.sfp_risk_percent)}%`);
  if (limits.grades_gate_entries) lines.push("Grade C and ungraded setups are not traded");
  return lines;
}

/**
 * The limits the BloFin demo bot trades under, each in percent of live demo
 * equity with today's dollar equivalent. Values come from GET /autonomous/limits
 * (the bot's own risk settings and risk ledger); a figure the server does not
 * have reads "Unavailable". A guest demo shows the same rows with sample data.
 */
export function DemoBotLimits({
  limits,
  riskInput = null,
}: {
  limits: TradingLimitsOverview | null;
  /** Owner-only input for the risk per trade; null shows the value read-only. */
  riskInput?: ReactNode;
}) {
  if (!limits) {
    return (
      <p className="text-sm text-text-muted" data-testid="demo-limits-unavailable">
        {UNAVAILABLE}. The bot&apos;s limits could not be loaded; the server still enforces them.
      </p>
    );
  }
  const equity = wholeDollars(limits.equity);
  const source = limitsSourceLabel(limits);
  const use = budgetUse(limits);
  const progress = killSwitchProgress(limits);
  const overrides = overrideLines(limits);
  const risk = plainPercent(limits.risk_per_trade_percent);
  const budget = plainPercent(limits.daily_loss_budget_percent);
  const killLevel = plainPercent(limits.kill_switch_threshold_percent);
  const demoStop = limits.kill_switch_basis === "demo_equity";
  return (
    <div className="space-y-2 text-sm">
      <p className="flex flex-wrap items-center gap-2 text-xs text-text-secondary" data-testid="demo-limits-equity">
        {limits.is_sample ? <Badge variant="warning">Sample data</Badge> : null}
        <span>
          Live equity <span className="font-data text-text-primary">{equity ?? UNAVAILABLE}</span>
        </span>
        {source && !limits.is_sample ? (
          <span className={limits.equity_stale ? "text-warning" : undefined}>{source}</span>
        ) : null}
      </p>
      {limits.limitations.map((note) => (
        <p key={note} className="text-xs text-warning" data-testid="demo-limits-limitation">
          {note}
        </p>
      ))}
      <dl className="divide-y divide-border-subtle">
        <LimitRow
          testId="demo-limit-risk"
          label="Risk per trade"
          value={riskInput ? <span className="inline-flex items-center gap-1">{riskInput}%</span> : (risk ?? UNAVAILABLE)}
          equivalent={percentOfEquity(limits.risk_per_trade_percent, limits.equity)}
        >
          <p>The most one trade may lose at its stop. Enforced when the trade is sized and again before the order.</p>
          {overrides.length ? (
            <ul data-testid="demo-limit-risk-overrides">
              {overrides.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          ) : null}
        </LimitRow>
        <LimitRow
          testId="demo-limit-budget"
          label="Daily loss budget"
          value={budget ?? UNAVAILABLE}
          equivalent={percentOfEquity(limits.daily_loss_budget_percent, limits.equity)}
        >
          {budget ? (
            <p>
              Enforced: a new trade is refused when today&apos;s realized losses, the risk of open trades and the new
              trade&apos;s own risk would together pass it. Resets at 00:00 UTC.
            </p>
          ) : null}
          <p data-testid="demo-limit-budget-used">
            {use
              ? `Used today: ${plainNumber(limits.daily_loss_used_percent)}% of equity (${use.share}% of the budget)${
                  use.tone === "reached" ? ". No new trades today." : ""
                }`
              : `Used today: ${UNAVAILABLE}`}
          </p>
        </LimitRow>
        <LimitRow
          testId="demo-limit-kill-switch"
          label="Kill switch"
          value={killLevel ? `−${killLevel} on the day` : UNAVAILABLE}
          equivalent={percentOfEquity(limits.kill_switch_threshold_percent, limits.day_start_equity ?? limits.equity)}
        >
          <p data-testid="demo-limit-kill-progress">Today: {progress ?? UNAVAILABLE}</p>
          <p>
            {demoStop
              ? "Pauses all trading when demo equity falls this far below its 00:00 UTC level, open positions included. It uses the bot's daily stop percentage, the same value as the daily loss budget. Read-only here; only a person can switch trading back on."
              : `The equity stop on the simulator's books (${plainNumber(limits.simulator_equity_stop_percent)}%, a deployment setting). Read-only here.`}
            {limits.kill_switch_tripped_today ? " It was switched on today." : ""}
          </p>
          {demoStop ? (
            <p data-testid="demo-limit-kill-books">
              A second level, −{plainNumber(limits.simulator_equity_stop_percent)}% on the paper simulator&apos;s books
              (ACCOUNT_EQUITY_STOP_THRESHOLD_PERCENT, a deployment setting), also switches the same kill switch on.
            </p>
          ) : null}
        </LimitRow>
      </dl>
    </div>
  );
}

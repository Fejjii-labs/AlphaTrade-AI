"use client";

import type { ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import type { TradingLimitsOverview } from "@/lib/api/types";
import { budgetUse, limitsSourceLabel, todayPnlLabel } from "@/lib/limits";

export type KillSwitchDisplay = {
  /** False while the status is loading or could not be refreshed. */
  known: boolean;
  blocked: boolean;
};

export type StripLimits = {
  loading: boolean;
  /** GET /autonomous/limits; null when it failed to load. */
  data: TradingLimitsOverview | null;
};

/**
 * Today's status, shown in every dashboard venue: the kill switch (the only
 * thing that pauses trading), today's change in demo equity, how much of the
 * daily loss budget is used, and the alert count. Everything is a percent of
 * the demo account's live equity (GET /autonomous/limits, with its source and
 * the time of the reading). A missing figure reads "Unavailable", never 0.
 * The budget chip takes the warning colour only near the budget; at the budget
 * the bot opens no new trades, which the chip then says.
 */
export function DailyStatusStrip({
  limits,
  killSwitch,
  alerts,
}: {
  limits: StripLimits;
  killSwitch?: KillSwitchDisplay;
  /** Alert count link, so attention items stay visible off the Dashboard. */
  alerts?: ReactNode;
}) {
  const data = limits.data;
  const pnl = todayPnlLabel(data);
  const use = budgetUse(data);
  const source = limitsSourceLabel(data);
  const negative = pnl?.startsWith("−") ?? false;
  return (
    <section
      aria-label="Today's status"
      data-testid="dashboard-status-strip"
      className="flex flex-wrap items-center gap-2 rounded-control border border-border-subtle bg-surface-1 px-3 py-2 text-xs text-text-secondary"
    >
      {killSwitch?.known ? (
        killSwitch.blocked ? (
          <Badge variant="danger" data-testid="dashboard-strip-kill-switch">
            Paused
          </Badge>
        ) : (
          <Badge variant="success" data-testid="dashboard-strip-kill-switch">
            Not paused
          </Badge>
        )
      ) : (
        <Badge variant="warning" data-testid="dashboard-strip-kill-switch">
          Pause unknown
        </Badge>
      )}
      {limits.loading ? (
        <span data-testid="dashboard-strip-loading">Loading…</span>
      ) : (
        <>
          <span data-testid="dashboard-strip-pnl">
            Today{" "}
            {pnl ? (
              <span className={negative ? "font-data text-danger" : "font-data text-text-primary"}>{pnl}</span>
            ) : (
              "Unavailable"
            )}
          </span>
          {use ? (
            <Badge
              variant={use.tone === "reached" ? "danger" : use.tone === "near" ? "warning" : "muted"}
              data-testid="dashboard-strip-budget"
            >
              {use.label}
              {use.tone === "reached" ? " · No new trades today" : ""}
            </Badge>
          ) : (
            <span data-testid="dashboard-strip-budget">Daily budget: Unavailable</span>
          )}
          {source ? (
            <span
              data-testid="dashboard-strip-source"
              className={data?.equity_stale ? "text-warning" : "text-text-muted"}
            >
              {source}
            </span>
          ) : null}
        </>
      )}
      {alerts}
    </section>
  );
}

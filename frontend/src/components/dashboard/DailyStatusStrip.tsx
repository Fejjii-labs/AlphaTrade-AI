"use client";

import type { ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import type { SourceResult } from "@/components/workflows/sourceResult";
import type { DashboardSummary, TradingLimitsOverview } from "@/lib/api/types";
import { humanizeToken } from "@/lib/format";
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
 * Paper-simulator badges for a workspace with no practice account: its own
 * discipline state and its saved daily loss warning (display only, AT-ADR-152).
 */
function PaperBadges({ summary }: { summary?: SourceResult<DashboardSummary> }) {
  const daily = summary?.available ? summary.data?.daily_discipline ?? null : null;
  if (!daily) return null;
  return (
    <>
      <Badge
        variant={daily.loss_lock_active ? "danger" : daily.discipline_status === "calm" ? "success" : "warning"}
        data-testid="dashboard-strip-discipline"
      >
        {humanizeToken(daily.discipline_status)}
      </Badge>
      {daily.loss_lock_active ? <Badge variant="warning">Loss limit reached</Badge> : null}
      {daily.overtrading_warning_active ? <Badge variant="warning">Overtrading warning</Badge> : null}
      {daily.green_day_protection_active ? <Badge variant="warning">Green day protection</Badge> : null}
    </>
  );
}

/**
 * Today's status, shown in every dashboard venue: the kill switch (the only
 * thing that pauses trading), today's change in demo equity, how much of the
 * daily loss budget is used, and the alert count. Everything is a percent of
 * the demo account's live equity (GET /autonomous/limits, with its source and
 * the time of the reading). A missing figure reads "Unavailable", never 0.
 * The budget chip follows the server's refusal rule: warning colour once a
 * full-size trade no longer fits, "No new trades today" once it is used up.
 * A workspace with no practice account keeps its paper-simulator badges.
 */
export function DailyStatusStrip({
  limits,
  summary,
  killSwitch,
  alerts,
}: {
  limits: StripLimits;
  /** Dashboard summary: the paper badges for a workspace with no practice account. */
  summary?: SourceResult<DashboardSummary>;
  killSwitch?: KillSwitchDisplay;
  /** Alert count link, so attention items stay visible off the Dashboard. */
  alerts?: ReactNode;
}) {
  const data = limits.data;
  const pnl = todayPnlLabel(data);
  const use = budgetUse(data);
  const source = limitsSourceLabel(data);
  const negative = pnl?.startsWith("−") ?? false;
  const unlinked = data != null && !data.is_sample && !data.practice_account_linked;
  const limitsOff = data != null && !data.is_sample && data.practice_account_linked && data.risk_model !== "demo_v2";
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
      ) : unlinked ? (
        <>
          <span data-testid="dashboard-strip-no-practice">No practice account linked</span>
          <PaperBadges summary={summary} />
        </>
      ) : limitsOff ? (
        <span data-testid="dashboard-strip-limits-off">Practice account limits unavailable: its percent limits are switched off</span>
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
              {use.note ? ` · ${use.note}` : ""}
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

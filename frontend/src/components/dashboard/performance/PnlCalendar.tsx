import { ChevronLeft, ChevronRight, RotateCcw } from "lucide-react";
import Link from "next/link";

import { Skeleton } from "@/components/ui/skeleton";

import type { JournalDashboardDay, JournalDashboardDayTrade, JournalDashboardSummary } from "@/lib/api/types";
import { formatCount, formatMonetary, formatPercent } from "@/lib/format";
import { cn } from "@/lib/utils";

import {
  buildCalendarWeeks,
  formatCompactPnl,
  monthLabel,
  pnlTone,
  type MonthRef,
} from "./performance-model";

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

const cellTone = {
  profit: "border-success-border bg-success-muted",
  loss: "border-danger-border bg-danger-muted",
  flat: "border-border bg-surface-2",
  none: "border-border bg-surface-2",
} as const;

const valueTone = {
  profit: "text-success",
  loss: "text-danger",
  flat: "text-text-primary",
  none: "text-text-muted",
} as const;

// 44px touch targets on phones, compact from sm up.
const NAV_BUTTON =
  "inline-flex h-11 items-center justify-center rounded-control text-text-secondary hover:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus sm:h-9";

function signedR(value: string | null | undefined): string | null {
  if (value === null || value === undefined) return null;
  const n = Number(value);
  if (!Number.isFinite(n)) return null;
  return `${n > 0 ? "+" : n < 0 ? "−" : ""}${Math.abs(n).toFixed(2)}R`;
}

/** The day's trades on hover or keyboard focus: coin, side, strategy, P&L and R. */
function DayTrades({
  date,
  trades,
  alignRight,
}: {
  date: string;
  trades: JournalDashboardDayTrade[];
  alignRight: boolean;
}) {
  return (
    <div
      role="tooltip"
      data-testid={`calendar-day-trades-${date}`}
      className={cn(
        "absolute top-full z-30 mt-1 hidden w-64 rounded-card border border-border bg-surface-1 p-2 text-left shadow-lg group-hover:block group-focus-within:block",
        alignRight ? "right-0" : "left-0",
      )}
    >
      <p className="mb-1 text-[11px] text-text-muted">{date}</p>
      <ul className="space-y-1">
        {trades.map((trade) => {
          const tone = pnlTone(trade.net_pnl ?? null);
          const r = signedR(trade.r_multiple);
          return (
            <li key={trade.trade_id} className="text-xs">
              <Link
                href={`/journal?trade_id=${encodeURIComponent(trade.trade_id)}`}
                className="flex items-baseline justify-between gap-2 rounded-control px-1 py-0.5 hover:bg-surface-2"
              >
                <span className="min-w-0 truncate text-text-primary">
                  {trade.coin} {trade.direction === "short" ? "short" : "long"}
                  <span className="text-text-muted">
                    {" · "}
                    {[trade.strategy, trade.timeframe].filter(Boolean).join(" ")}
                  </span>
                </span>
                <span className={cn("shrink-0 font-data", valueTone[tone])}>
                  {trade.net_pnl === null || trade.net_pnl === undefined ? "pending" : formatMonetary(trade.net_pnl)}
                  {r ? <span className="text-text-muted"> · {r}</span> : null}
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function DayCell({
  date,
  day,
  isToday,
  loading,
  alignRight = false,
}: {
  date: string;
  day: JournalDashboardDay | undefined;
  isToday: boolean;
  loading: boolean;
  alignRight?: boolean;
}) {
  const dayNumber = Number(date.slice(8));
  const todayRing = isToday ? "ring-2 ring-accent ring-offset-1 ring-offset-surface-1" : "";
  const todaySuffix = isToday ? " (today)" : "";
  if (loading) {
    return (
      <div role="cell" className="min-h-[56px] p-0.5 sm:min-h-[84px]">
        <Skeleton className="h-full min-h-[52px] w-full sm:min-h-[80px]" />
      </div>
    );
  }
  if (!day) {
    return (
      <div
        role="cell"
        aria-label={`${date}${todaySuffix}: no closed trades`}
        aria-current={isToday ? "date" : undefined}
        className={cn(
          "min-h-[56px] rounded-control border border-transparent p-0.5 sm:min-h-[84px] sm:p-1.5",
          todayRing,
        )}
      >
        <span className={cn("block text-right text-[11px]", isToday ? "font-semibold text-accent" : "text-text-muted")}>
          {dayNumber}
        </span>
      </div>
    );
  }
  const tone = pnlTone(day.net_pnl);
  const pending = (day.pnl_pending_count ?? 0) > 0;
  const allPending = pending && day.net_pnl === null;
  const netText = allPending ? "P&L pending from BloFin" : `${formatMonetary(day.net_pnl)} net`;
  const label = `${date}${todaySuffix}: ${netText}${pending && !allPending ? " (some P&L pending from BloFin)" : ""}, ${
    day.trade_count
  } trade${day.trade_count === 1 ? "" : "s"}, win ${formatPercent(day.win_rate, 0)}`;
  const trades = day.trades ?? [];
  return (
    <div role="cell" className="group relative min-w-0">
      <div
        tabIndex={trades.length ? 0 : undefined}
        className={cn(
          "flex h-full min-h-[56px] min-w-0 flex-col overflow-hidden rounded-control border p-0.5 text-center focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus sm:min-h-[84px] sm:p-1.5",
          cellTone[tone],
          todayRing,
        )}
        title={trades.length ? undefined : label}
        aria-label={label}
      aria-current={isToday ? "date" : undefined}
      data-testid={`calendar-day-${date}`}
      data-tone={tone}
      data-pending={pending ? "true" : undefined}
    >
      <span className="flex items-center justify-end gap-1 text-[11px] text-text-secondary">
        {pending ? <span className="h-1.5 w-1.5 rounded-full bg-warning" aria-hidden="true" /> : null}
        {dayNumber}
      </span>
      {/* Phones get whole units so a 7-column cell never truncates the sign or digits. */}
      <span className={cn("truncate font-data text-[10px] font-semibold sm:hidden", valueTone[tone])}>
        {allPending ? "Pending" : formatCompactPnl(day.net_pnl, { whole: true })}
      </span>
      <span className={cn("hidden truncate font-data text-sm font-semibold sm:block", valueTone[tone])}>
        {allPending ? "Pending" : formatCompactPnl(day.net_pnl)}
      </span>
      <span className="hidden text-[11px] text-text-secondary sm:block">
        {day.trade_count} trade{day.trade_count === 1 ? "" : "s"}
      </span>
      <span className="hidden text-[11px] text-text-muted sm:block">
        {formatPercent(day.win_rate, 0)}
      </span>
      </div>
      {trades.length ? <DayTrades date={date} trades={trades} alignRight={alignRight} /> : null}
    </div>
  );
}

export function PnlCalendar({
  month,
  days,
  summary,
  tradeCoverage,
  loading = false,
  error = false,
  todayIso = null,
  onPrev,
  onNext,
  onToday,
  onRetry,
}: {
  month: MonthRef;
  days: JournalDashboardDay[];
  summary: JournalDashboardSummary | null;
  tradeCoverage?: string;
  loading?: boolean;
  error?: boolean;
  /** Local ISO date to outline; null hides the marker. */
  todayIso?: string | null;
  onPrev: () => void;
  onNext: () => void;
  onToday: () => void;
  onRetry?: () => void;
}) {
  const byDate = new Map(days.map((day) => [day.date, day]));
  const weeks = buildCalendarWeeks(month, days);
  const monthTone = pnlTone(summary?.net_pnl);
  return (
    <section
      className="rounded-card border border-border-subtle bg-surface-1 p-3 sm:p-4"
      aria-label="Monthly P&L calendar"
      data-testid="pnl-calendar"
    >
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={onPrev}
            aria-label="Previous month"
            className={cn(NAV_BUTTON, "w-11 sm:w-9")}
          >
            <ChevronLeft className="h-4 w-4" />
          </button>
          <h3
            className="min-w-[7.5rem] text-center sm:min-w-[8.5rem] text-sm font-semibold text-text-primary"
            data-testid="calendar-month"
            aria-live="polite"
          >
            {monthLabel(month)}
          </h3>
          <button
            type="button"
            onClick={onNext}
            aria-label="Next month"
            className={cn(NAV_BUTTON, "w-11 sm:w-9")}
          >
            <ChevronRight className="h-4 w-4" />
          </button>
          <button
            type="button"
            onClick={onToday}
            className={cn(NAV_BUTTON, "ml-1 whitespace-nowrap border border-border-subtle px-3 text-xs")}
          >
            This month
          </button>
        </div>
        <p className="text-xs text-text-secondary" data-testid="calendar-month-total">
          Monthly:{" "}
          <span className={cn("font-data font-semibold", valueTone[monthTone])}>
            {loading ? "…" : formatMonetary(error ? null : summary?.net_pnl)}
          </span>
          {loading || error ? null : (
            <>
              {" "}
              · <span className="font-data">{formatCount(days.length)}</span> trading day
              {days.length === 1 ? "" : "s"}
              {tradeCoverage ? ` · ${tradeCoverage}` : ""}
            </>
          )}
        </p>
      </div>
      {error ? (
        <p
          role="alert"
          className="mb-3 rounded-control border border-danger-border bg-danger-muted px-3 py-2 text-xs text-danger"
          data-testid="calendar-error"
        >
          Couldn&apos;t load.{" "}
          {onRetry ? (
            <button
              type="button"
              onClick={onRetry}
              className="ml-2 inline-flex items-center gap-1 font-medium underline underline-offset-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
            >
              <RotateCcw className="h-3 w-3" aria-hidden="true" />
              Retry
            </button>
          ) : null}
        </p>
      ) : null}

      <div
        role="table"
        aria-label={`Daily net P&L, ${monthLabel(month)}`}
        aria-busy={loading || undefined}
        className="grid grid-cols-7 gap-0.5 sm:gap-1 md:grid-cols-[repeat(7,minmax(0,1fr))_minmax(84px,0.9fr)]"
      >
        <div role="row" className="contents">
          {WEEKDAYS.map((name) => (
            <div
              key={name}
              role="columnheader"
              aria-label={name}
              className="pb-1 text-center text-[11px] font-medium text-text-muted"
            >
              {/* One letter on phones keeps seven columns readable. */}
              <span aria-hidden="true" className="sm:hidden">
                {name[0]}
              </span>
              <span aria-hidden="true" className="hidden sm:inline">
                {name}
              </span>
            </div>
          ))}
          <div
            role="columnheader"
            className="hidden pb-1 text-center text-[11px] font-medium text-text-muted md:block"
          >
            Week
          </div>
        </div>
        {weeks.map((week) => (
          <div key={week.index} role="row" className="contents">
            {week.cells.map((date, index) =>
              date ? (
                <DayCell
                  key={date}
                  date={date}
                  day={byDate.get(date)}
                  isToday={date === todayIso}
                  loading={loading}
                  alignRight={index >= 4}
                />
              ) : (
                <div key={`blank-${week.index}-${index}`} role="cell" />
              ),
            )}
            <div
              role="cell"
              className="hidden flex-col justify-center rounded-control bg-surface-2 px-2 py-1.5 md:flex"
              data-testid={`calendar-week-${week.index}`}
            >
              <span className="text-[11px] text-text-muted">Week {week.index}</span>
              {loading ? (
                <Skeleton className="mt-1 h-4 w-14" />
              ) : (
                <>
                  <span
                    className={cn("font-data text-sm font-semibold", valueTone[pnlTone(week.netPnl)])}
                  >
                    {formatCompactPnl(week.netPnl)}
                  </span>
                  <span className="text-[11px] text-text-secondary">
                    {week.tradingDays} day{week.tradingDays === 1 ? "" : "s"}
                  </span>
                </>
              )}
            </div>
          </div>
        ))}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-text-secondary" aria-hidden="true">
        <span className="inline-flex items-center gap-1.5">
          <span className="h-3 w-3 rounded-sm border border-success-border bg-success-muted" /> Net profit day
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="h-3 w-3 rounded-sm border border-danger-border bg-danger-muted" /> Net loss day
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="h-3 w-3 rounded-sm border border-border bg-surface-2" /> Flat day
        </span>
        {todayIso ? (
          <span className="inline-flex items-center gap-1.5">
            <span className="h-3 w-3 rounded-sm ring-2 ring-accent" /> Today
          </span>
        ) : null}
      </div>
      {loading ? null : (
      <ul className="mt-3 grid grid-cols-2 gap-2 text-xs sm:grid-cols-3 md:hidden" aria-label="Weekly totals">
        {weeks.map((week) => (
          <li key={week.index} className="rounded-control bg-surface-2 px-2 py-1.5">
            Week {week.index}:{" "}
            <span className={cn("font-data font-semibold", valueTone[pnlTone(week.netPnl)])}>
              {formatCompactPnl(week.netPnl)}
            </span>
          </li>
        ))}
      </ul>
      )}
    </section>
  );
}

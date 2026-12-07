"use client";

import { RotateCcw } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { UnavailableState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { api } from "@/lib/api";
import type {
  JournalDashboardScope,
  JournalPerformanceDashboardParams,
  JournalPerformanceDashboardResponse,
  JournalTradeSource,
} from "@/lib/api/types";
import { formatCount } from "@/lib/format";
import { zonedToday } from "@/lib/timezone";

import { CumulativePnlChart } from "./CumulativePnlChart";
import { OpenPositions } from "./OpenPositions";
import { PerformanceKpiCards } from "./PerformanceKpiCards";
import { PnlCalendar } from "./PnlCalendar";
import { ScoreRadar } from "./ScoreRadar";
import {
  DEFAULT_SCOPE,
  EXTRA_SCOPE_OPTIONS,
  RANGE_OPTIONS,
  SCOPE_OPTIONS,
  SOURCE_OPTIONS,
  browserTimezone,
  buildSampleDashboard,
  customRangeError,
  monthRange,
  rangeParams,
  shiftMonth,
  type MonthRef,
  type RangePreset,
} from "./performance-model";

type Loadable = {
  data: JournalPerformanceDashboardResponse | null;
  loading: boolean;
  error: boolean;
};

const FIELD =
  "min-h-9 rounded-control border border-border bg-surface-2 px-2 text-xs text-text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus aria-[invalid=true]:border-danger";

const IDLE: Loadable = { data: null, loading: true, error: false };

function useDashboardRequest(
  params: JournalPerformanceDashboardParams,
  enabled: boolean,
  reloadKey: string,
): Loadable {
  const [state, setState] = useState<Loadable>(IDLE);
  const key = JSON.stringify(params);
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    // Drop the previous response so no panel shows another range/month as current.
    setState(IDLE);
    api.journal
      .performanceCalendar(JSON.parse(key) as JournalPerformanceDashboardParams, {
        signal: controller.signal,
      })
      .then((data) => setState({ data, loading: false, error: false }))
      .catch(() => {
        if (!controller.signal.aborted) setState({ data: null, loading: false, error: true });
      });
    return () => controller.abort();
  }, [key, enabled, reloadKey]);
  return state;
}

/** Short "N of M verified" for demo headline P&L (verified = P&L reported by BloFin). */
function demoTradeCoverage(data: JournalPerformanceDashboardResponse | null) {
  if (data?.filters.scope !== "demo") return undefined;
  const summary = data.summary;
  return `${summary.pnl_sample_count} of ${summary.trade_count} verified`;
}

export function PerformanceDashboard({
  now,
  refreshKey = 0,
  scope: controlledScope,
  source: fixedSource,
  timezone,
}: {
  /** Injected for deterministic tests; defaults to the current time. */
  now?: Date;
  refreshKey?: number;
  /**
   * Account scope chosen by the page-level venue control. When set, this panel
   * hides its own scope picker so one control drives every dashboard block.
   */
  scope?: JournalDashboardScope;
  /** Source chosen by the page-level account tab. When set, the source picker is hidden. */
  source?: JournalTradeSource;
  /**
   * Resolved day-bucket zone from the page (risk settings → browser → UTC).
   * `null` = still resolving (no request yet); omitted = browser zone.
   */
  timezone?: string | null;
}) {
  const tz = useMemo(
    () => (timezone === undefined ? browserTimezone() : timezone),
    [timezone],
  );
  const today = useMemo(() => {
    const base = now ?? new Date();
    return tz ? zonedToday(tz, base) : base;
  }, [now, tz]);
  const thisMonth: MonthRef = { year: today.getFullYear(), month: today.getMonth() };
  const [preset, setPreset] = useState<RangePreset>("90d");
  const [ownScope, setOwnScope] = useState<JournalDashboardScope>(DEFAULT_SCOPE);
  const controlled = controlledScope !== undefined;
  const scope = controlledScope ?? ownScope;
  const [month, setMonth] = useState<MonthRef>(thisMonth);
  const [sample, setSample] = useState(false);
  // Source narrowing belongs to one scope; a scope change (local or from the
  // page venue control) drops it without an extra request under the old source.
  // The choices are fixed, so a narrowed response never hides the others.
  const [sourceState, setSourceState] = useState<{
    scope: JournalDashboardScope;
    value: JournalTradeSource | "";
  }>({ scope, value: "" });
  const source = fixedSource ?? (sourceState.scope === scope ? sourceState.value : "");
  const setSource = (value: JournalTradeSource | "") => setSourceState({ scope, value });
  const defaultCustom = useMemo(() => rangeParams("30d", today), [today]);
  const todayIso = defaultCustom.date_to ?? null;
  const [customFrom, setCustomFrom] = useState(defaultCustom.date_from ?? "");
  const [customTo, setCustomTo] = useState(defaultCustom.date_to ?? "");
  const [retryKey, setRetryKey] = useState(0);
  const retry = () => setRetryKey((key) => key + 1);

  const customError = preset === "custom" ? customRangeError(customFrom, customTo) : null;
  const rangeBlocked = !sample && customError !== null;
  const rangeQuery = useMemo(
    () => ({
      ...(preset === "custom" ? { date_from: customFrom, date_to: customTo } : rangeParams(preset, today)),
      scope,
      tz: tz ?? undefined,
      ...(source ? { source } : {}),
    }),
    [preset, customFrom, customTo, scope, source, today, tz],
  );
  const monthQuery = useMemo(
    () => ({ ...monthRange(month), scope, tz: tz ?? undefined, ...(source ? { source } : {}) }),
    [month, scope, source, tz],
  );
  const reloadKey = `${refreshKey}:${retryKey}`;
  const zoneReady = tz !== null;
  const range = useDashboardRequest(rangeQuery, zoneReady && !sample && !rangeBlocked, reloadKey);
  const calendar = useDashboardRequest(monthQuery, zoneReady && !sample, reloadKey);

  const changeScope = (next: JournalDashboardScope) => {
    setOwnScope(next);
    setSourceState({ scope: next, value: "" });
  };
  const resetRange = () => setPreset("90d");

  const sampleData = useMemo(() => (sample ? buildSampleDashboard(month) : null), [sample, month]);
  const rangeData = sample ? sampleData : rangeBlocked ? null : range.data;
  const rangeLoading = !sample && !rangeBlocked && range.loading;
  const monthData = sample ? sampleData : calendar.data;
  const empty = !sample && !rangeLoading && rangeData?.summary.trade_count === 0;
  const extraScope = EXTRA_SCOPE_OPTIONS.some((option) => option.value === scope);

  // Open trades on the BloFin demo account (bot and hand-placed); a guest demo gets sample
  // positions. Not shown for other scopes or under the sample-data toggle.
  const openPositions =
    scope === "demo" && !sample ? <OpenPositions refreshKey={refreshKey} /> : null;

  return (
    <div className="space-y-3" data-testid="performance-dashboard" data-sample={sample ? "true" : "false"}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-section">Performance</h2>
          {sample ? (
            <Badge variant="warning" data-testid="sample-data-badge">
              Sample data · not your trades
            </Badge>
          ) : rangeData ? (
            <Badge variant="muted" data-testid="performance-sample-size">
              Sample: {formatCount(rangeData.summary.trade_count)} trades
            </Badge>
          ) : null}
          {!sample && rangeData?.truncated ? (
            <Badge variant="warning" data-testid="performance-truncated">
              Newest {rangeData.max_rows} trades
              {rangeData.oldest_covered_date ? ` since ${rangeData.oldest_covered_date}` : ""}
            </Badge>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-3">
          {controlled ? null : (
            <>
          <SegmentedControl
            aria-label="Account scope"
            value={extraScope ? ("" as JournalDashboardScope) : scope}
            onChange={changeScope}
            options={SCOPE_OPTIONS.map((option) => ({ ...option, disabled: sample }))}
          />
          <label className="inline-flex items-center gap-1.5 text-xs text-text-secondary">
            <span className="sr-only sm:not-sr-only">Other</span>
            <select
              aria-label="Other trade scopes"
              value={extraScope ? scope : ""}
              disabled={sample}
              onChange={(event) =>
                changeScope((event.target.value || DEFAULT_SCOPE) as JournalDashboardScope)
              }
              className="min-h-9 rounded-control border border-border bg-surface-1 px-2 text-xs text-text-primary"
            >
              <option value="">—</option>
              {EXTRA_SCOPE_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
            </>
          )}
          {scope === "demo" && !sample && !fixedSource ? (
            <SegmentedControl
              aria-label="Trade source"
              value={source}
              onChange={setSource}
              options={SOURCE_OPTIONS}
            />
          ) : null}
          <SegmentedControl
            aria-label="Performance range"
            value={preset}
            onChange={setPreset}
            options={RANGE_OPTIONS.map((option) => ({ ...option, disabled: sample }))}
          />
          <label className="inline-flex min-h-9 cursor-pointer items-center gap-2 text-xs text-text-secondary">
            <input
              type="checkbox"
              checked={sample}
              onChange={(event) => setSample(event.target.checked)}
              className="h-4 w-4 accent-[var(--color-warning)]"
            />
            Sample data
          </label>
        </div>
      </div>

      {!sample && preset === "custom" ? (
        <div
          className="flex w-fit max-w-full flex-wrap items-end gap-3 rounded-control border border-border-subtle bg-surface-1 px-3 py-2"
          data-testid="performance-filters"
        >
          <fieldset className="flex flex-wrap items-end gap-2">
            <legend className="sr-only">Custom date range</legend>
            <label className="flex flex-col gap-1 text-xs text-text-secondary">
              From
              <input
                type="date"
                value={customFrom}
                max={customTo || undefined}
                onChange={(event) => setCustomFrom(event.target.value)}
                aria-invalid={customError ? true : undefined}
                aria-describedby={customError ? "performance-range-error" : undefined}
                className={FIELD}
              />
            </label>
            <label className="flex flex-col gap-1 text-xs text-text-secondary">
              To
              <input
                type="date"
                value={customTo}
                min={customFrom || undefined}
                onChange={(event) => setCustomTo(event.target.value)}
                aria-invalid={customError ? true : undefined}
                aria-describedby={customError ? "performance-range-error" : undefined}
                className={FIELD}
              />
            </label>
          </fieldset>
          <button
            type="button"
            onClick={resetRange}
            className="inline-flex min-h-9 items-center gap-1.5 rounded-control px-2 text-xs text-text-secondary hover:bg-surface-2 hover:text-text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            Reset filters
          </button>
          {customError ? (
            <p id="performance-range-error" role="alert" className="basis-full text-xs text-danger">
              {customError}
            </p>
          ) : null}
        </div>
      ) : null}

      {sample ? (
        <p
          role="status"
          className="rounded-control border border-warning-border bg-warning-muted px-3 py-2 text-xs text-badge-warning"
        >
          Sample data. None of these numbers come from your journal.
        </p>
      ) : null}

      {!sample && range.error ? (
        <>
          <UnavailableState message="Couldn't load." className="py-4" onRetry={retry} />
          {openPositions}
        </>
      ) : (
        <>
          {empty ? (
            <p
              role="status"
              className="rounded-control border border-dashed border-border bg-surface-1 px-3 py-2 text-sm text-text-muted"
              data-testid="performance-empty"
            >
              No closed trades in this range.
            </p>
          ) : null}
          {rangeBlocked ? (
            <p
              role="status"
              className="rounded-control border border-dashed border-border bg-surface-1 px-3 py-2 text-sm text-text-muted"
              data-testid="performance-range-pending"
            >
              Pick valid dates.
            </p>
          ) : (
            <PerformanceKpiCards
              summary={rangeData?.summary ?? null}
              risk={rangeData?.risk ?? null}
              tradeCoverage={sample ? undefined : demoTradeCoverage(rangeData)}
              pendingCount={sample ? 0 : (rangeData?.summary.pnl_pending_count ?? 0)}
              loading={rangeLoading}
            />
          )}
          <div className="grid gap-3 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
            <div className="min-w-0 space-y-3">
            <PnlCalendar
              month={month}
              days={monthData?.days ?? []}
              summary={monthData?.summary ?? null}
              tradeCoverage={sample ? undefined : demoTradeCoverage(monthData)}
              loading={!sample && calendar.loading}
              error={!sample && calendar.error}
              onPrev={() => setMonth((current) => shiftMonth(current, -1))}
              onNext={() => setMonth((current) => shiftMonth(current, 1))}
              onToday={() => setMonth(thisMonth)}
              onRetry={retry}
              todayIso={todayIso}
            />
            {openPositions}
            </div>
            {rangeBlocked ? null : (
            <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-1">
              <ScoreRadar
                overall={rangeData?.score.overall ?? null}
                components={rangeData?.score.components ?? []}
                confidence={rangeData?.confidence ?? null}
                loading={rangeLoading}
              />
              <CumulativePnlChart
                points={rangeData?.cumulative ?? []}
                tradeCoverage={sample ? undefined : demoTradeCoverage(rangeData)}
                maxDrawdown={rangeData?.risk.max_drawdown ?? null}
                loading={rangeLoading}
              />
            </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}

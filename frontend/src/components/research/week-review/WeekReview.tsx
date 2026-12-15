"use client";

import { useCallback, useMemo, useState } from "react";

import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { useAsyncData } from "@/hooks/useAsyncData";
import { useGuestSandbox } from "@/hooks/useGuestSandbox";
import { researchWeekReviewApi } from "@/lib/api/research-week-review";
import { currentWeekStart, mondayOf, shiftWeek, weekLabel, weekSummaryLine } from "@/lib/research-week-review";

import { ChartsAttribution } from "../day-review/CandleChart";
import { TradeList } from "./TradeList";
import { TradePanel } from "./TradePanel";
import { WeekNotes } from "./WeekNotes";
import { WeekSummary } from "./WeekSummary";

/** Research -> Week review: every demo trade of one Monday-to-Sunday UTC week, a chart for each,
 * where each could have been better, a summary and the owner's conclusions. */
export function WeekReview({ initialWeek }: { initialWeek?: string }) {
  const thisWeek = currentWeekStart();
  const [week, setWeek] = useState(initialWeek ? mondayOf(initialWeek) : thisWeek);
  const [includeHand, setIncludeHand] = useState(false);
  const [openKey, setOpenKey] = useState<string | null>(null);
  const { isGuest } = useGuestSandbox();
  const loader = useCallback(() => researchWeekReviewApi.get(week, includeHand), [week, includeHand]);
  const { data, loading, error, reload } = useAsyncData(loader, [loader]);

  const shown = data?.sample ? data.week_start : week;
  const open = useMemo(() => data?.trades.find((t) => t.key === openKey) ?? null, [data, openKey]);
  const go = (next: string) => {
    setWeek(next);
    setOpenKey(null);
  };
  const readOnly = isGuest || Boolean(data?.sample);

  return (
    <div className="space-y-4" data-testid="week-review">
      <Card>
        <CardContent className="space-y-3 pt-4">
          <div className="flex flex-wrap items-center gap-2">
            <Button type="button" size="sm" variant="outline" onClick={() => go(shiftWeek(week, -1))} aria-label="Previous week" disabled={Boolean(data?.sample)}>
              Previous week
            </Button>
            <span className="min-w-[10rem] text-center font-medium" data-testid="week-label">{weekLabel(shown)}</span>
            <Button type="button" size="sm" variant="outline" onClick={() => go(shiftWeek(week, 1))} aria-label="Next week" disabled={week >= thisWeek || Boolean(data?.sample)}>
              Next week
            </Button>
            {week !== thisWeek && !data?.sample ? (
              <Button type="button" size="sm" variant="ghost" onClick={() => go(thisWeek)}>This week</Button>
            ) : null}
            {data?.sample ? <Badge variant="demo">Sample week with made-up data</Badge> : null}
          </div>
          <label className="flex items-center gap-2 text-[length:var(--text-body)]">
            <input type="checkbox" checked={includeHand} onChange={(e) => setIncludeHand(e.target.checked)} className="h-4 w-4" />
            Include hand-placed demo trades
          </label>
          <p className="text-[length:var(--text-caption)] text-text-muted">Monday to Sunday, UTC. Trades are placed in the week they were entered.</p>
          {data?.available && data.summary ? (
            <p className="text-[length:var(--text-body)] font-medium" data-testid="week-summary-line">{weekSummaryLine(data)}</p>
          ) : null}
        </CardContent>
      </Card>

      {loading && !data ? <LoadingState label="Loading the week…" /> : null}
      {error ? <ErrorState message={error} onRetry={() => void reload()} /> : null}
      {data && !data.available ? (
        <EmptyState title="No bot trades to review here" description="The week review reads the bot's demo trades from the Journal." />
      ) : null}
      {data?.available && data.trades.length === 0 ? (
        <EmptyState title="No trades this week" description={includeHand ? "Neither the bot nor you took a demo trade this week." : "The bot took no demo trade this week."} />
      ) : null}
      {data?.available && data.truncated ? (
        <p className="rounded-control border border-warning-border bg-warning-muted px-3 py-2 text-[length:var(--text-body)]" role="status">
          This week has more trades than the page reads; only the first {data.trades.length} are shown.
        </p>
      ) : null}
      {data?.available && data.candle_limit_skipped > 0 ? (
        <p className="rounded-control border border-warning-border bg-warning-muted px-3 py-2 text-[length:var(--text-body)]" role="status">
          {data.candle_limit_skipped} {data.candle_limit_skipped === 1 ? "trade has" : "trades have"} no &quot;where it could have been better&quot; numbers: reading all their candles would use too much of the shared market-data budget.
        </p>
      ) : null}

      {data?.available && data.trades.length > 0 ? <TradeList trades={data.trades} onOpen={setOpenKey} /> : null}
      {data?.available && data.summary && data.trades.length > 0 ? <WeekSummary summary={data.summary} afterCandles={data.after_exit_candles} /> : null}
      {data ? <WeekNotes key={`${shown}:${data.sample}`} weekStart={shown} note={data.note} readOnly={readOnly} /> : null}

      {data?.available && data.trades.length > 0 ? (
        <div className="space-y-1 text-[length:var(--text-caption)] text-text-muted">
          <p>
            &quot;Where it could have been better&quot; is worked out from Binance USD-M 5-minute candles, in R (1 R is
            the distance from entry to stop), with the same rules as Day review: the stop is checked before the
            take-profits inside a candle. Fees and funding are not included. Take-profits are checked for the next{" "}
            {data.after_exit_candles} candles of the trade&apos;s own timeframe after the exit. A trade counts as in profit
            from 0.1 R in its favour. Prices differ slightly from BloFin&apos;s.
          </p>
          <p>Charts and numbers are not saved; they are worked out again from the Journal and public candles each time.</p>
          <ChartsAttribution />
        </div>
      ) : null}

      <TradePanel trade={open} afterCandles={data?.after_exit_candles ?? 48} onClose={() => setOpenKey(null)} />
    </div>
  );
}

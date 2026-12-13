"use client";

import { useCallback, useMemo, useState } from "react";

import { ErrorState, LoadingState } from "@/components/states";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { useAsyncData } from "@/hooks/useAsyncData";
import { type ChartTimeframe, type DayReviewSetup, researchDayReviewApi } from "@/lib/api/research-day-review";
import {
  dayWindow,
  FAMILY_LABEL,
  OUTCOME_LABEL,
  OUTCOME_TOKEN,
  setupResult,
  setupTime,
  setupTitle,
  snapTime,
  TIMEFRAMES,
} from "@/lib/research-day-review";
import { cn } from "@/lib/utils";

import { CandleChart, type ChartMarker } from "./CandleChart";

export const TIMEFRAME_OPTIONS = TIMEFRAMES.map((value) => ({ value, label: value === "1d" ? "1D" : value }));

const DOT: Record<DayReviewSetup["outcome"], string> = {
  traded: "bg-success",
  turned_down: "bg-highlight",
  never_confirmed: "bg-text-muted",
};

export function OutcomeDot({ outcome }: { outcome: DayReviewSetup["outcome"] }) {
  return <span aria-hidden className={cn("inline-block h-2.5 w-2.5 shrink-0 rounded-full", DOT[outcome])} />;
}

export function useCandles(symbol: string, timeframe: ChartTimeframe, window: { start: string; end: string }) {
  const loader = useCallback(
    () => researchDayReviewApi.candles(symbol, timeframe, window.start, window.end),
    [symbol, timeframe, window.start, window.end],
  );
  return useAsyncData(loader, [loader]);
}

/** One coin's day: candles with every setup as a marker coloured by outcome, and the list. */
export function CoinDayChart({
  symbol,
  day,
  setups,
  onOpen,
}: {
  symbol: string;
  day: string;
  setups: readonly DayReviewSetup[];
  onOpen: (key: string) => void;
}) {
  const [timeframe, setTimeframe] = useState<ChartTimeframe>("15m");
  const window = useMemo(() => dayWindow(day, timeframe), [day, timeframe]);
  const { data, loading, error, reload } = useCandles(symbol, timeframe, window);
  const markers = useMemo<ChartMarker[]>(
    () =>
      setups.map((s) => ({
        id: s.key,
        time: snapTime(setupTime(s), timeframe),
        position: s.direction === "short" ? "aboveBar" : "belowBar",
        shape: s.direction === "short" ? "arrowDown" : "arrowUp",
        colorToken: OUTCOME_TOKEN[s.outcome],
        text: FAMILY_LABEL[s.family].slice(0, 1),
      })),
    [setups, timeframe],
  );

  return (
    <Card data-testid={`coin-day-${symbol}`}>
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
        <CardTitle className="text-section">{symbol}</CardTitle>
        <SegmentedControl
          aria-label={`${symbol} chart timeframe`}
          value={timeframe}
          onChange={setTimeframe}
          options={TIMEFRAME_OPTIONS}
        />
      </CardHeader>
      <CardContent className="space-y-3">
        {loading && !data ? <LoadingState label="Loading candles…" /> : null}
        {error ? <ErrorState message={error} onRetry={() => void reload()} /> : null}
        {data ? (
          <CandleChart
            candles={data.candles}
            markers={markers}
            onMarkerClick={onOpen}
            ariaLabel={`${symbol} ${timeframe} candles with ${setups.length} setups`}
          />
        ) : null}
        <ul className="divide-y divide-border-subtle" aria-label={`${symbol} setups`}>
          {setups.map((s) => (
            <li key={s.key}>
              <button
                type="button"
                onClick={() => onOpen(s.key)}
                className="flex w-full min-h-11 items-center gap-2 py-2 text-left text-[length:var(--text-body)] hover:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
              >
                <OutcomeDot outcome={s.outcome} />
                <span className="min-w-0 flex-1 truncate">{setupTitle(s)}</span>
                <span className="hidden text-text-muted sm:inline">{OUTCOME_LABEL[s.outcome]}</span>
                <span className="font-data text-text-secondary">{setupResult(s).value == null ? "–" : setupResult(s).text.split(" (")[0]}</span>
              </button>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

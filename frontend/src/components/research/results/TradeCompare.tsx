"use client";

import { X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { CandleChart, ChartsAttribution } from "@/components/research/day-review/CandleChart";
import { TIMEFRAME_OPTIONS, useCandles } from "@/components/research/day-review/CoinDayChart";
import { ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { SegmentedControl } from "@/components/ui/segmented-control";
import type { ChartTimeframe, DayReviewCandle } from "@/lib/api/research-day-review";
import { formatPrice } from "@/lib/format";
import {
  defaultTimeframe,
  fillLabels,
  formatTradeR,
  formatUtc,
  type RunTrade,
  type RunTradeSide,
  sideLines,
  sideMarkers,
  skipReasonText,
  tradeTitle,
  tradeWindow,
  type TradeWindow,
} from "@/lib/research-lab/run-detail";
import { cn } from "@/lib/utils";

export const SAMPLE_CHART_NOTE = "Sample data: made-up prices and trades, to show how a comparison works.";

export const GUEST_CHART_NOTE =
  "Charts are off in the demo: they need real market candles. The levels and results below are from the lab run.";

type Candles = { loading: boolean; error: string | null; candles: readonly DayReviewCandle[] | null; reload: () => void };

function rTone(value: number): string | undefined {
  return value > 0.005 ? "text-success" : value < -0.005 ? "text-badge-danger" : undefined;
}

function price(value: number): string {
  return formatPrice(value, { maximumFractionDigits: 6 });
}

/** One version of the trade: chart (when candles are given), R, levels and exits. */
function VersionPanel({
  title,
  testId,
  trade,
  side,
  timeframe,
  window,
  candles,
}: {
  title: string;
  testId: string;
  trade: RunTrade;
  side: RunTradeSide;
  timeframe: ChartTimeframe;
  window: TradeWindow;
  /** null = no chart (guest demo). */
  candles: Candles | null;
}) {
  const lines = useMemo(() => sideLines(trade, side), [trade, side]);
  const markers = useMemo(
    () => sideMarkers(trade, side, timeframe, window.endSeconds),
    [trade, side, timeframe, window.endSeconds],
  );
  const labels = fillLabels(side);
  return (
    <section className="min-w-0 space-y-3" aria-label={title} data-testid={testId}>
      <div className="flex items-baseline justify-between gap-3">
        <h4 className="text-sm font-medium text-text-primary">{title}</h4>
        <span className={cn("font-data text-section", rTone(side.r))} data-testid={`${testId}-r`}>
          {formatTradeR(side.r)}
        </span>
      </div>
      {!side.taken ? (
        <p className="rounded-control border border-warning-border bg-warning-muted px-3 py-2 text-caption" data-testid={`${testId}-skipped`}>
          Not taken: {skipReasonText(side.reason)}. A skipped trade counts 0R.
        </p>
      ) : null}
      {candles ? (
        <>
          {candles.loading && !candles.candles ? <LoadingState label="Loading candles…" /> : null}
          {candles.error ? <ErrorState message={candles.error} onRetry={candles.reload} /> : null}
          {candles.candles ? (
            <CandleChart
              candles={candles.candles}
              markers={markers}
              priceLines={lines}
              height={300}
              fitPriceLines
              ariaLabel={`${trade.symbol} ${timeframe} candles, ${title.toLowerCase()}: ${formatTradeR(side.r)}`}
            />
          ) : null}
        </>
      ) : null}
      <dl className="grid grid-cols-2 gap-x-3 gap-y-2 text-caption sm:grid-cols-3">
        {lines.map((line) => (
          <div key={line.title}>
            <dt className="text-text-muted">{line.title === "Stop" ? "Stop (initial)" : line.title}</dt>
            <dd className="font-data text-text-primary">{price(line.price)}</dd>
          </div>
        ))}
      </dl>
      {side.taken ? (
        <ul className="space-y-1 text-caption" aria-label={`${title} exits`}>
          {side.fills.map(([time, fraction, at], index) => (
            <li key={index} className="flex flex-wrap justify-between gap-x-3">
              <span className="text-text-primary">
                {labels[index]} · {Math.round(fraction * 100)}% at <span className="font-data">{price(at)}</span>
              </span>
              <span className="text-text-muted">{formatUtc(time)}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}

function WithCandles({
  trade,
  timeframe,
  window,
  sampleCandles,
  children,
}: {
  trade: RunTrade;
  timeframe: ChartTimeframe;
  window: TradeWindow;
  sampleCandles: boolean;
  children: (candles: Candles | null) => React.ReactNode;
}) {
  const { data, loading, error, reload } = useCandles(trade.symbol, timeframe, window);
  // The route answers a demo workspace with made-up sample candles; never draw real levels on
  // them. Only the demo's sample run (made-up levels on those same candles) is drawn on them.
  if (data?.sample && !sampleCandles) return <>{children(null)}</>;
  // And the sample run's made-up levels are drawn only on made-up candles, never on real ones.
  if (sampleCandles && data && !data.sample) return <>{children(null)}</>;
  return <>{children({ loading, error, candles: data?.candles ?? null, reload: () => void reload() })}</>;
}

/**
 * One trade, two versions: the current rules (left) and the candidate (right; stacked on a
 * phone). Both share one candle window and one timeframe control, so they stay comparable.
 */
export function TradeCompare({
  trade,
  candidateTitle,
  readOnly,
  sampleCandles = false,
  onClose,
}: {
  trade: RunTrade;
  candidateTitle: string;
  /** Guest demo: no candle read, no chart. */
  readOnly: boolean;
  /** The demo's sample run: its made-up levels are drawn on the made-up sample candles. */
  sampleCandles?: boolean;
  onClose: () => void;
}) {
  const [timeframe, setTimeframe] = useState<ChartTimeframe>(() => defaultTimeframe(trade));
  const window = useMemo(() => tradeWindow(trade, timeframe), [trade, timeframe]);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    root.current?.scrollIntoView?.({ behavior: "smooth", block: "start" });
  }, [trade.id]);

  const panels = (candles: Candles | null) => (
    <>
      {candles === null ? (
        <p className="rounded-control border border-border-subtle bg-surface-2 px-3 py-2 text-caption text-text-secondary" data-testid="trade-compare-guest-note">
          {GUEST_CHART_NOTE}
        </p>
      ) : null}
      {sampleCandles ? (
        <p className="rounded-control border border-border-subtle bg-surface-2 px-3 py-2 text-caption text-text-secondary" data-testid="trade-compare-sample-note">
          {SAMPLE_CHART_NOTE}
        </p>
      ) : null}
      <div className="grid gap-6 md:grid-cols-2" data-testid="trade-compare-panels">
        <VersionPanel title="Current rules" testId="trade-version-base" trade={trade} side={trade.base} timeframe={timeframe} window={window} candles={candles} />
        <VersionPanel title={`Candidate: ${candidateTitle}`} testId="trade-version-cand" trade={trade} side={trade.cand} timeframe={timeframe} window={window} candles={candles} />
      </div>
      {candles !== null && window.clipped ? (
        <p className="text-caption text-text-muted" data-testid="trade-compare-clipped">
          This trade runs past the end of the {timeframe} chart. Pick a longer timeframe to see every exit.
        </p>
      ) : null}
      {candles !== null ? <ChartsAttribution /> : null}
    </>
  );

  return (
    <div ref={root} className="scroll-mt-4">
    <Card data-testid="trade-compare">
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <CardTitle className="text-section">{tradeTitle(trade)}</CardTitle>
          <p className="text-caption text-text-muted">
            Entered {formatUtc(trade.entryTime)} · change{" "}
            <span className={cn("font-data", rTone(trade.delta))}>{formatTradeR(trade.delta)}</span>
          </p>
        </div>
        <div className="flex items-center gap-2">
          {readOnly ? null : (
            <SegmentedControl aria-label="Trade chart timeframe" value={timeframe} onChange={setTimeframe} options={TIMEFRAME_OPTIONS} />
          )}
          <Button type="button" variant="ghost" size="sm" onClick={onClose} aria-label="Close the trade comparison">
            <X className="h-4 w-4" aria-hidden="true" />
          </Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        {readOnly ? (
          panels(null)
        ) : (
          <WithCandles trade={trade} timeframe={timeframe} window={window} sampleCandles={sampleCandles}>
            {panels}
          </WithCandles>
        )}
      </CardContent>
    </Card>
    </div>
  );
}

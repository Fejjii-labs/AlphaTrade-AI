"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { ErrorState, LoadingState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Sheet } from "@/components/ui/sheet";
import type { ChartTimeframe } from "@/lib/api/research-day-review";
import type { WeekTrade } from "@/lib/api/research-week-review";
import { initialTradeWindow, visibleRangeText } from "@/lib/chart-window";
import {
  coinName,
  exitText,
  formatPnl,
  formatR,
  priceText,
  timeText,
  tradeMarkers,
  tradePriceLines,
  tradeWindowInput,
  whatIfLines,
} from "@/lib/research-week-review";
import { cn } from "@/lib/utils";

import { CandleChart, ChartsAttribution } from "../day-review/CandleChart";
import { TIMEFRAME_OPTIONS } from "../day-review/CoinDayChart";
import { usePagedCandles } from "../day-review/usePagedCandles";

function useWide(): boolean {
  const [wide, setWide] = useState(true);
  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const query = window.matchMedia("(min-width: 768px)");
    const update = () => setWide(query.matches);
    update();
    query.addEventListener?.("change", update);
    return () => query.removeEventListener?.("change", update);
  }, []);
  return wide;
}

/** One trade's chart (whole trade plus context, zoom and pan, older / newer candles load at the
 * edges), its numbers and the "where would it have been better" lines. A side panel on desktop,
 * a bottom sheet on a phone. */
export function TradePanel({ trade, afterCandles, onClose }: { trade: WeekTrade | null; afterCandles: number; onClose: () => void }) {
  const wide = useWide();
  return (
    <Sheet
      open={trade !== null}
      onClose={onClose}
      side={wide ? "right" : "bottom"}
      title={trade ? `${coinName(trade.symbol)} ${trade.direction} · ${trade.strategy}` : "Trade"}
      description={trade ? `${timeText(trade.entry_time)} UTC · ${trade.timeframe}` : undefined}
      className={cn(wide && "max-w-2xl")}
    >
      {trade ? <PanelBody key={trade.key} trade={trade} afterCandles={afterCandles} /> : null}
    </Sheet>
  );
}

function PanelBody({ trade, afterCandles }: { trade: WeekTrade; afterCandles: number }) {
  const nowMs = useRef(Date.now()).current;
  const [picked, setPicked] = useState<ChartTimeframe | undefined>(undefined);
  const first = useMemo(
    () => initialTradeWindow(tradeWindowInput(trade, afterCandles, nowMs), picked),
    [trade, afterCandles, nowMs, picked],
  );
  const timeframe = first.timeframe;
  const { data, loading, loadingMore, error, reload, loadMore } = usePagedCandles(trade.symbol, timeframe, first);
  const [range, setRange] = useState<{ from: number; to: number } | null>(null);
  const lines = useMemo(() => tradePriceLines(trade), [trade]);
  const markers = useMemo(() => tradeMarkers(trade, timeframe), [trade, timeframe]);
  const facts = whatIfLines(trade, afterCandles);

  return (
    <div className="space-y-4" data-testid="trade-panel">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant={trade.direction === "long" ? "success" : "warning"}>{trade.direction === "long" ? "Long" : "Short"}</Badge>
        <Badge variant="muted">{trade.kind === "bot" ? "Bot trade" : "Hand-placed"}</Badge>
        <SegmentedControl
          aria-label="Trade chart timeframe"
          value={timeframe}
          onChange={setPicked}
          options={TIMEFRAME_OPTIONS}
          className="ml-auto"
        />
      </div>
      {loading && !data ? <LoadingState label="Loading candles…" /> : null}
      {error ? <ErrorState message={error} onRetry={() => void reload()} /> : null}
      {data ? (
        <CandleChart
          candles={data}
          markers={markers}
          priceLines={lines}
          fitPriceLines
          height={320}
          viewKey={`${trade.key}:${timeframe}`}
          onNeedMore={(edge) => void loadMore(edge)}
          onVisibleRange={(from, to) => setRange({ from, to })}
          ariaLabel={`${trade.symbol} ${timeframe} chart of this trade`}
        />
      ) : null}
      <p className="text-[length:var(--text-caption)] text-text-muted" data-testid="chart-range">
        {range ? visibleRangeText(range.from, range.to, timeframe) : `${timeframe} candles`}
        {loadingMore ? " · loading more…" : ""}
      </p>
      {first.note ? <p className="text-[length:var(--text-caption)] text-text-muted" data-testid="chart-note">{first.note}</p> : null}
      <p className="text-[length:var(--text-caption)] text-text-muted">Pinch or scroll to zoom, drag to move. Older and newer candles load at the edges, up to now.</p>
      <ChartsAttribution />
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        <Fact label="Result">
          <span className={cn((trade.r ?? 0) > 0 && "text-success", (trade.r ?? 0) < 0 && "text-badge-danger")}>
            {trade.status === "open" ? "Open" : `${formatR(trade.r)} · ${formatPnl(trade.net_pnl)}`}
          </span>
        </Fact>
        {lines.map((l) => (
          <Fact key={l.title} label={l.title}>{priceText(String(l.price))}</Fact>
        ))}
        <Fact label="Exit">
          {trade.status === "open" ? "Still open" : `${priceText(trade.exit_price)} · ${exitText(trade)}`}
        </Fact>
      </dl>
      {facts.length ? (
        <section aria-label="Where it could have been better" className="space-y-2" data-testid="what-if">
          <h3 className="text-[length:var(--text-label)] font-semibold">Where it could have been better</h3>
          <dl className="space-y-2">
            {facts.map((f) => (
              <div key={f.label} className="rounded-control border border-border-subtle bg-surface-1 px-3 py-2">
                <dt className="text-[length:var(--text-caption)] text-text-muted">{f.label}</dt>
                <dd className="text-[length:var(--text-body)]">{f.text}</dd>
              </div>
            ))}
          </dl>
          <p className="text-[length:var(--text-caption)] text-text-muted">
            Worked out from 5-minute candles in R (1 R is the distance from entry to stop). Fees and funding are not
            included. The look-ahead after the exit is {afterCandles} candles of the trade&apos;s own timeframe.
          </p>
        </section>
      ) : null}
    </div>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-[length:var(--text-caption)] text-text-muted">{label}</dt>
      <dd className="font-data text-text-primary">{children}</dd>
    </div>
  );
}

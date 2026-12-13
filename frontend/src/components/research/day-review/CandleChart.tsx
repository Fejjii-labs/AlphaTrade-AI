"use client";

import { useEffect, useRef, useState } from "react";
import {
  type AutoscaleInfo,
  CandlestickSeries,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  LineStyle,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";

import type { DayReviewCandle } from "@/lib/api/research-day-review";
import { cn } from "@/lib/utils";

export type ChartMarker = {
  id: string;
  time: number;
  position: "aboveBar" | "belowBar" | "inBar";
  shape: "arrowUp" | "arrowDown" | "circle" | "square";
  /** Theme token, e.g. ``--color-success``. */
  colorToken: string;
  text?: string;
};

export type ChartPriceLine = { price: number; title: string; colorToken: string; dashed?: boolean };

const NO_MARKERS: readonly ChartMarker[] = [];
const NO_LINES: readonly ChartPriceLine[] = [];

type Handles = {
  chart: IChartApi;
  series: ISeriesApi<"Candlestick">;
  markers: ISeriesMarkersPluginApi<Time>;
  lines: IPriceLine[];
};

const FALLBACK: Record<string, string> = {
  "--color-text-muted": "#7d8ba0",
  "--color-border-subtle": "#e5e7eb",
  "--color-positive": "#10b981",
  "--color-negative": "#ef4444",
};

function token(name: string): string {
  if (typeof window === "undefined") return FALLBACK[name] ?? "#888";
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value || FALLBACK[name] || "#888";
}

function themeOptions() {
  return {
    layout: {
      background: { color: "transparent" },
      textColor: token("--color-text-muted"),
      attributionLogo: false,
      fontFamily: "inherit",
    },
    grid: {
      vertLines: { color: token("--color-border-subtle") },
      horzLines: { color: token("--color-border-subtle") },
    },
    rightPriceScale: { borderColor: token("--color-border-subtle") },
    timeScale: { borderColor: token("--color-border-subtle"), timeVisible: true, secondsVisible: false },
  };
}

function seriesColors() {
  const up = token("--color-positive");
  const down = token("--color-negative");
  return { upColor: up, downColor: down, wickUpColor: up, wickDownColor: down, borderVisible: false };
}

/**
 * Decimals for the price scale, crosshair and price-line labels: 2 for coins priced at $10 or
 * more, six significant figures for cheaper ones (the default of 2 shows XRP 1.69587 as 1.70).
 */
export function pricePrecision(candles: readonly Pick<DayReviewCandle, "low">[]): number {
  const low = Math.min(...candles.map((c) => c.low).filter((v) => v > 0));
  if (!Number.isFinite(low) || low >= 10) return 2;
  // Six significant figures, as the lab and the sample data round prices: 1.69587, 0.523411.
  return Math.min(8, 5 - Math.floor(Math.log10(low)));
}

/**
 * Candlestick chart (TradingView Lightweight Charts, Apache-2.0) in theme colours, sized to its
 * container. Markers and labelled price lines are redrawn when props change; a theme switch
 * recolours the chart. The library loads in the browser only.
 */
/** Bars from an edge of the loaded candles at which the reader counts as "at the edge". */
export const EDGE_BARS = 10;
const EDGE_DEBOUNCE_MS = 200;

/**
 * Which edge of ``length`` loaded candles the visible logical range has reached, if any.
 * Both edges (everything visible) count as the left one first.
 */
export function reachedEdge(range: { from: number; to: number }, length: number): "left" | "right" | null {
  if (length === 0) return null;
  if (range.from < EDGE_BARS) return "left";
  if (range.to > length - 1 - EDGE_BARS) return "right";
  return null;
}

export function CandleChart({
  candles,
  markers = NO_MARKERS,
  priceLines = NO_LINES,
  height = 280,
  fitPriceLines = false,
  onMarkerClick,
  onNeedMore,
  onVisibleRange,
  viewKey,
  ariaLabel,
  className,
}: {
  candles: readonly DayReviewCandle[];
  markers?: readonly ChartMarker[];
  priceLines?: readonly ChartPriceLine[];
  height?: number;
  /** Keep every price line inside the price scale (default: the scale fits the candles only). */
  fitPriceLines?: boolean;
  onMarkerClick?: (id: string) => void;
  /** The reader panned or zoomed to an edge of the loaded candles: load the next page. Only
   * fires after the reader moved the chart (never for the first fit), debounced. */
  onNeedMore?: (edge: "left" | "right") => void;
  /** The time range on screen (epoch seconds), after each pan, zoom or data change. */
  onVisibleRange?: (fromSec: number, toSec: number) => void;
  /** Same key: new candles keep the view (prepending older ones does not jump). New key: fit. */
  viewKey?: string;
  ariaLabel: string;
  className?: string;
}) {
  const container = useRef<HTMLDivElement>(null);
  const handles = useRef<Handles | null>(null);
  const clickRef = useRef(onMarkerClick);
  const markersRef = useRef(markers);
  const linesRef = useRef(priceLines);
  const fitRef = useRef(fitPriceLines);
  fitRef.current = fitPriceLines;
  const [ready, setReady] = useState(false);
  const needMoreRef = useRef(onNeedMore);
  const visibleRef = useRef(onVisibleRange);
  const candlesRef = useRef(candles);
  const movedRef = useRef(false);
  const lastKeyRef = useRef<string | undefined>(undefined);
  const hadDataRef = useRef(false);
  needMoreRef.current = onNeedMore;
  visibleRef.current = onVisibleRange;
  candlesRef.current = candles;
  clickRef.current = onMarkerClick;
  markersRef.current = markers;
  linesRef.current = priceLines;

  useEffect(() => {
    const node = container.current;
    if (!node) return;
    const chart = createChart(node, { autoSize: true, ...themeOptions() });
    const series = chart.addSeries(CandlestickSeries, seriesColors());
    series.applyOptions({
      autoscaleInfoProvider: (original: () => AutoscaleInfo | null) => {
        const info = original();
        if (!fitRef.current || !info?.priceRange || linesRef.current.length === 0) return info;
        const prices = linesRef.current.map((line) => line.price);
        return {
          ...info,
          priceRange: {
            minValue: Math.min(info.priceRange.minValue, ...prices),
            maxValue: Math.max(info.priceRange.maxValue, ...prices),
          },
        };
      },
    });
    const plugin = createSeriesMarkers(series, []);
    chart.subscribeClick((param) => {
      const handler = clickRef.current;
      if (!handler) return;
      if (typeof param.hoveredObjectId === "string") {
        handler(param.hoveredObjectId);
        return;
      }
      const hit = markersRef.current.find((m) => m.time === param.time);
      if (hit) handler(hit.id);
    });
    handles.current = { chart, series, markers: plugin, lines: [] };
    let timer: ReturnType<typeof setTimeout> | undefined;
    const markMoved = () => {
      movedRef.current = true;
    };
    for (const name of ["pointerdown", "wheel", "touchstart", "keydown"]) node.addEventListener(name, markMoved, { passive: true });
    chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      const shown = chart.timeScale().getVisibleRange();
      if (shown) visibleRef.current?.(Number(shown.from), Number(shown.to));
      if (!range || !movedRef.current || !needMoreRef.current) return;
      const edge = reachedEdge(range, candlesRef.current.length);
      if (!edge) return;
      clearTimeout(timer);
      timer = setTimeout(() => needMoreRef.current?.(edge), EDGE_DEBOUNCE_MS);
    });
    const observer = new MutationObserver(() => {
      chart.applyOptions(themeOptions());
      series.applyOptions(seriesColors());
      drawOverlays(); // markers and lines in the new colours
    });
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "class"] });
    setReady(true);
    return () => {
      clearTimeout(timer);
      for (const name of ["pointerdown", "wheel", "touchstart", "keydown"]) node.removeEventListener(name, markMoved);
      observer.disconnect();
      chart.remove();
      handles.current = null;
    };
  }, []);

  function drawOverlays() {
    const h = handles.current;
    if (!h) return;
    for (const line of h.lines) h.series.removePriceLine(line);
    h.lines = linesRef.current.map((line) =>
      h.series.createPriceLine({
        price: line.price,
        title: line.title,
        color: token(line.colorToken),
        lineWidth: 1,
        lineStyle: line.dashed ? LineStyle.Dashed : LineStyle.Solid,
        axisLabelVisible: true,
      }),
    );
    const sorted: SeriesMarker<Time>[] = [...markersRef.current]
      .sort((a, b) => a.time - b.time)
      .map((m) => ({
        id: m.id,
        time: m.time as UTCTimestamp,
        position: m.position,
        shape: m.shape,
        color: token(m.colorToken),
        text: m.text,
      }));
    h.markers.setMarkers(sorted);
  }

  useEffect(() => {
    const h = handles.current;
    if (!ready || !h) return;
    const precision = pricePrecision(candles);
    h.series.applyOptions({ priceFormat: { type: "price", precision, minMove: 10 ** -precision } });
    const scale = h.chart.timeScale();
    // Same series and view key: keep the reader's place by time, so older candles added on the
    // left do not shift the view. A new key (coin, timeframe, trade) fits the whole window.
    const keep = hadDataRef.current && lastKeyRef.current === viewKey ? scale.getVisibleRange() : null;
    h.series.setData(
      candles.map((c) => ({ time: c.time as UTCTimestamp, open: c.open, high: c.high, low: c.low, close: c.close })),
    );
    if (keep) {
      try {
        scale.setVisibleRange(keep);
      } catch {
        scale.fitContent();
      }
    } else {
      movedRef.current = false;
      scale.fitContent();
    }
    lastKeyRef.current = viewKey;
    hadDataRef.current = candles.length > 0;
  }, [ready, candles, viewKey]);

  useEffect(() => {
    if (ready) drawOverlays();
  }, [ready, markers, priceLines]);

  return (
    <div
      ref={container}
      role="img"
      aria-label={ariaLabel}
      data-testid="candle-chart"
      data-candles={candles.length}
      data-markers={markers.length}
      data-price-lines={priceLines.map((l) => l.title).join("|")}
      className={cn("w-full min-w-0", className)}
      style={{ height }}
    />
  );
}

/** The attribution the Lightweight Charts licence (Apache-2.0 NOTICE) asks for. */
export function ChartsAttribution() {
  return (
    <p className="text-[length:var(--text-caption)] text-text-muted">
      <a
        href="https://www.tradingview.com/"
        target="_blank"
        rel="noopener noreferrer"
        className="underline-offset-2 hover:underline"
      >
        Charts by TradingView
      </a>
    </p>
  );
}

import type { ChartTimeframe } from "@/lib/api/research-day-review";
import { coinLabel } from "@/lib/format";

/**
 * Per-run detail of the Results tab: `frontend/public/research-lab/runs/<file>`, written by
 * research/lab/export_web.py and fetched only when a run is opened. No candles: charts read
 * them from the owner candle route. Times are UTC seconds.
 */
export type RunBreakdownRow = { label: string; trades: number; diff: number; diffNetR: number; countChange: number };
export type RunFillKind = "target" | "stop" | "other";
/** [time, fraction of the position, price, kind] */
export type RunFill = [number, number, number, RunFillKind];

export type RunTradeSide =
  | { taken: true; r: number; targets: [number, number][]; fills: RunFill[]; exitTime: number }
  | { taken: false; r: number; reason: string | null };

export type RunTrade = {
  id: string;
  symbol: string;
  tf: string;
  family: string;
  direction: "long" | "short";
  period: string;
  entryTime: number;
  entry: number;
  stop: number;
  /** Candidate R minus current-rules R. */
  delta: number;
  base: RunTradeSide;
  cand: RunTradeSide;
};

export type RunTradeLists = {
  improvedTotal: number;
  worsenedTotal: number;
  improved: RunTrade[];
  worsened: RunTrade[];
};

export type RunDetailFile = {
  version: 1;
  fingerprint: string;
  set: string;
  slippageBps: number;
  trades: number;
  breakdowns: { coin: RunBreakdownRow[]; period: RunBreakdownRow[]; timeframe: RunBreakdownRow[] };
  lists: RunTradeLists | null;
};

const FILE_RE = /^[0-9a-f]{12}_[a-z]+\.json$/;

/**
 * Fetch one per-run file (static, same origin). Throws a plain-words error. `version` (the
 * run's timestamp) goes in the query, so a re-run that overwrote the file is never served from
 * a cached copy of the older run.
 */
export async function loadRunDetail(file: string, version?: string): Promise<RunDetailFile> {
  if (!FILE_RE.test(file)) throw new Error("This run has no detail file.");
  let response: Response;
  try {
    response = await fetch(`/research-lab/runs/${file}${version ? `?v=${encodeURIComponent(version)}` : ""}`);
  } catch {
    throw new Error("The detail of this run could not be loaded. Check your connection and retry.");
  }
  if (!response.ok) throw new Error("The detail of this run could not be loaded.");
  const data = (await response.json()) as RunDetailFile;
  if (data?.version !== 1 || !data.breakdowns) throw new Error("The detail of this run is in a format this page cannot read.");
  return data;
}

/**
 * The guest demo's sample run (backend/src/app/services/research_results_sample.py): made-up
 * trades on the same made-up candles the candle route serves a demo workspace, so its charts can
 * be drawn. Shown only in the demo; never mixed with real lab runs.
 */
export const SAMPLE_RUN_URL = "/research-lab/sample/sample-run.json";
/** Kept in step with SAMPLE_RUN_TITLE in research_results_sample.py; never a real run title. */
export const SAMPLE_RUN_TITLE = "Stop to break-even after TP1 (sample)";

export async function loadSampleRun(): Promise<RunDetailFile> {
  let response: Response;
  try {
    response = await fetch(SAMPLE_RUN_URL);
  } catch {
    throw new Error("The sample run could not be loaded. Check your connection and retry.");
  }
  if (!response.ok) throw new Error("The sample run could not be loaded.");
  let data: RunDetailFile;
  try {
    data = (await response.json()) as RunDetailFile;
  } catch {
    throw new Error("The sample run is in a format this page cannot read.");
  }
  if (data?.version !== 1 || data.set !== "sample" || !data.breakdowns) {
    throw new Error("The sample run is in a format this page cannot read.");
  }
  return data;
}

/** "+1.25R" / "-0.40R" / "0.00R": two decimals for single trades. */
export function formatTradeR(value: number): string {
  if (Math.abs(value) < 0.005) return "0.00R";
  return `${value > 0 ? "+" : "-"}${Math.abs(value).toFixed(2)}R`;
}

const FAMILY: Record<string, string> = { nested: "Nested", dline: "D-line", live: "Live demo" };

export function familyLabel(family: string): string {
  return FAMILY[family] ?? family;
}

/** "BTC long · Nested · 15m" */
export function tradeTitle(trade: RunTrade): string {
  return `${coinLabel(trade.symbol)} ${trade.direction} · ${familyLabel(trade.family)} · ${trade.tf}`;
}

export function formatUtc(seconds: number): string {
  return `${new Date(seconds * 1000).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "UTC",
  })} UTC`;
}

const SKIP_REASON: Record<string, string> = {
  skip_directions: "this direction is excluded",
  skip_symbols: "this coin is excluded",
  skip_families: "this strategy is excluded",
  skip_timeframes: "this timeframe is excluded",
  skip_stages: "this stage is excluded",
  filter_trend_4h: "against the 4h trend",
  filter_vol_pct: "volatility outside the allowed range",
  filter_hour: "hour of day excluded",
  filter_opposing_level: "a support or resistance level is too close",
  live_checks: "the changed targets fail the live pre-trade checks",
  bad_geometry: "the stop is on the wrong side of the entry",
};

export function skipReasonText(reason: string | null): string {
  if (!reason) return "not taken";
  return SKIP_REASON[reason] ?? reason.replace(/_/g, " ");
}

// ---------------------------------------------------------------- sorting

export type TradeSortKey = "change" | "base" | "cand" | "time" | "coin";
export type TradeSort = { key: TradeSortKey; descending: boolean };

/** Default: the biggest change first (by size, so it works for both lists). */
export const DEFAULT_SORT: TradeSort = { key: "change", descending: true };

export function sortTrades(trades: readonly RunTrade[], sort: TradeSort): RunTrade[] {
  const value = (t: RunTrade): number | string => {
    switch (sort.key) {
      case "change":
        return Math.abs(t.delta);
      case "base":
        return t.base.r;
      case "cand":
        return t.cand.r;
      case "time":
        return t.entryTime;
      case "coin":
        return coinLabel(t.symbol);
    }
  };
  const sign = sort.descending ? -1 : 1;
  return trades
    .map((trade, index) => ({ trade, index }))
    .sort((a, b) => {
      const x = value(a.trade);
      const y = value(b.trade);
      const order = typeof x === "string" || typeof y === "string" ? String(x).localeCompare(String(y)) : x - y;
      return order !== 0 ? sign * order : a.index - b.index;
    })
    .map((item) => item.trade);
}

// ---------------------------------------------------------------- chart window

export const CHART_TIMEFRAMES: readonly ChartTimeframe[] = ["15m", "30m", "1h", "4h"];
const TF_SECONDS: Record<ChartTimeframe, number> = { "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400 };
/** The candle route refuses more than 500 candles; stay under it. */
export const MAX_WINDOW_CANDLES = 480;
const BEFORE = 40;
const AFTER = 20;

/** The last exit of either version (the entry when neither was taken). */
export function tradeEnd(trade: RunTrade): number {
  return Math.max(trade.entryTime, trade.base.taken ? trade.base.exitTime : 0, trade.cand.taken ? trade.cand.exitTime : 0);
}

function candlesNeeded(trade: RunTrade, tf: ChartTimeframe): number {
  return Math.ceil((tradeEnd(trade) - trade.entryTime) / TF_SECONDS[tf]) + BEFORE + AFTER;
}

/** The trade's own timeframe when the whole trade fits on it, else the first one that fits. */
export function defaultTimeframe(trade: RunTrade): ChartTimeframe {
  const own = CHART_TIMEFRAMES.indexOf(trade.tf as ChartTimeframe);
  const from = own < 0 ? 0 : own;
  return CHART_TIMEFRAMES.slice(from).find((tf) => candlesNeeded(trade, tf) <= MAX_WINDOW_CANDLES) ?? "4h";
}

export type TradeWindow = { start: string; end: string; endSeconds: number; clipped: boolean };

/** One window for both versions: context before the entry, then to the last exit (bounded). */
export function tradeWindow(trade: RunTrade, tf: ChartTimeframe): TradeWindow {
  const step = TF_SECONDS[tf];
  const start = Math.floor(trade.entryTime / step) * step - BEFORE * step;
  const wanted = (Math.floor(tradeEnd(trade) / step) + 1 + AFTER) * step;
  const limit = start + MAX_WINDOW_CANDLES * step;
  const end = Math.min(wanted, limit);
  return {
    start: new Date(start * 1000).toISOString(),
    end: new Date(end * 1000).toISOString(),
    endSeconds: end,
    clipped: wanted > limit,
  };
}

export function snapSeconds(seconds: number, tf: ChartTimeframe): number {
  return seconds - (seconds % TF_SECONDS[tf]);
}

export type LevelLine = { price: number; title: string; colorToken: string; dashed?: boolean };
export type LevelMarker = {
  id: string;
  time: number;
  position: "aboveBar" | "belowBar";
  shape: "arrowUp" | "arrowDown" | "circle" | "square";
  colorToken: string;
  text: string;
};

/** Entry, the initial stop and this version's targets. */
export function sideLines(trade: RunTrade, side: RunTradeSide): LevelLine[] {
  const lines: LevelLine[] = [
    { price: trade.entry, title: "Entry", colorToken: "--color-text-muted" },
    { price: trade.stop, title: "Stop", colorToken: "--color-negative", dashed: true },
  ];
  if (side.taken) {
    side.targets.forEach(([price], index) =>
      lines.push({ price, title: `TP${index + 1}`, colorToken: "--color-positive", dashed: true }),
    );
  }
  return lines;
}

/** "TP1", "TP2", "Stop", "Exit": what each fill of one version was. */
export function fillLabels(side: RunTradeSide): string[] {
  if (!side.taken) return [];
  let target = 0;
  return side.fills.map(([, , , kind]) => (kind === "target" ? `TP${++target}` : kind === "stop" ? "Stop" : "Exit"));
}

/** The entry and every exit of one version, inside the window. */
export function sideMarkers(trade: RunTrade, side: RunTradeSide, tf: ChartTimeframe, endSeconds: number): LevelMarker[] {
  const long = trade.direction === "long";
  const markers: LevelMarker[] = [
    {
      id: "entry",
      time: snapSeconds(trade.entryTime, tf),
      position: long ? "belowBar" : "aboveBar",
      shape: long ? "arrowUp" : "arrowDown",
      colorToken: "--color-text-muted",
      text: side.taken ? "Entry" : "Signal",
    },
  ];
  if (!side.taken) return markers;
  const labels = fillLabels(side);
  side.fills.forEach(([time, , , kind], index) => {
    if (time >= endSeconds) return;
    markers.push({
      id: `fill-${index}`,
      time: snapSeconds(time, tf),
      position: long ? "aboveBar" : "belowBar",
      shape: kind === "target" ? "circle" : "square",
      colorToken: kind === "target" ? "--color-positive" : kind === "stop" ? "--color-negative" : "--color-text-muted",
      text: labels[index] ?? "Exit",
    });
  });
  return markers;
}

import type { ChartMarker, ChartPriceLine } from "@/components/research/day-review/CandleChart";
import type { WeekReview, WeekTrade, WeekWhatIf } from "@/lib/api/research-week-review";
import { snapTime } from "@/lib/research-day-review";
import type { ChartTimeframe } from "@/lib/api/research-day-review";

const DAY_MS = 86_400_000;

/** Monday (UTC) of the week that holds ``day`` (YYYY-MM-DD). */
export function mondayOf(day: string): string {
  const ms = Date.parse(`${day}T00:00:00Z`);
  const weekday = (new Date(ms).getUTCDay() + 6) % 7; // Monday = 0
  return new Date(ms - weekday * DAY_MS).toISOString().slice(0, 10);
}

export function shiftWeek(weekStart: string, weeks: number): string {
  return new Date(Date.parse(`${weekStart}T00:00:00Z`) + weeks * 7 * DAY_MS).toISOString().slice(0, 10);
}

export function currentWeekStart(now: Date = new Date()): string {
  return mondayOf(now.toISOString().slice(0, 10));
}

function shortDate(day: string): string {
  const d = new Date(`${day}T00:00:00Z`);
  return `${d.getUTCDate()} ${d.toLocaleString("en-GB", { month: "short", timeZone: "UTC" })}`;
}

/** "7 Dec – 13 Dec 2026 (Monday to Sunday, UTC)" */
export function weekLabel(weekStart: string): string {
  const end = shiftWeek(weekStart, 1);
  const last = new Date(Date.parse(`${end}T00:00:00Z`) - DAY_MS).toISOString().slice(0, 10);
  return `${shortDate(weekStart)} – ${shortDate(last)} ${last.slice(0, 4)}`;
}

export function formatR(value: number | null | undefined): string {
  if (value == null) return "–";
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return `${sign}${Math.abs(value).toFixed(2)} R`;
}

export function formatPnl(value: string | null | undefined): string {
  if (value == null) return "–";
  const n = Number(value);
  if (!Number.isFinite(n)) return "–";
  const sign = n > 0 ? "+" : n < 0 ? "−" : "";
  return `${sign}${Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function priceText(value: string | null | undefined): string {
  if (value == null) return "–";
  const n = Number(value);
  if (!Number.isFinite(n)) return "–";
  return n.toLocaleString("en-US", { maximumFractionDigits: Math.abs(n) >= 100 ? 2 : 6 });
}

/** "9 Dec 14:05" in UTC. */
export function timeText(iso: string | null | undefined): string {
  if (!iso) return "–";
  const d = new Date(iso);
  return `${d.getUTCDate()} ${d.toLocaleString("en-GB", { month: "short", timeZone: "UTC" })} ${d.toISOString().slice(11, 16)}`;
}

export function coinName(symbol: string): string {
  return symbol.replace(/(-?USDT|-?USDC)$/, "");
}

const EXIT_REASON: Record<string, string> = {
  stop_loss: "Stopped out",
  take_profit: "Take-profit",
  manual: "Closed by hand",
  runner_stop: "Trailing stop",
};

export function exitText(trade: WeekTrade): string {
  if (trade.status === "open") return "Still open";
  const reason = trade.exit_reason ? (EXIT_REASON[trade.exit_reason.toLowerCase()] ?? null) : null;
  return reason ?? "Closed";
}

export type WeekFilters = { includeHand: boolean };

/** Entry, stop and each planned take-profit as labelled lines. */
export function tradePriceLines(trade: WeekTrade): ChartPriceLine[] {
  const lines: ChartPriceLine[] = [{ price: Number(trade.entry_price), title: "Entry", colorToken: "--color-accent" }];
  if (trade.stop) lines.push({ price: Number(trade.stop), title: "Stop", colorToken: "--color-danger" });
  for (const t of trade.targets.slice(0, 3)) lines.push({ price: Number(t.price), title: t.label, colorToken: "--color-success", dashed: true });
  return lines;
}

const FILL_LABEL: Record<string, string> = { tp1: "TP1", tp2: "TP2", tp3: "TP3", stop: "Stop", runner_stop: "Trail" };

/** Entry, each recorded take-profit fill and the exit, on the candle of the chart's timeframe. */
export function tradeMarkers(trade: WeekTrade, tf: ChartTimeframe): ChartMarker[] {
  const long = trade.direction === "long";
  const out: ChartMarker[] = [
    {
      id: "entry",
      time: snapTime(trade.entry_time, tf),
      position: long ? "belowBar" : "aboveBar",
      shape: long ? "arrowUp" : "arrowDown",
      colorToken: "--color-accent",
      text: "Entry",
    },
  ];
  let stopFill = false;
  for (const [i, fill] of trade.fills.entries()) {
    const stop = fill.kind === "stop" || fill.kind === "runner_stop";
    stopFill ||= stop;
    out.push({
      id: `fill-${i}`,
      time: snapTime(fill.time, tf),
      position: long ? "aboveBar" : "belowBar",
      shape: stop ? "square" : "circle",
      colorToken: stop ? "--color-danger" : "--color-success",
      text: FILL_LABEL[fill.kind] ?? fill.kind,
    });
  }
  if (trade.exit_time && !stopFill) {
    out.push({
      id: "exit",
      time: snapTime(trade.exit_time, tf),
      position: long ? "aboveBar" : "belowBar",
      shape: "square",
      colorToken: (trade.r ?? 0) < 0 ? "--color-danger" : "--color-text-muted",
      text: "Exit",
    });
  }
  return out;
}

/** The whole trade as the chart window needs it. */
export function tradeWindowInput(trade: WeekTrade, afterCandles: number, nowMs: number) {
  return {
    entryMs: Date.parse(trade.entry_time),
    exitMs: trade.exit_time ? Date.parse(trade.exit_time) : null,
    tradeTimeframe: trade.timeframe,
    afterCandles,
    nowMs,
  };
}

const UNAVAILABLE: Record<string, string> = {
  no_stop: "No stop was recorded for this trade, so R cannot be worked out.",
  stop_not_beyond_entry: "The recorded stop is not beyond the entry price.",
  timeframe_not_supported: "This timeframe is too long for the after-exit window.",
  no_candles: "No candles were found for this trade.",
  candles_unavailable: "Candles could not be read right now. Reload to try again.",
  too_many_candles: "This week has too many trades to read all candles at once.",
};

export type WhatIfLine = { label: string; text: string };

/** The "where would it have been better" lines, in plain words. Fees are not included. */
export function whatIfLines(trade: WeekTrade, n: number): WhatIfLine[] {
  const w: WeekWhatIf | null = trade.what_if;
  if (!w) return [];
  if (w.status !== "ok") return [{ label: "Numbers", text: (w.reason && UNAVAILABLE[w.reason]) || "Not available for this trade." }];
  const lines: WhatIfLine[] = [
    { label: "Best move in your favour", text: `${formatR(w.mfe_r)} before the exit` },
    { label: "Worst move against it", text: `${formatR(w.mae_r)} before the first take-profit or the exit` },
  ];
  for (const t of w.targets) {
    const when =
      t.reached === "during"
        ? "reached during the trade"
        : t.reached === "after_exit"
          ? `reached after the exit (${timeText(t.reached_at)} UTC)`
          : trade.status === "open"
            ? "not reached yet"
            : `not reached in the next ${n} candles`;
    lines.push({ label: `${t.label} (${formatR(t.r)})`, text: when });
  }
  const after = w.after_exit;
  if (after && !after.complete) lines.push({ label: "After the exit", text: `only ${after.candles} of ${n} candles exist so far` });
  const wider = w.wider_stop;
  if (wider) {
    const text =
      wider.status === "found"
        ? `A stop ${formatR(wider.stop_r).replace("+", "")} away (price ${priceText(wider.stop_price)}) would have survived until price reached TP1. TP1 would then pay ${formatR(wider.tp1_r_at_wider_stop)} instead of ${formatR(wider.tp1_r_at_planned_stop)}.`
        : wider.status === "tp1_not_reached"
          ? `No wider stop would have helped: price did not reach TP1 in the next ${n} candles.`
          : wider.status === "tp1_reached_before_exit"
            ? "TP1 was already reached before the stop was hit."
            : wider.status === "closed_before_stop"
              ? "The trade was closed before price touched the stop."
              : "No take-profit was recorded, so there is no first target to measure against.";
    lines.push({ label: "Wider stop", text });
  }
  if (w.ran_further_r != null) lines.push({ label: "After the final exit", text: `price ran ${formatR(w.ran_further_r)} further in the next ${n} candles` });
  return lines;
}

export const MAX_IDEA_TEXT = 1000;

/** The Ideas tab URL that opens the form with the week's conclusions as the text. */
export function ideaFromNoteHref(note: string, weekStart: string): string {
  const intro = `Week of ${shortDate(weekStart)}: `;
  const text = `${intro}${note.trim()}`.slice(0, MAX_IDEA_TEXT);
  return `/research?${new URLSearchParams({ tab: "ideas", new: "1", text }).toString()}`;
}

export function weekSummaryLine(review: WeekReview): string {
  const s = review.summary;
  if (!s) return "";
  const open = s.open ? `, ${s.open} still open` : "";
  return `${s.trades} ${s.trades === 1 ? "trade" : "trades"} · ${s.wins} won · ${s.losses} lost${open} · ${formatR(s.total_r)}`;
}

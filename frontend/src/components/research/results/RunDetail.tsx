"use client";

import { ArrowDown, ArrowUp } from "lucide-react";
import { useCallback, useMemo, useState } from "react";

import { ErrorState, LoadingState } from "@/components/states";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useAsyncData } from "@/hooks/useAsyncData";
import { useGuestSandbox } from "@/hooks/useGuestSandbox";
import { coinLabel } from "@/lib/format";
import { formatR, type ResearchRun, versionLabel } from "@/lib/research-lab";
import {
  DEFAULT_SORT,
  formatTradeR,
  formatUtc,
  loadRunDetail,
  loadSampleRun,
  type RunBreakdownRow,
  type RunDetailFile,
  type RunTrade,
  sortTrades,
  tradeTitle,
  type TradeSort,
  type TradeSortKey,
} from "@/lib/research-lab/run-detail";
import { cn } from "@/lib/utils";

import { TradeCompare } from "./TradeCompare";

export const HOLDOUT_DETAIL_NOTE =
  "Runs on the locked 2020-2023 data show only the totals above, so that data cannot be studied trade by trade.";
export const NO_DETAIL_NOTE = "No detail was stored for this run. Detail is available for new runs.";
export const NEW_RUNS_NOTE =
  "This run was stored before trades were recorded one by one. Trade-by-trade detail is available for new runs.";

function tone(value: number, epsilon = 0.0005): string | undefined {
  return value > epsilon ? "text-success" : value < -epsilon ? "text-badge-danger" : undefined;
}

// ---------------------------------------------------------------- breakdown bars

/**
 * Change in R per trade for each group, as bars growing left (worse) or right (better) from a
 * centre line. Every bar carries its value and trade count as text, so colour is never the only
 * signal. All three charts of a run share one scale (`max`).
 */
function BreakdownBars({
  title,
  rows,
  max,
  labelOf,
  wideLabels = false,
}: {
  title: string;
  rows: RunBreakdownRow[];
  max: number;
  labelOf: (label: string) => string;
  wideLabels?: boolean;
}) {
  return (
    <Card data-testid={`run-breakdown-${title.toLowerCase().replace(/\s+/g, "-")}`}>
      <CardHeader>
        <CardTitle className="text-sm font-medium">{title}</CardTitle>
      </CardHeader>
      <CardContent>
        {rows.length === 0 ? (
          <p className="text-caption text-text-muted">No trades.</p>
        ) : (
          <ul className="space-y-2">
            {rows.map((row) => {
              const width = max > 0 ? Math.max(1, (Math.abs(row.diff) / max) * 50) : 0;
              const positive = row.diff > 0;
              const skipped = row.countChange < 0 ? `, ${-row.countChange} skipped` : row.countChange > 0 ? `, ${row.countChange} more taken` : "";
              return (
                <li
                  key={row.label}
                  className={cn(
                    "grid items-center gap-x-2 gap-y-0.5 text-caption",
                    wideLabels ? "grid-cols-[7.5rem_minmax(0,1fr)]" : "grid-cols-[3.5rem_minmax(0,1fr)]",
                  )}
                  title={`${labelOf(row.label)}: ${formatR(row.diff)} per trade over ${row.trades} trades (${formatTradeR(row.diffNetR)} in total${skipped})`}
                  data-testid="run-breakdown-row"
                >
                  <span className="truncate text-text-primary">{labelOf(row.label)}</span>
                  <span className="relative block h-3 rounded-sm bg-surface-2" aria-hidden="true">
                    <span className="absolute inset-y-0 left-1/2 w-px bg-border" />
                    {row.diff !== 0 ? (
                      <span
                        data-testid="run-breakdown-bar"
                        data-direction={positive ? "better" : "worse"}
                        className={cn("absolute inset-y-0", positive ? "rounded-r-sm bg-positive" : "rounded-l-sm bg-negative")}
                        style={positive ? { left: "50%", width: `${width}%` } : { right: "50%", width: `${width}%` }}
                      />
                    ) : null}
                  </span>
                  <span className="col-start-2 flex justify-between gap-2">
                    <span className="font-data text-text-primary">{formatR(row.diff)}</span>
                    <span className="text-text-muted">
                      {row.trades} {row.trades === 1 ? "trade" : "trades"}
                    </span>
                  </span>
                </li>
              );
            })}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

function periodLabel(label: string): string {
  return label.replace("..", " – ");
}

function Breakdowns({ file }: { file: RunDetailFile }) {
  const { coin, period, timeframe } = file.breakdowns;
  const max = Math.max(0, ...[...coin, ...period, ...timeframe].map((row) => Math.abs(row.diff)));
  return (
    <div className="space-y-2" data-testid="run-breakdowns">
      <div className="grid gap-3 md:grid-cols-3">
        <BreakdownBars title="By coin" rows={coin} max={max} labelOf={coinLabel} />
        <BreakdownBars title="By period" rows={period} max={max} labelOf={periodLabel} wideLabels />
        <BreakdownBars title="By timeframe" rows={timeframe} max={max} labelOf={(label) => label} />
      </div>
      <p className="text-caption text-text-muted">
        Change in R per trade (candidate minus current rules) over the {file.trades} trades scored (the trades of the set plus any extra signals the idea lets in), after costs at{" "}
        {file.slippageBps} bps slippage. Bars to the right are better, to the left worse; the three charts share one scale.
      </p>
    </div>
  );
}

// ---------------------------------------------------------------- trade lists

const SORT_COLUMNS: { key: TradeSortKey; label: string; numeric: boolean }[] = [
  { key: "coin", label: "Trade", numeric: false },
  { key: "time", label: "Entered", numeric: false },
  { key: "base", label: "Current rules", numeric: true },
  { key: "cand", label: "Candidate", numeric: true },
  { key: "change", label: "Change", numeric: true },
];

function TradeList({
  id,
  title,
  empty,
  trades,
  total,
  selectedId,
  onOpen,
}: {
  id: string;
  title: string;
  empty: string;
  trades: RunTrade[];
  total: number;
  selectedId: string | null;
  onOpen: (trade: RunTrade) => void;
}) {
  const [sort, setSort] = useState<TradeSort>(DEFAULT_SORT);
  const sorted = useMemo(() => sortTrades(trades, sort), [trades, sort]);
  const toggle = (key: TradeSortKey) =>
    setSort((current) => (current.key === key ? { key, descending: !current.descending } : { key, descending: key !== "coin" }));
  return (
    <Card data-testid={`run-trades-${id}`}>
      <CardHeader>
        <CardTitle className="text-sm font-medium">{title}</CardTitle>
        <p className="text-caption text-text-muted" data-testid={`run-trades-${id}-count`}>
          {total === 0
            ? empty
            : total > trades.length
              ? `The ${trades.length} biggest of ${total}. Click a trade to compare the two versions.`
              : `${total} ${total === 1 ? "trade" : "trades"}. Click a trade to compare the two versions.`}
        </p>
      </CardHeader>
      {sorted.length > 0 ? (
        <CardContent className="max-h-[26rem] overflow-auto p-0">
          <table className="w-full border-collapse text-left text-caption">
            <caption className="sr-only">{title}</caption>
            <thead>
              <tr>
                {SORT_COLUMNS.map((column) => {
                  const active = sort.key === column.key;
                  const Icon = sort.descending ? ArrowDown : ArrowUp;
                  return (
                    <th
                      key={column.key}
                      scope="col"
                      aria-sort={active ? (sort.descending ? "descending" : "ascending") : "none"}
                      className={cn(
                        "sticky top-0 z-10 bg-surface-2 px-2 py-1.5 font-medium text-text-muted",
                        column.numeric ? "text-end" : "text-start",
                        column.key === "time" && "hidden sm:table-cell",
                      )}
                    >
                      <button
                        type="button"
                        onClick={() => toggle(column.key)}
                        className="inline-flex min-h-8 items-center gap-1 rounded-control hover:text-text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
                      >
                        {column.label}
                        {active ? <Icon className="h-3 w-3" aria-hidden="true" /> : null}
                      </button>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {sorted.map((trade) => (
                <tr
                  key={trade.id}
                  data-testid="run-trade-row"
                  data-selected={selectedId === trade.id || undefined}
                  className={cn(
                    "cursor-pointer border-t border-border-subtle hover:bg-surface-2",
                    selectedId === trade.id && "bg-surface-2",
                  )}
                  onClick={() => onOpen(trade)}
                >
                  <td className="px-2 py-1.5">
                    <button
                      type="button"
                      className="min-h-8 text-left text-text-primary underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
                      onClick={(event) => {
                        event.stopPropagation();
                        onOpen(trade);
                      }}
                    >
                      {tradeTitle(trade)}
                    </button>
                  </td>
                  <td className="hidden whitespace-nowrap px-2 py-1.5 text-text-muted sm:table-cell">{formatUtc(trade.entryTime)}</td>
                  <td className="px-2 py-1.5 text-end font-data">{formatTradeR(trade.base.r)}</td>
                  <td className="px-2 py-1.5 text-end font-data">{trade.cand.taken ? formatTradeR(trade.cand.r) : "skipped"}</td>
                  <td className={cn("px-2 py-1.5 text-end font-data", tone(trade.delta, 0.005))}>{formatTradeR(trade.delta)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </CardContent>
      ) : null}
    </Card>
  );
}

// ---------------------------------------------------------------- the opened run

/**
 * The comparison charts of one opened run. The per-run file is fetched here, on demand (never
 * with the page), and candles only when a trade is opened. Read-only for everyone.
 */
export function RunDetail({ run, sample = false }: { run: ResearchRun; sample?: boolean }) {
  const { isGuest } = useGuestSandbox();
  const file = sample ? "sample" : run.detail?.file ?? null;
  const loader = useCallback(
    () => (sample ? loadSampleRun() : file ? loadRunDetail(file, run.timestamp) : Promise.resolve(null)),
    [sample, file, run.timestamp],
  );
  const { data, loading, error, reload } = useAsyncData(loader, [loader]);
  const [open, setOpen] = useState<RunTrade | null>(null);

  if (!file) {
    return (
      <p className="text-caption text-text-muted" data-testid="run-detail-none">
        {run.set === "holdout" ? HOLDOUT_DETAIL_NOTE : NO_DETAIL_NOTE}
      </p>
    );
  }
  return (
    <div className="space-y-4" data-testid="run-detail">
      {versionLabel(run) ? (
        <p className="text-caption text-text-muted" data-testid="run-detail-version">
          Scored on: {versionLabel(run)}.
        </p>
      ) : null}
      {loading && !data ? <LoadingState label="Loading the detail of this run…" /> : null}
      {error ? <ErrorState message={error} onRetry={() => void reload()} /> : null}
      {data ? (
        <>
          <Breakdowns file={data} />
          {data.lists ? (
            <>
              <div className="grid gap-3 lg:grid-cols-2">
                <TradeList
                  id="improved"
                  title="Losing trades the candidate improved"
                  empty="The candidate improved no losing trade."
                  trades={data.lists.improved}
                  total={data.lists.improvedTotal}
                  selectedId={open?.id ?? null}
                  onOpen={setOpen}
                />
                <TradeList
                  id="worsened"
                  title="Winning trades the candidate made worse"
                  empty="The candidate made no winning trade worse."
                  trades={data.lists.worsened}
                  total={data.lists.worsenedTotal}
                  selectedId={open?.id ?? null}
                  onOpen={setOpen}
                />
              </div>
              {open ? (
                <TradeCompare key={open.id} trade={open} candidateTitle={run.title} readOnly={isGuest && !sample} sampleCandles={sample} onClose={() => setOpen(null)} />
              ) : null}
            </>
          ) : (
            <p className="rounded-control border border-border-subtle bg-surface-2 px-3 py-2 text-caption text-text-secondary" data-testid="run-detail-new-runs">
              {NEW_RUNS_NOTE}
            </p>
          )}
        </>
      ) : null}
    </div>
  );
}

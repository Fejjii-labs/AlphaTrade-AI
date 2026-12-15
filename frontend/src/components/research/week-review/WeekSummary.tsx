"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { DataTable, type DataTableColumn } from "@/components/ui/data-table";
import type { WeekGroup, WeekSummary as Summary } from "@/lib/api/research-week-review";
import { coinName, formatPnl, formatR } from "@/lib/research-week-review";
import { cn } from "@/lib/utils";

function Stat({ label, value, tone }: { label: string; value: string; tone?: number | null }) {
  return (
    <div className="min-w-0">
      <dt className="text-[length:var(--text-caption)] text-text-muted">{label}</dt>
      <dd className={cn("font-data text-[length:var(--text-section)] font-semibold", tone != null && tone > 0 && "text-success", tone != null && tone < 0 && "text-badge-danger")}>
        {value}
      </dd>
    </div>
  );
}

function columns(title: string, coin: boolean): Array<DataTableColumn<WeekGroup>> {
  return [
    { id: "name", header: title, cell: (g) => (coin ? coinName(g.name) : g.name) },
    { id: "trades", header: "Trades", numeric: true, cell: (g) => g.trades },
    { id: "wl", header: "Won / lost", numeric: true, cell: (g) => `${g.wins} / ${g.losses}` },
    { id: "r", header: "Total", numeric: true, cell: (g) => <span className={cn("whitespace-nowrap", g.total_r > 0 && "text-success", g.total_r < 0 && "text-badge-danger")}>{formatR(g.total_r)}</span> },
    { id: "pnl", header: "Net P&L", numeric: true, cell: (g) => formatPnl(g.net_pnl) },
  ];
}

/** The week at a glance: counts, total R, by strategy and by coin, average best / worst move. */
export function WeekSummary({ summary, afterCandles }: { summary: Summary; afterCandles: number }) {
  return (
    <Card data-testid="week-summary">
      <CardHeader>
        <CardTitle className="text-section">The week in numbers</CardTitle>
        <CardDescription>
          R is the result over the risk planned for each trade. Averages cover the {summary.analysed} trades whose
          candles could be read; look-ahead after each exit is {afterCandles} candles of the trade&apos;s own timeframe.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
          <Stat label="Trades" value={String(summary.trades)} />
          <Stat label="Won" value={String(summary.wins)} />
          <Stat label="Lost" value={String(summary.losses)} />
          <Stat label="Total result" value={formatR(summary.total_r)} tone={summary.total_r} />
          <Stat label="Average best move" value={formatR(summary.avg_mfe_r)} />
          <Stat label="Average worst move" value={formatR(summary.avg_mae_r)} />
        </dl>
        {summary.open ? <p className="text-[length:var(--text-caption)] text-text-muted">{summary.open} still open, not counted as won or lost.</p> : null}
        <p className="text-[length:var(--text-body)]" data-testid="loser-split">
          {summary.losers_analysed === 0
            ? "No lost trades with readable candles this week."
            : `Of ${summary.losers_analysed} lost ${summary.losers_analysed === 1 ? "trade" : "trades"}, ${summary.losers_never_in_profit} never got into profit and ${summary.losers_in_profit_then_reversed} were in profit, then reversed.`}
        </p>
        <div className="grid gap-4 lg:grid-cols-2">
          <DataTable columns={columns("Strategy", false)} rows={summary.by_strategy} getRowId={(g) => g.name} caption="By strategy" />
          <DataTable columns={columns("Coin", true)} rows={summary.by_coin} getRowId={(g) => g.name} caption="By coin" />
        </div>
      </CardContent>
    </Card>
  );
}

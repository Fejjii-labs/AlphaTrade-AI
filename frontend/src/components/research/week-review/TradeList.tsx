"use client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DataTable, type DataTableColumn } from "@/components/ui/data-table";
import type { WeekTrade } from "@/lib/api/research-week-review";
import { coinName, exitText, formatPnl, formatR, priceText, timeText } from "@/lib/research-week-review";
import { cn } from "@/lib/utils";

const tone = (r: number | null) => cn(r != null && r > 0 && "text-success", r != null && r < 0 && "text-badge-danger");

function target(trade: WeekTrade, index: number): string {
  return priceText(trade.targets[index]?.price);
}

function SideBadge({ trade }: { trade: WeekTrade }) {
  return <Badge variant={trade.direction === "long" ? "success" : "warning"}>{trade.direction === "long" ? "Long" : "Short"}</Badge>;
}

const COLUMNS = (onOpen: (key: string) => void): Array<DataTableColumn<WeekTrade>> => [
  {
    id: "coin",
    header: "Coin",
    cell: (t) => (
      <span className="inline-flex items-center gap-2 whitespace-nowrap font-medium">
        {coinName(t.symbol)} <SideBadge trade={t} />
      </span>
    ),
  },
  { id: "strategy", header: "Strategy", cell: (t) => <span className="whitespace-nowrap">{t.strategy} · {t.timeframe}</span> },
  { id: "entry-time", header: "Entry time (UTC)", cell: (t) => <span className="whitespace-nowrap">{timeText(t.entry_time)}</span> },
  { id: "entry", header: "Entry", numeric: true, cell: (t) => priceText(t.entry_price) },
  { id: "stop", header: "Stop", numeric: true, cell: (t) => priceText(t.stop) },
  { id: "tp1", header: "TP1", numeric: true, cell: (t) => target(t, 0) },
  { id: "tp2", header: "TP2", numeric: true, cell: (t) => target(t, 1) },
  { id: "tp3", header: "TP3", numeric: true, cell: (t) => target(t, 2) },
  {
    id: "exit",
    header: "Exit",
    cell: (t) => (
      <span className="whitespace-nowrap">
        {t.status === "open" ? "Still open" : `${priceText(t.exit_price)} · ${exitText(t)}`}
      </span>
    ),
  },
  { id: "r", header: "Result", numeric: true, cell: (t) => <span className={cn("whitespace-nowrap", tone(t.r))}>{t.status === "open" ? "Open" : formatR(t.r)}</span> },
  { id: "pnl", header: "Net P&L", numeric: true, cell: (t) => <span className={tone(t.net_pnl == null ? null : Number(t.net_pnl))}>{formatPnl(t.net_pnl)}</span> },
  {
    id: "chart",
    header: "Chart",
    cell: (t) => (
      <Button type="button" size="sm" variant="outline" onClick={() => onOpen(t.key)} aria-label={`Open the chart of ${coinName(t.symbol)} ${t.direction} at ${timeText(t.entry_time)}`}>
        Chart
      </Button>
    ),
  },
];

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-[length:var(--text-caption)] text-text-muted">{label}</dt>
      <dd className="font-data text-text-primary">{children}</dd>
    </div>
  );
}

function TradeCard({ trade, onOpen }: { trade: WeekTrade; onOpen: (key: string) => void }) {
  return (
    <li>
      <button
        type="button"
        onClick={() => onOpen(trade.key)}
        className="w-full rounded-card border border-border-subtle bg-surface-1 p-3 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
        aria-label={`Open the chart of ${coinName(trade.symbol)} ${trade.direction} at ${timeText(trade.entry_time)}`}
        data-testid="trade-card"
      >
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{coinName(trade.symbol)}</span>
          <SideBadge trade={trade} />
          <span className="min-w-0 truncate text-text-secondary">{trade.strategy} · {trade.timeframe}</span>
          <span className={cn("ml-auto font-data font-semibold", tone(trade.r))}>{trade.status === "open" ? "Open" : formatR(trade.r)}</span>
        </div>
        <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-2 text-[length:var(--text-body)]">
          <Fact label="Entry (UTC)">{timeText(trade.entry_time)}</Fact>
          <Fact label="Entry price">{priceText(trade.entry_price)}</Fact>
          <Fact label="Stop">{priceText(trade.stop)}</Fact>
          <Fact label="Exit">{trade.status === "open" ? "Still open" : `${priceText(trade.exit_price)} · ${exitText(trade)}`}</Fact>
          <Fact label="TP1 / TP2 / TP3">{[0, 1, 2].map((i) => target(trade, i)).join(" / ")}</Fact>
          <Fact label="Net P&L">{formatPnl(trade.net_pnl)}</Fact>
        </dl>
      </button>
    </li>
  );
}

/** Every trade of the week: cards on a phone, the shared table from tablet width up. */
export function TradeList({ trades, onOpen }: { trades: readonly WeekTrade[]; onOpen: (key: string) => void }) {
  return (
    <div data-testid="trade-list">
      <ul className="space-y-2 md:hidden" aria-label="Trades of the week">
        {trades.map((t) => (
          <TradeCard key={t.key} trade={t} onOpen={onOpen} />
        ))}
      </ul>
      <div className="hidden md:block">
        <DataTable columns={COLUMNS(onOpen)} rows={[...trades]} getRowId={(t) => t.key} caption="Trades of the week" />
      </div>
    </div>
  );
}

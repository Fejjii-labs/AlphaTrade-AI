import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { DataNumber } from "@/components/ui/data-number";
import { DataTable, type DataTableColumn } from "@/components/ui/data-table";
import type { CanonicalJournalTradeListItem } from "@/lib/api/types";
import { isFullMarginLossTrade, isLiquidatedTrade, isRealMoneyTrade } from "@/lib/journal-account";
import { formatDateTime, formatMonetary, formatPrice, formatStrategyLabel, UNAVAILABLE } from "@/lib/format";

import { FullMarginLossBadge, LiquidatedBadge, RealMoneyBadge } from "./AccountPicker";

type Trade = CanonicalJournalTradeListItem;

const SOURCE_NAMES: Partial<Record<NonNullable<Trade["source"]>, string>> = {
  paper_execution: "Bot",
  blofin_demo_manual: "Mine",
  // Orders I placed from the app are mine too.
  manual_demo_test: "Mine",
  blofin_live_manual: "Mine",
};

export function tradeSourceName(source: Trade["source"]): string {
  return (source && SOURCE_NAMES[source]) || "Other";
}

function sideLabel(direction: string): string {
  return direction ? direction.charAt(0).toUpperCase() + direction.slice(1).toLowerCase() : UNAVAILABLE;
}

function pnlTone(value: string | null | undefined): "positive" | "negative" | "default" {
  const numeric = value == null || value === "" ? NaN : Number(value);
  if (!Number.isFinite(numeric) || numeric === 0) return "default";
  return numeric > 0 ? "positive" : "negative";
}

function columns(onOpen: () => void): Array<DataTableColumn<Trade>> {
  return [
    {
      id: "date",
      header: "Date",
      className: "whitespace-nowrap",
      cell: (t) => <span className="font-data">{formatDateTime(t.exit_time ?? t.entry_time)}</span>,
    },
    {
      id: "trade",
      header: "Coin",
      className: "min-w-28",
      cell: (t) => (
        <span className="flex flex-col">
          <span className="flex flex-wrap items-center gap-1.5 font-medium">
            {t.symbol}
            {isRealMoneyTrade(t) ? <RealMoneyBadge /> : null}
            {isLiquidatedTrade(t) ? <LiquidatedBadge /> : null}
            {isFullMarginLossTrade(t) ? <FullMarginLossBadge /> : null}
          </span>
          <span className="text-caption text-text-muted">{t.strategy_label ? formatStrategyLabel(t.strategy_label) : "No strategy"}</span>
        </span>
      ),
    },
    { id: "side", header: "Side", cell: (t) => sideLabel(t.direction) },
    { id: "source", header: "By", cell: (t) => tradeSourceName(t.source) },
    {
      id: "entry",
      header: "Entry",
      numeric: true,
      cell: (t) => <DataNumber value={formatPrice(t.entry_price)} />,
    },
    {
      id: "exit",
      header: "Exit",
      numeric: true,
      cell: (t) =>
        t.status === "closed" ? <DataNumber value={formatPrice(t.exit_price)} /> : <span className="text-text-muted">Open</span>,
    },
    {
      id: "fees",
      header: "Fees",
      numeric: true,
      cell: (t) => <DataNumber value={t.fees == null || t.fees === "" ? UNAVAILABLE : formatPrice(t.fees, { maximumFractionDigits: 2 })} tone="muted" data-testid="trade-fees" />,
    },
    {
      id: "pnl",
      header: "Net P&L",
      numeric: true,
      cell: (t) =>
        t.net_pnl == null || t.net_pnl === "" ? (
          <DataNumber value={UNAVAILABLE} tone="muted" />
        ) : (
          <DataNumber value={formatMonetary(t.net_pnl)} tone={pnlTone(t.net_pnl)} data-testid="trade-net-pnl" />
        ),
    },
    {
      id: "open",
      header: "Journal",
      className: "w-px whitespace-nowrap",
      cell: (t) => (
        <Link
          onClick={onOpen}
          href={`/journal?trade_id=${encodeURIComponent(t.id)}`}
          className="inline-flex min-h-11 min-w-11 items-center rounded-control px-2 text-accent hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
        >
          Journal<span className="sr-only"> {t.symbol} trade</span>
        </Link>
      ),
    },
  ];
}

// "Nested · BTC short · 15m" repeats the coin and side the card already shows: keep family · timeframe.
function cardStrategy(t: Trade): string {
  if (!t.strategy_label) return "No strategy";
  const parts = formatStrategyLabel(t.strategy_label).split(" · ");
  return parts.length === 3 ? `${parts[0]} · ${parts[2]}` : parts.join(" · ");
}

// Cards round fees to cents; the full value stays on the table and the journal page.
function cardFees(fees: Trade["fees"]): string {
  const numeric = fees == null || fees === "" ? NaN : Number(fees);
  return Number.isFinite(numeric) ? numeric.toFixed(2) : UNAVAILABLE;
}

function ResultBadge({ trade }: { trade: Trade }) {
  if (trade.status !== "closed") return <Badge variant="info">Open</Badge>;
  if (trade.result === "win") return <Badge variant="success">Win</Badge>;
  if (trade.result === "loss") return <Badge variant="danger">Loss</Badge>;
  const label = trade.result ? trade.result.charAt(0).toUpperCase() + trade.result.slice(1).replaceAll("_", " ") : "Closed";
  return <Badge variant="muted">{label}</Badge>;
}

/** Phone layout: one tappable card per trade with the P&L in view, instead of a sideways-scrolling table. */
function TradeCards({ trades, onOpen }: { trades: Trade[]; onOpen: () => void }) {
  if (!trades.length) return <p className="rounded-card border border-border-subtle px-3 py-8 text-center text-text-muted">No trades yet.</p>;
  return (
    <ul className="space-y-2" data-testid="trade-cards">
      {trades.map((t) => (
        <li key={t.id}>
          <Link
            onClick={onOpen}
            href={`/journal?trade_id=${encodeURIComponent(t.id)}`}
            data-testid={`trade-card-${t.id}`}
            className="block rounded-card border border-border-subtle bg-surface-1 p-3 hover:bg-surface-2 active:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
          >
            <span className="flex items-start justify-between gap-3">
              <span className="min-w-0 space-y-1">
                <span className="flex flex-wrap items-center gap-1.5">
                  <span className="font-medium text-text-primary">{t.symbol}</span>
                  <Badge variant="muted">{sideLabel(t.direction)}</Badge>
                  {isRealMoneyTrade(t) ? <RealMoneyBadge /> : null}
                  {isLiquidatedTrade(t) ? <LiquidatedBadge /> : null}
                  {isFullMarginLossTrade(t) ? <FullMarginLossBadge /> : null}
                </span>
                <span className="block truncate text-caption text-text-muted">
                  {cardStrategy(t)} · {tradeSourceName(t.source)}
                </span>
              </span>
              <span className="flex shrink-0 flex-col items-end gap-1">
                {t.net_pnl == null || t.net_pnl === "" ? (
                  <DataNumber value={UNAVAILABLE} tone="muted" />
                ) : (
                  <DataNumber value={formatMonetary(t.net_pnl)} tone={pnlTone(t.net_pnl)} className="text-base font-semibold" />
                )}
                <ResultBadge trade={t} />
              </span>
            </span>
            <span className="mt-2 flex items-center justify-between gap-3 border-t border-border-subtle pt-2 text-caption text-text-muted">
              <span className="font-data">{formatDateTime(t.exit_time ?? t.entry_time)}</span>
              <span className="font-data">
                Fees {cardFees(t.fees)}
              </span>
            </span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

/**
 * BloFin demo trades (bot and mine); P&L and fees come from BloFin. Each row or card opens its
 * journal page. Phones get cards; the full table shows from `md` up.
 */
export function JournalTradesTable({ trades, onOpen }: { trades: Trade[]; onOpen: () => void }) {
  return (
    <section aria-label="Trades" className="space-y-2" data-testid="journal-trades-table">
      <div className="md:hidden">
        <TradeCards trades={trades} onOpen={onOpen} />
      </div>
      <div className="hidden md:block">
        <DataTable
          columns={columns(onOpen)}
          rows={trades}
          getRowId={(t) => t.id}
          caption="BloFin demo trades"
          empty="No trades yet."
        />
      </div>
    </section>
  );
}

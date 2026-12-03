"use client";

import { ChevronRight } from "lucide-react";
import { useCallback, useId, useState } from "react";

import { Row } from "@/components/ui/row";
import { Stat, StatStrip } from "@/components/ui/stat-strip";
import { useAsyncData } from "@/hooks/useAsyncData";
import { api } from "@/lib/api";
import type {
  JournalDashboardScope,
  JournalStatsBucket,
  JournalTradeSource,
  JournalTradeStatsMetrics,
} from "@/lib/api/types";
import { formatMoney, formatPercent } from "@/lib/format";
import {
  type BucketTotals,
  coinOf,
  parseStrategyLabel,
  sortBuckets,
  STATS_SORTS,
  type StatsSort,
  STRATEGY_FAMILIES,
  totalsOf,
} from "@/lib/strategy-stats";
import type { AccountView } from "@/lib/journal-account";
import { cn } from "@/lib/utils";

import { LiveMirrorStatusLine, RealMoneyBadge } from "./AccountPicker";
import { LossReviewSection } from "./LossReviewSection";

function signedMoney(value: string | null | undefined): string | null {
  if (value == null) return null;
  const n = Number(value);
  if (!Number.isFinite(n)) return null;
  return `${n > 0 ? "+" : ""}${formatMoney(value)}`;
}

function pnlClass(value: string | null | undefined): string {
  const n = Number(value);
  if (value == null || !Number.isFinite(n) || n === 0) return "";
  return n > 0 ? "text-positive" : "text-negative";
}

function bucketValue(m: JournalTradeStatsMetrics): string {
  const parts = [`${m.trade_count} ${m.trade_count === 1 ? "trade" : "trades"}`];
  if (m.win_rate != null) parts.push(`${formatPercent(m.win_rate)} win`);
  return parts.join(" · ");
}

function totalsText(t: BucketTotals): string {
  const parts = [`${t.trades} ${t.trades === 1 ? "trade" : "trades"}`];
  if (t.winRate != null) parts.push(`${formatPercent(t.winRate)} win`);
  return parts.join(" · ");
}

function PnlText({ value }: { value: string | null | undefined }) {
  return <span className={pnlClass(value)}>{signedMoney(value) ?? "—"}</span>;
}

function BucketRows({ buckets }: { buckets: JournalStatsBucket[] }) {
  return (
    <div className="divide-y divide-border-subtle">
      {buckets.map((b) => (
        <Row key={b.key} label={b.label} value={bucketValue(b.metrics)} meta={<PnlText value={b.metrics.net_pnl_total} />} />
      ))}
    </div>
  );
}

/** Header with the group's totals; the chevron opens its rows. Collapsed by default. */
function Group({ title, buckets, heading = false }: { title: string; buckets: JournalStatsBucket[]; heading?: boolean }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const totals = totalsOf(buckets);
  const net = totals.net == null ? null : String(totals.net);
  return (
    <div className="rounded-control border border-border-subtle" data-testid="stats-group">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen(!open)}
        className="flex min-h-11 w-full items-center gap-2 px-3 py-2 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
      >
        <ChevronRight aria-hidden="true" className={cn("h-4 w-4 shrink-0 text-text-muted transition-transform", open && "rotate-90")} />
        <span className={cn("min-w-0 flex-1", heading ? "text-section" : "text-sm font-medium")}>{title}</span>
        <span className="flex flex-col items-end text-xs text-text-secondary sm:flex-row sm:gap-3">
          <span>{totalsText(totals)}</span>
          <span className="font-medium"><PnlText value={net} /></span>
        </span>
      </button>
      {open ? (
        <div id={id} className="border-t border-border-subtle px-3">
          <BucketRows buckets={buckets} />
        </div>
      ) : null}
    </div>
  );
}

function Empty({ buckets }: { buckets: JournalStatsBucket[] | null }) {
  return buckets == null ? (
    <p role="status" className="text-sm text-text-muted">Unavailable.</p>
  ) : (
    <p className="text-sm text-text-muted">No closed trades yet.</p>
  );
}

/** By source / By symbol: one collapsible block whose header carries the totals. */
function Breakdown({ title, buckets }: { title: string; buckets: JournalStatsBucket[] | null }) {
  return (
    <section aria-label={title}>
      {buckets?.length ? <Group title={title} buckets={buckets} heading /> : (
        <div className="space-y-1">
          <h2 className="text-section">{title}</h2>
          <Empty buckets={buckets} />
        </div>
      )}
    </section>
  );
}

const ALL = "";
type Filters = { family: string; coin: string; timeframe: string; direction: string; sort: StatsSort };

function FilterSelect({ label, value, options, onChange }: {
  label: string; value: string; options: Array<[string, string]>; onChange: (value: string) => void;
}) {
  return (
    <label className="flex min-w-0 flex-col gap-1 text-xs text-text-secondary">
      {label}
      <select
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="min-h-11 w-full rounded-control border border-border bg-surface-1 px-2 text-sm text-text-primary"
      >
        {options.map(([option, text]) => <option key={option} value={option}>{text}</option>)}
      </select>
    </label>
  );
}

const distinct = (values: Array<string | null>) =>
  [...new Set(values.filter((v): v is string => Boolean(v)))].sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));

/** By strategy: one collapsible group per family, with filters and sorting. */
function StrategyBreakdown({ buckets, filters }: { buckets: JournalStatsBucket[] | null; filters: Filters }) {
  if (!buckets?.length) return (
    <section aria-label="By strategy" className="space-y-1">
      <h2 className="text-section">By strategy</h2>
      <Empty buckets={buckets} />
    </section>
  );
  const rows = sortBuckets(
    buckets
      .map((b) => ({ ...b, parsed: parseStrategyLabel(b.label) }))
      .filter(({ parsed: p }) =>
        (!filters.family || p.family === filters.family) &&
        (!filters.coin || p.coin === filters.coin) &&
        (!filters.timeframe || p.timeframe === filters.timeframe) &&
        (!filters.direction || p.direction === filters.direction))
      .map((b) => ({ ...b, label: b.parsed.name })),
    filters.sort,
  );
  return (
    <section aria-label="By strategy" className="space-y-2">
      <h2 className="text-section">By strategy</h2>
      {rows.length ? STRATEGY_FAMILIES.map((family) => {
        const inFamily = rows.filter((b) => b.parsed.family === family);
        return inFamily.length ? <Group key={family} title={family} buckets={inFamily} /> : null;
      }) : <p className="text-sm text-text-muted">No strategies match these filters.</p>}
    </section>
  );
}

// One source per account tab; backtest, imported and other sources stay out. Each tab asks for
// the same account scope as the Dashboard, so both screens count exactly the same trades.
const TAB_SCOPE: Record<AccountView, JournalDashboardScope> = {
  bot: "demo",
  demo: "demo",
  real_money: "real_money",
};
const TAB_SOURCE: Record<AccountView, JournalTradeSource> = {
  bot: "paper_execution",
  demo: "blofin_demo_manual",
  real_money: "blofin_live_manual",
};
const TAB_TITLE: Record<AccountView, string> = {
  bot: "Bot trades (BloFin demo)",
  demo: "My trades (BloFin demo)",
  real_money: "My real-money trades (live BloFin, read-only)",
};

/** Trades → Stats for one account tab: overall, then by strategy and symbol. */
export function TradeStats({ account = "bot" }: { account?: AccountView }) {
  const source = TAB_SOURCE[account];
  const [filters, setFilters] = useState<Filters>({ family: ALL, coin: ALL, timeframe: ALL, direction: ALL, sort: "net" });
  const loader = useCallback(async () => {
    const scoped = { source, scope: TAB_SCOPE[account] };
    const [strategy, symbol] = await Promise.allSettled([
      api.journal.statistics({ group_by: "strategy", ...scoped }),
      api.journal.statistics({ group_by: "symbol", ...scoped }),
    ]);
    const byStrategy = strategy.status === "fulfilled" ? strategy.value : null;
    const bySymbol = symbol.status === "fulfilled" ? symbol.value : null;
    return {
      overall: (byStrategy ?? bySymbol)?.overall ?? null,
      byStrategy: byStrategy?.buckets ?? null,
      bySymbol: bySymbol?.buckets ?? null,
    };
  }, [source, account]);
  const { data, loading } = useAsyncData(loader, [loader]);
  const picker = (
    <p className="flex flex-wrap items-center gap-2 text-sm text-text-secondary" data-testid="stats-scope">
      {account === "real_money" ? <RealMoneyBadge /> : null}
      {TAB_TITLE[account]}
    </p>
  );
  if (loading)
    return (
      <div className="page-sections">
        {picker}
        <p role="status">Loading stats…</p>
      </div>
    );
  const m = data?.overall;
  if (!m)
    return (
      <div className="page-sections">
        {picker}
        <p role="status">Stats unavailable.</p>
      </div>
    );
  return (
    <div className="page-sections" data-testid="trade-stats">
      {picker}
      {account === "real_money" ? <LiveMirrorStatusLine /> : null}
      <StatStrip label="Overall">
        <Stat label="Trades" value={String(m.trade_count)} />
        <Stat label="Win rate" value={m.win_rate == null ? null : formatPercent(m.win_rate)} />
        <Stat
          label="Net P&L"
          value={
            signedMoney(m.net_pnl_total) == null ? null : (
              <span className={pnlClass(m.net_pnl_total)}>{signedMoney(m.net_pnl_total)}</span>
            )
          }
        />
        {(m.liquidation_count ?? 0) > 0 ? (
          <Stat
            label="Liquidations"
            value={
              <span>
                {m.liquidation_count}
                {signedMoney(m.liquidation_net_pnl) == null ? null : (
                  <span className={pnlClass(m.liquidation_net_pnl)}> · {signedMoney(m.liquidation_net_pnl)}</span>
                )}
              </span>
            }
          />
        ) : null}
        {(m.full_margin_loss_count ?? 0) > 0 ? (
          <Stat
            label="Lost full margin"
            value={
              <span>
                {m.full_margin_loss_count}
                {signedMoney(m.full_margin_loss_net_pnl) == null ? null : (
                  <span className={pnlClass(m.full_margin_loss_net_pnl)}>
                    {" "}
                    · {signedMoney(m.full_margin_loss_net_pnl)}
                  </span>
                )}
              </span>
            }
          />
        ) : null}
        {(m.liquidation_count ?? 0) + (m.full_margin_loss_count ?? 0) > 0 ? (
          <Stat
            label="Net P&L excl. both"
            value={
              signedMoney(m.net_pnl_excluding_liquidations) == null ? null : (
                <span className={pnlClass(m.net_pnl_excluding_liquidations)}>
                  {signedMoney(m.net_pnl_excluding_liquidations)}
                </span>
              )
            }
          />
        ) : null}
        <Stat label="Profit factor" value={m.profit_factor == null ? null : m.profit_factor.toFixed(2)} />
        <Stat label="Avg R" value={m.average_r == null ? null : m.average_r.toFixed(2)} />
      </StatStrip>
      <StatsFilters filters={filters} onChange={setFilters} strategies={data.byStrategy} symbols={data.bySymbol} />
      <StrategyBreakdown buckets={data.byStrategy} filters={filters} />
      <Breakdown
        title="By symbol"
        buckets={data.bySymbol && sortBuckets(data.bySymbol.filter((b) => !filters.coin || coinOf(b.key) === filters.coin), filters.sort)}
      />
      {account === "bot" ? <LossReviewSection /> : null}
    </div>
  );
}

/** Family, coin, timeframe and direction narrow the strategies (coin also the symbols); sort orders every list. */
function StatsFilters({ filters, onChange, strategies, symbols }: {
  filters: Filters;
  onChange: (filters: Filters) => void;
  strategies: JournalStatsBucket[] | null;
  symbols: JournalStatsBucket[] | null;
}) {
  const parsed = (strategies ?? []).map((b) => parseStrategyLabel(b.label));
  const all = (label: string, values: string[]): Array<[string, string]> => [[ALL, label], ...values.map((v): [string, string] => [v, v])];
  const set = (key: keyof Filters) => (value: string) => onChange({ ...filters, [key]: value });
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-5" role="group" aria-label="Filter and sort stats">
      <FilterSelect label="Family" value={filters.family} onChange={set("family")}
        options={all("All families", STRATEGY_FAMILIES.filter((f) => parsed.some((p) => p.family === f)))} />
      <FilterSelect label="Coin" value={filters.coin} onChange={set("coin")}
        options={all("All coins", distinct([...parsed.map((p) => p.coin), ...(symbols ?? []).map((b) => coinOf(b.key))]))} />
      <FilterSelect label="Timeframe" value={filters.timeframe} onChange={set("timeframe")}
        options={all("All timeframes", distinct(parsed.map((p) => p.timeframe)))} />
      <FilterSelect label="Direction" value={filters.direction} onChange={set("direction")}
        options={all("Both directions", distinct(parsed.map((p) => p.direction)))} />
      <FilterSelect label="Sort by" value={filters.sort} onChange={set("sort")}
        options={Object.entries(STATS_SORTS)} />
    </div>
  );
}

"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { api } from "@/lib/api";
import { ApiError } from "@/lib/api/client";
import {
  openPositionsApi,
  type DashboardOpenPositions,
  type OpenPosition,
  type OpenPositionTarget,
} from "@/lib/api/dashboard-open-positions";
import { coinLabel, formatPercent, formatPrice } from "@/lib/format";
import { cn } from "@/lib/utils";

/** Refresh cadence while the page is visible. */
export const OPEN_POSITIONS_REFRESH_MS = 15_000;
/** After failed refreshes the wait doubles up to this, and returns to normal on success. */
export const OPEN_POSITIONS_MAX_BACKOFF_MS = 60_000;

const PRICE_SOURCES = { market_feed: "Market feed", blofin_demo_mark: "BloFin demo", sample: "Sample price" } as const;

/** "Price · BloFin demo · 12 s ago"; the source alone when the time is unknown. */
export function priceSourceText(price: OpenPosition["price"], now: number): string | null {
  if (!price.source) return null;
  const at = price.as_of ? Date.parse(price.as_of) : NaN;
  if (!Number.isFinite(at)) return `Price · ${PRICE_SOURCES[price.source]}`;
  const seconds = Math.max(0, Math.round((now - at) / 1000));
  const age = seconds < 60 ? `${seconds} s ago` : seconds < 3600 ? `${Math.floor(seconds / 60)} min ago` : `${Math.floor(seconds / 3600)} h ago`;
  return `Price · ${PRICE_SOURCES[price.source]} · ${age}`;
}

const num = (value: string | null | undefined): number | null => {
  if (value === null || value === undefined || value === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
};

/** "+$12.40" / "−$3.10"; "—" when unknown. */
export function formatDollars(value: string | number | null | undefined): string {
  const amount = typeof value === "number" ? value : num(value);
  if (amount === null) return "—";
  return `${amount < 0 ? "−" : "+"}$${Math.abs(amount).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

const signed = (value: number, suffix: string) =>
  `${value < 0 ? "−" : "+"}${Math.abs(value).toFixed(2)}${suffix}`;

/** "45m", "3h 12m", "2d 4h". */
export function formatTimeOpen(openedAt: string | null, now: number): string | null {
  const start = openedAt ? Date.parse(openedAt) : NaN;
  if (!Number.isFinite(start)) return null;
  const minutes = Math.max(0, Math.floor((now - start) / 60_000));
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ${minutes % 60}m`;
  return `${Math.floor(hours / 24)}d ${hours % 24}h`;
}

const tone = (value: number | null) =>
  value === null || value === 0 ? "text-text-primary" : value > 0 ? "text-success" : "text-danger";

function targetText(target: OpenPositionTarget): string {
  const head = [target.label, target.price ? formatPrice(target.price) : null, target.size_percent ? `${formatPercent(Number(target.size_percent), 1, { alreadyPercent: true, trimZeros: true })} of the position` : null]
    .filter(Boolean)
    .join(" · ");
  if (target.status === "filled") return `${head} · filled, ${formatDollars(target.realized_pnl)}`;
  const ifHit = target.pnl_if_hit ? `${formatDollars(target.pnl_if_hit)} if hit` : target.price ? null : "trails the stop";
  if (target.status === "partial") {
    return [head, `part filled, ${formatDollars(target.realized_pnl)}`, ifHit ? `${ifHit} on the rest` : null].filter(Boolean).join(" · ");
  }
  return [head, ifHit].filter(Boolean).join(" · ");
}

type Marker = { key: string; label: string; price: number; kind: "stop" | "entry" | "now" | "target"; done?: boolean };

/** Stop, entry, current price and targets on one line, loss side left and profit side right. */
function PriceBar({ position, stale }: { position: OpenPosition; stale: boolean }) {
  const entry = num(position.entry_price);
  const stop = num(position.stop_price);
  const now = stale ? null : num(position.price.value);
  if (entry === null) return null;
  const markers: Marker[] = [{ key: "entry", label: "Entry", price: entry, kind: "entry" }];
  if (stop !== null) markers.push({ key: "stop", label: "Stop", price: stop, kind: "stop" });
  position.targets.forEach((target, index) => {
    const price = num(target.price);
    if (price !== null) markers.push({ key: `target-${index}`, label: target.label, price, kind: "target", done: target.status === "filled" });
  });
  if (now !== null) markers.push({ key: "now", label: "Now", price: now, kind: "now" });
  if (markers.length < 2) return null;
  const low = Math.min(...markers.map((m) => m.price));
  const high = Math.max(...markers.map((m) => m.price));
  if (high <= low) return null;
  const at = (price: number) => {
    const share = ((price - low) / (high - low)) * 100;
    return position.direction === "short" ? 100 - share : share;
  };
  const entryAt = at(entry);
  const stopOnEntry = stop !== null && Math.abs(at(stop) - entryAt) < 4;
  const summary = markers.map((m) => `${m.label} ${formatPrice(m.price)}`).join(", ");
  return (
    <div role="img" aria-label={summary} className="pb-5 pt-8" data-testid="open-position-bar">
      <div className="relative h-1.5 rounded-pill bg-surface-2">
        <div className="absolute inset-y-0 left-0 rounded-l-pill bg-danger-muted" style={{ width: `${entryAt}%` }} />
        <div className="absolute inset-y-0 right-0 rounded-r-pill bg-success-muted" style={{ left: `${entryAt}%` }} />
        {markers.map((marker) => {
          if (marker.kind === "stop" && stopOnEntry) return null;
          const label = marker.kind === "entry" && stopOnEntry ? "Entry · Stop" : marker.label;
          const above = marker.kind !== "target";
          const share = at(marker.price);
          // Labels at either end stay inside the bar instead of hanging over its edge.
          const align = share < 8 ? "left-0" : share > 92 ? "right-0" : "-translate-x-1/2";
          return (
            <div key={marker.key} className="absolute top-1/2" style={{ left: `${share}%` }}>
              <span
                className={cn(
                  "absolute -translate-x-1/2 -translate-y-1/2",
                  marker.kind === "now"
                    ? "h-3 w-3 rounded-full border-2 border-surface-1 bg-accent"
                    : cn("h-3 w-0.5", marker.kind === "stop" ? "bg-danger" : marker.kind === "entry" ? "bg-text-secondary" : marker.done ? "bg-success" : "bg-success/50"),
                )}
              />
              <span
                className={cn(
                  "absolute whitespace-nowrap text-[10px] leading-none",
                  align,
                  above ? "bottom-2.5" : "top-2.5",
                  marker.kind === "now" ? "font-semibold text-accent" : "text-text-muted",
                  marker.kind === "now" && "bottom-5",
                )}
              >
                {label}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-[11px] text-text-muted">{label}</dt>
      <dd className="font-data text-sm text-text-primary">{children}</dd>
    </div>
  );
}

function PositionCard({
  position,
  stale,
  now,
  closing = false,
  onClose,
}: {
  position: OpenPosition;
  stale: boolean;
  now: number;
  closing?: boolean;
  onClose?: () => void;
}) {
  const pnl = stale ? null : num(position.unrealized_pnl);
  const percent = stale ? null : num(position.unrealized_pnl_percent);
  const r = stale ? null : num(position.unrealized_r);
  const distance = stale ? null : num(position.stop_distance_percent);
  const risk = stale ? null : num(position.risk_from_here);
  const timeOpen = formatTimeOpen(position.opened_at, now);
  const source = priceSourceText(position.price, now);
  const entry = num(position.entry_price);
  const stopPrice = num(position.stop_price);
  // A stop at or beyond entry no longer risks money: hitting it gives back open profit.
  const stopLocksEntry =
    entry !== null && stopPrice !== null && (position.direction === "long" ? stopPrice >= entry : stopPrice <= entry);
  const headline = pnl ?? percent;
  return (
    <li className="rounded-control border border-border-subtle bg-surface-0 p-3" data-testid="open-position">
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm font-semibold text-text-primary">{coinLabel(position.symbol)}</span>
          <Badge variant={position.direction === "long" ? "success" : "danger"}>{position.direction === "long" ? "Long" : "Short"}</Badge>
          <Badge variant="muted">{position.strategy}</Badge>
          {timeOpen ? <span className="text-xs text-text-secondary">Open {timeOpen}</span> : null}
        </div>
        {stale ? (
          <Badge variant="stale" data-testid="open-position-stale">Price stale</Badge>
        ) : (
          <p className={cn("font-data text-sm font-semibold", tone(headline))} data-testid="open-position-pnl">
            {[pnl !== null ? formatDollars(pnl) : null, percent !== null ? signed(percent, "%") : null, r !== null ? signed(r, " R") : null]
              .filter(Boolean)
              .join(" · ")}
          </p>
        )}
      </div>
      <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-4">
        <Fact label="Entry">{formatPrice(position.entry_price)}</Fact>
        <Fact label="Current price">
          {stale ? "—" : formatPrice(position.price.value)}
          {source ? (
            <span className="block font-sans text-[11px] text-text-secondary" data-testid="open-position-price-source">{source}</span>
          ) : null}
        </Fact>
        <Fact label={position.stop_moved ? "Stop (moved)" : "Stop"}>
          {position.stop_price ? formatPrice(position.stop_price) : "None recorded"}
          {distance !== null && distance < 0 ? (
            <span className="block font-sans text-[11px] text-danger" data-testid="open-position-through-stop">
              Price is through the stop
            </span>
          ) : distance !== null ? (
            <span className="block font-sans text-[11px] text-text-secondary">
              {formatPercent(distance, 2, { alreadyPercent: true })} away
              {risk !== null ? (
                <span className="block">
                  {formatDollars(Math.abs(risk)).slice(1)} {stopLocksEntry ? "profit given back if stopped" : "at risk from here"}
                </span>
              ) : null}
            </span>
          ) : null}
        </Fact>
        <Fact label="Taken so far">
          <span className={tone(num(position.realized_pnl))}>{formatDollars(position.realized_pnl)}</span>
        </Fact>
      </dl>
      <PriceBar position={position} stale={stale} />
      {position.targets.length ? (
        <ul className="space-y-1 text-xs text-text-secondary" aria-label="Take-profits">
          {position.targets.map((target, index) => (
            <li key={`${target.label}-${index}`} className={cn(target.status === "filled" && "text-success")}>
              {targetText(target)}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-xs text-text-muted">No take-profit recorded.</p>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
        {position.can_close && onClose ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={closing}
            data-testid="dashboard-close-now"
            onClick={onClose}
          >
            {closing ? "Closing…" : "Close now"}
          </Button>
        ) : null}
        <Link href={`/journal?trade_id=${encodeURIComponent(position.trade_id)}`} className="inline-flex min-h-11 items-center text-accent hover:underline sm:min-h-0">
          Open in Journal
        </Link>
      </div>
    </li>
  );
}

type State = { data: DashboardOpenPositions | null; failed: boolean; hidden: boolean };
type Pending = { kind: "one"; position: OpenPosition } | { kind: "all" };

/** The Bot page's close request for one Dashboard position (matched by its Journal trade). */
async function closeOne(position: OpenPosition): Promise<void> {
  const trades = await api.autonomous.demoTrades();
  const trade = trades.items.find((item) => item.journal_trade_id === position.trade_id);
  if (!trade) throw new Error("This trade can't be closed from here. Use the Bot page.");
  await api.autonomous.closeDemoTrade(trade.command_id);
}

/**
 * Open positions under the P&L calendar. Polls the saved-data endpoint every 15 s while
 * the page is visible; a failed refresh keeps the rows but withholds price figures, and
 * the next tries wait longer (30 s, then 60 s) until one succeeds.
 */
export function OpenPositions({ refreshKey = 0, now }: { refreshKey?: number; now?: number }) {
  const [state, setState] = useState<State>({ data: null, failed: false, hidden: false });
  const [reloadKey, setReloadKey] = useState(0);
  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const [requested, setRequested] = useState<ReadonlySet<string>>(new Set());
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const confirm = async () => {
    if (!pending) return;
    setBusy(true);
    setSendError(null);
    try {
      const ids =
        pending.kind === "one"
          ? [pending.position.trade_id]
          : (state.data?.items ?? []).filter((p) => p.can_close).map((p) => p.trade_id);
      if (pending.kind === "one") await closeOne(pending.position);
      else await api.autonomous.closeAllDemoTrades();
      setRequested((current) => new Set([...current, ...ids]));
      setPending(null);
      setReloadKey((key) => key + 1);
    } catch (err) {
      setSendError(err instanceof Error && err.message ? err.message : "The close request could not be sent.");
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    let active = true;
    let failures = 0;
    let controller: AbortController | null = null;
    const stop = () => {
      if (timer.current !== null) clearTimeout(timer.current);
      timer.current = null;
    };
    const load = async () => {
      stop();
      controller?.abort();
      controller = new AbortController();
      const mine = controller;
      try {
        const data = await openPositionsApi.latest(mine.signal);
        if (!active || mine !== controller) return;
        failures = 0;
        setState({ data, failed: false, hidden: false });
      } catch (error) {
        if (!active || mine !== controller) return;
        // Not the owner: the section is not for this member.
        const hidden = error instanceof ApiError && error.status === 403;
        setState((current) => ({ data: current.data, failed: true, hidden }));
        if (hidden) return;
        failures += 1;
      }
      if (active && mine === controller && document.visibilityState !== "hidden") {
        // Refused or failing (rate limit, server error, offline): 30 s, then 60 s.
        const wait = Math.min(OPEN_POSITIONS_MAX_BACKOFF_MS, OPEN_POSITIONS_REFRESH_MS * 2 ** failures);
        timer.current = setTimeout(() => void load(), wait);
      }
    };
    const onVisibility = () => {
      if (document.visibilityState === "hidden") stop();
      else void load();
    };
    void load();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      active = false;
      stop();
      controller?.abort();
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [refreshKey, reloadKey]);

  if (state.hidden) return null;
  const { data, failed } = state;
  const closable = !!data && !data.sample && data.items.some((p) => p.can_close && !requested.has(p.trade_id));
  return (
    <section
      className="rounded-card border border-border-subtle bg-surface-1 p-3 sm:p-4"
      aria-label="Open positions"
      data-testid="open-positions"
    >
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <h3 className="text-section">Open positions</h3>
        {data?.sample ? (
          <Badge variant="warning" data-testid="open-positions-sample">Sample data · not a real account</Badge>
        ) : null}
        {data && failed ? <span className="text-xs text-text-muted">Couldn&apos;t refresh. Prices are on hold.</span> : null}
        {closable ? (
          <Button
            type="button"
            variant="destructive"
            size="sm"
            className="ml-auto"
            data-testid="dashboard-close-all"
            onClick={() => {
              setSendError(null);
              setPending({ kind: "all" });
            }}
          >
            Close all
          </Button>
        ) : null}
      </div>
      {!data ? (
        <p className="text-sm text-text-muted">{failed ? "Open positions unavailable." : "Loading…"}</p>
      ) : data.items.length === 0 ? (
        <p className="text-sm text-text-muted" data-testid="open-positions-empty">No open positions</p>
      ) : (
        <>
          <ul className="space-y-3">
            {data.items.map((position) => (
              <PositionCard
                key={position.trade_id}
                position={position}
                stale={failed || position.price.stale}
                now={now ?? Date.now()}
                closing={requested.has(position.trade_id)}
                onClose={
                  data.sample
                    ? undefined
                    : () => {
                        setSendError(null);
                        setPending({ kind: "one", position });
                      }
                }
              />
            ))}
          </ul>
          <p className="mt-2 text-[11px] text-text-muted">
            {data.sample ? "Sample positions and prices for the demo. " : ""}Dollar figures are before fees. R is measured against the risk at entry.
          </p>
        </>
      )}
      <ConfirmDialog
        open={pending !== null}
        title={
          pending?.kind === "one"
            ? `Close ${coinLabel(pending.position.symbol)} ${pending.position.direction} now?`
            : "Close all bot trades now?"
        }
        description={
          <>
            The bot cancels {pending?.kind === "one" ? "this trade's" : "each trade's"} take-profit orders and closes
            what is left at market with its own order on its next cycle. BloFin demo only; real money stays blocked.
          </>
        }
        confirmLabel={pending?.kind === "one" ? "Close now" : "Close all"}
        confirmVariant="destructive"
        busy={busy}
        error={sendError}
        onConfirm={() => void confirm()}
        onCancel={() => setPending(null)}
        testId="dashboard-close-confirm"
      />
    </section>
  );
}

"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { StatusBadge } from "@/components/StatusBadge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { Row, rowBadgeClass } from "@/components/ui/row";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import type { WatcherSymbolRuntimeStatus, WatcherWatchlistSlot } from "@/lib/api/types";
import { timeAgo } from "@/lib/scanner-status";

export const DEFAULT_WATCHLIST_SLOTS: WatcherWatchlistSlot[] = [
  { position: 1, symbol: "BTCUSDT", enabled: true },
  { position: 2, symbol: "ZECUSDT", enabled: true },
  { position: 3, symbol: "ETHUSDT", enabled: true },
  { position: 4, symbol: "TAOUSDT", enabled: true },
  { position: 5, symbol: "HYPEUSDT", enabled: true },
];

function problemLabel(errorState: string): string {
  if (errorState === "unsupported_contract") return "Unsupported coin";
  if (errorState === "provider_unreachable") return "Price feed unreachable";
  if (errorState === "awaiting_contract_check") return "Checking coin";
  return "Unavailable";
}

/**
 * One plain label per coin. A coin with no recent per-coin report shows no
 * label: the scanner line above says whether the bot is scanning, and the
 * per-coin rows can lag it (the worker reports one organization per cycle).
 */
function CoinStatus({ slot, status }: { slot: WatcherWatchlistSlot; status: WatcherSymbolRuntimeStatus | undefined }) {
  if (!slot.enabled) return <span className="text-text-muted">Not watched</span>;
  if (!status) return null;
  if (status.error_state) {
    return <StatusBadge label={problemLabel(status.error_state)} tone="warn" className={rowBadgeClass} />;
  }
  return (
    <>
      <StatusBadge label="Scanned" tone="healthy" className={rowBadgeClass} />
      {status.observed_at ? <span>{timeAgo(status.observed_at)}</span> : null}
    </>
  );
}

/** Coins (upper case) mapped to whether any of their strategies is switched on. */
export type StrategyCoverage = ReadonlyMap<string, boolean>;

/** One plain warning per watched coin that no enabled strategy covers. */
export function coverageWarnings(slots: readonly WatcherWatchlistSlot[], coverage: StrategyCoverage | null): string[] {
  if (!coverage) return [];
  const symbols = [...new Set(slots.filter((s) => s.enabled).map((s) => s.symbol.trim().toUpperCase()))];
  return symbols.flatMap((symbol) => {
    if (!symbol || coverage.get(symbol)) return [];
    return coverage.has(symbol)
      ? [`All strategies for ${symbol} are off — nothing will be scanned or traded.`]
      : [`No strategies for ${symbol} yet — nothing will be scanned or traded.`];
  });
}

/** Saved coins that a save would drop, and slot numbers it would leave empty. */
export function removalsOnSave(saved: readonly WatcherWatchlistSlot[], next: readonly WatcherWatchlistSlot[]) {
  const kept = new Set(next.map((s) => s.symbol.trim().toUpperCase()).filter(Boolean));
  const removed = [...new Set(saved.map((s) => s.symbol.trim().toUpperCase()))].filter((s) => s && !kept.has(s));
  const empty = next.filter((s) => !s.symbol.trim()).map((s) => s.position);
  return { removed, empty };
}

function moveSlot(slots: WatcherWatchlistSlot[], index: number, direction: -1 | 1) {
  const next = index + direction;
  if (next < 0 || next >= slots.length) return slots;
  const copy = slots.slice();
  const current = copy[index];
  const neighbor = copy[next];
  if (!current || !neighbor) return slots;
  copy[index] = { ...neighbor, position: current.position };
  copy[next] = { ...current, position: neighbor.position };
  return copy.map((slot, slotIndex) => ({ ...slot, position: slotIndex + 1 }));
}

export function WatcherWatchlistEditor({
  slots,
  statuses,
  saving = false,
  configurationRevision = 0,
  staleAfterSeconds = 90,
  message = null,
  loadState = "ready",
  coverage = null,
  onRetry,
  onChange,
  onSave,
}: {
  /** Which coins have strategies; null when unknown (no warning is shown). */
  coverage?: StrategyCoverage | null;
  slots: WatcherWatchlistSlot[];
  statuses: WatcherSymbolRuntimeStatus[];
  saving?: boolean;
  configurationRevision?: number;
  staleAfterSeconds?: number;
  message?: string | null;
  /** The saved configuration: loading shows a skeleton, error offers Retry. */
  loadState?: "loading" | "error" | "ready";
  onRetry?: () => void;
  onChange: (slots: WatcherWatchlistSlot[]) => void;
  onSave: () => void;
}) {
  const [, setExpiryTick] = useState(0);
  const statusBySymbol = new Map(statuses.filter((row) => {
    const age = row.observed_at ? Date.now() - Date.parse(row.observed_at) : Number.NaN;
    return row.configuration_revision === configurationRevision && age >= 0 && age < staleAfterSeconds * 1000;
  }).map((row) => [row.symbol.trim().toUpperCase(), row]));

  // One local timer expires displayed rows even when the network poll is stalled.
  // Replace it on every render so refreshed observations and edited slots own it.
  useEffect(() => {
    const deadlines = slots.flatMap((slot) => {
      const row = statusBySymbol.get(slot.symbol.trim().toUpperCase());
      return row?.enabled === slot.enabled && row.observed_at
        ? [Date.parse(row.observed_at) + staleAfterSeconds * 1000]
        : [];
    });
    const nextExpiry = Math.min(...deadlines);
    if (!Number.isFinite(nextExpiry)) return;
    const timer = setTimeout(
      () => setExpiryTick((tick) => tick + 1),
      Math.min(2147483647, Math.max(0, nextExpiry - Date.now())),
    );
    return () => clearTimeout(timer);
  });

  return (
    <Card data-testid="watcher-watchlist">
      <CardHeader>
        <CardTitle className="text-base">Coins the bot watches</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        {loadState === "loading" ? (
          <div className="space-y-2" data-testid="watchlist-loading" aria-busy="true">
            {[0, 1, 2, 3, 4].map((key) => (
              <Skeleton key={key} className="h-10 w-full" />
            ))}
          </div>
        ) : null}
        {loadState === "error" ? (
          <div className="flex items-center gap-3 text-sm text-text-secondary" role="alert">
            Couldn&apos;t load.
            {onRetry ? (
              <Button type="button" variant="outline" size="sm" onClick={onRetry}>
                Retry
              </Button>
            ) : null}
          </div>
        ) : null}
        {loadState !== "ready" ? null : slots.map((slot, index) => {
          const found = statusBySymbol.get(slot.symbol.trim().toUpperCase());
          const status = found?.enabled === slot.enabled ? found : undefined;
          return (
            <Row
              key={slot.position}
              className="border-b border-border pb-3 sm:grid-cols-[3.5rem_auto_minmax(0,1fr)_auto]"
              data-testid={`watchlist-slot-${slot.position}`}
              label={<span className="text-xs">Slot {slot.position}</span>}
              value={
                <div className="flex flex-wrap items-baseline gap-2">
                  <Input
                    aria-label={`Symbol for slot ${slot.position}`}
                    value={slot.symbol}
                    disabled={saving}
                    className="w-36"
                    onChange={(event) => {
                      const next = slots.slice();
                      const current = next[index];
                      if (!current) return;
                      next[index] = { ...current, symbol: event.target.value.toUpperCase() };
                      onChange(next);
                    }}
                  />
                  <label className="flex items-baseline gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={slot.enabled}
                      disabled={saving}
                      aria-label={`Enable slot ${slot.position}`}
                      onChange={(event) => {
                        const next = slots.slice();
                        const current = next[index];
                        if (!current) return;
                        next[index] = { ...current, enabled: event.target.checked };
                        onChange(next);
                      }}
                    />
                    {slot.enabled ? "Enabled" : "Disabled"}
                  </label>
                </div>
              }
              meta={
                <span
                  className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-zinc-300"
                  data-testid={`watchlist-status-${slot.position}`}
                >
                  <CoinStatus slot={slot} status={status} />
                </span>
              }
              action={
                <>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    aria-label={`Move slot ${slot.position} up`}
                    disabled={saving || index === 0}
                    onClick={() => onChange(moveSlot(slots, index, -1))}
                  >
                    Up
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    aria-label={`Move slot ${slot.position} down`}
                    disabled={saving || index === slots.length - 1}
                    onClick={() => onChange(moveSlot(slots, index, 1))}
                  >
                    Down
                  </Button>
                </>
              }
            />
          );
        })}
        {loadState === "ready" && coverageWarnings(slots, coverage).length > 0 ? (
          <ul className="space-y-1 rounded-control border border-warning-border bg-warning-muted p-3 text-sm text-warning" data-testid="watchlist-coverage-warnings">
            {coverageWarnings(slots, coverage).map((warning) => (
              <li key={warning}>{warning}</li>
            ))}
          </ul>
        ) : null}
        {loadState === "ready" ? (
          <div className="flex items-center gap-3">
            <Button type="button" onClick={onSave} disabled={saving} data-testid="watchlist-save">
              {saving ? "Saving…" : "Save watchlist"}
            </Button>
            {message ? <p className="text-xs text-text-muted">{message}</p> : null}
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

export function WatcherWatchlistSection() {
  const [slots, setSlots] = useState<WatcherWatchlistSlot[]>([]);
  const [revision, setRevision] = useState<number | null>(null);
  const [statuses, setStatuses] = useState<WatcherSymbolRuntimeStatus[]>([]);
  const [staleAfter, setStaleAfter] = useState(90);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [loadState, setLoadState] = useState<"loading" | "error" | "ready">("loading");
  const [savedSlots, setSavedSlots] = useState<WatcherWatchlistSlot[]>([]);
  const [coverage, setCoverage] = useState<StrategyCoverage | null>(null);
  const [confirming, setConfirming] = useState(false);
  const generation = useRef(0);
  const refreshRequest = useRef<number | null>(null);
  const pollRequest = useRef<number | null>(null);
  const mounted = useRef(false);
  const savingRef = useRef(false);

  const refresh = useCallback(async () => {
    const request = ++generation.current;
    refreshRequest.current = request;
    pollRequest.current = null;
    try {
      const [config, status] = await Promise.all([
        api.watcherWatchlist.configuration(), api.watcherWatchlist.status().catch(() => null),
      ]);
      if (!mounted.current || request !== generation.current) return;
      setSlots(config.slots);
      setSavedSlots(config.slots);
      setRevision(config.revision);
      setStatuses(status?.configuration_revision === config.revision ? status.symbols : []);
      if (status) setStaleAfter(status.stale_after_seconds);
      setLoadState("ready");
      return status !== null;
    } finally {
      if (refreshRequest.current === request) refreshRequest.current = null;
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    void refresh().catch(() => {
      if (mounted.current) setLoadState("error");
    });
    // Leave capacity in the shared 120/hour read quota for configuration and saves.
    const timer = setInterval(() => {
      if (savingRef.current || refreshRequest.current !== null || pollRequest.current !== null) return;
      const request = ++generation.current;
      pollRequest.current = request;
      void api.watcherWatchlist.status().then((status) => {
        if (mounted.current && request === generation.current) {
          setStatuses(status.symbols);
          setStaleAfter(status.stale_after_seconds);
        }
      }).catch(() => {
        if (mounted.current && request === generation.current) setStatuses([]);
      }).finally(() => {
        if (pollRequest.current === request) pollRequest.current = null;
      });
    }, 60000);
    return () => {
      mounted.current = false;
      clearInterval(timer);
    };
  }, [refresh]);

  useEffect(() => {
    // Strategies per coin, so a watched coin nothing trades is called out. Unknown on failure.
    let live = true;
    void api.strategyBrain
      .overview({ since: new Date().toISOString() })
      .then((view) => {
        const coverage = new Map<string, boolean>();
        for (const s of view.strategies) {
          const symbol = s.spec.symbol.trim().toUpperCase();
          coverage.set(symbol, (coverage.get(symbol) ?? false) || s.enabled);
        }
        if (live) setCoverage(coverage);
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);

  const save = () => {
    if (revision === null || savingRef.current) return;
    setConfirming(false);
    savingRef.current = true;
    setSaving(true);
    ++generation.current;
    pollRequest.current = null;
    setStatuses([]);
    setMessage(null);
    void api.watcherWatchlist
      .replace(slots.map((slot) => ({ symbol: slot.symbol, enabled: slot.enabled })), revision)
      .then(async () => {
        await refresh();
        if (mounted.current) setMessage("Saved.");
      })
      .catch(() => {
        if (mounted.current) setMessage("Couldn't save. Try again.");
      })
      .finally(() => {
        savingRef.current = false;
        if (mounted.current) setSaving(false);
      });
  };
  const removals = removalsOnSave(savedSlots, slots);

  return (
    <>
      <WatcherWatchlistEditor
        slots={slots}
        statuses={statuses}
        configurationRevision={revision ?? -1}
        staleAfterSeconds={staleAfter}
        saving={saving || revision === null}
        message={message}
        loadState={loadState}
        coverage={coverage}
        onRetry={() => {
          setLoadState("loading");
          void refresh().catch(() => {
            if (mounted.current) setLoadState("error");
          });
        }}
        onChange={setSlots}
        onSave={() => {
          // Dropping a coin or leaving a slot empty is asked about first.
          if (removals.removed.length > 0 || removals.empty.length > 0) setConfirming(true);
          else save();
        }}
      />
      <ConfirmDialog
        open={confirming}
        title={removals.removed.length > 0 ? "Remove coins from the watchlist?" : "Save an empty slot?"}
        description={
          <>
            {removals.removed.length > 0 ? (
              <p>The bot will stop watching and trading {removals.removed.join(", ")}.</p>
            ) : null}
            {removals.empty.length > 0 ? (
              <p>
                {removals.empty.length === 1 ? "Slot" : "Slots"} {removals.empty.join(", ")} will have no coin.
              </p>
            ) : null}
          </>
        }
        confirmLabel="Save watchlist"
        confirmVariant="destructive"
        onConfirm={save}
        onCancel={() => setConfirming(false)}
        testId="watchlist-remove-confirm"
      />
    </>
  );
}

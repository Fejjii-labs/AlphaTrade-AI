"use client";

import { useEffect, useState } from "react";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { StatusTone } from "@/components/ui/status-tile";
import { useAuth } from "@/contexts/AuthContext";
import { useGuestSandbox } from "@/hooks/useGuestSandbox";
import { api } from "@/lib/api";
import type { PriceSourceView } from "@/lib/api/types";
import { priceSourceStatus, priceSourceSwitchText } from "@/lib/price-source";
import { cn } from "@/lib/utils";

/** Refresh while the page is visible; paused while the tab is hidden. */
export const PRICE_SOURCE_REFRESH_MS = 30_000;

const DOT: Record<StatusTone, string> = {
  ok: "bg-success",
  warn: "bg-warning",
  down: "bg-danger",
  unknown: "bg-text-muted",
};

/**
 * Compact "Price source" status: Binance, or the Bybit backup, why and since when, and
 * the last few switches. Presentational, so the dashboard strip can include it later.
 */
export function PriceSourceStatus({ view, failed = false, now }: { view: PriceSourceView | null; failed?: boolean; now?: number }) {
  const status = priceSourceStatus(view, now, { failed });
  const switches = failed ? [] : (view?.switches ?? []);
  return (
    <div className="space-y-3" data-testid="price-source" data-tone={status.tone}>
      {view?.simulation ? (
        <p className="text-xs font-medium text-warning" data-testid="price-source-simulation">
          Simulation · sample data, not real
        </p>
      ) : null}
      <div className="space-y-0.5" role="status">
        <p className="flex items-center gap-2 text-sm text-text-primary" data-testid="price-source-now">
          <span aria-hidden className={cn("size-2 shrink-0 rounded-full", DOT[status.tone])} />
          {status.text}
        </p>
        {status.detail ? <p className="pl-4 text-xs text-text-muted">{status.detail}</p> : null}
      </div>
      {switches.length ? (
        <div className="space-y-1" data-testid="price-source-switches">
          <p className="text-xs font-medium text-text-muted">Recent switches</p>
          <ul className="space-y-0.5 text-xs text-text-muted">
            {switches.map((item) => (
              <li key={`${item.at}-${item.to_source}`}>{priceSourceSwitchText(item)}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

/** Bot page card: owner only (a guest sandbox sees a labelled sample). Read-only. */
export function PriceSourceCard() {
  const { membershipRole } = useAuth();
  const { isGuest } = useGuestSandbox();
  if (membershipRole !== "owner" && !isGuest) return null;
  return (
    <Card id="price-source" className="scroll-mt-4">
      <CardHeader>
        <CardTitle>Price source</CardTitle>
      </CardHeader>
      <CardContent>
        <PriceSourceBody />
      </CardContent>
    </Card>
  );
}

interface PriceSourceLoad {
  loaded: boolean;
  failed: boolean;
  view: PriceSourceView | null;
}

/** Loads now, then every 30 s while visible. A failed read clears the old answer. */
function usePriceSource(): PriceSourceLoad {
  const [state, setState] = useState<PriceSourceLoad>({ loaded: false, failed: false, view: null });
  useEffect(() => {
    let active = true;
    let generation = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const stop = () => {
      if (timer !== undefined) clearTimeout(timer);
      timer = undefined;
    };
    const load = async () => {
      stop();
      const mine = ++generation;
      let next: PriceSourceLoad;
      try {
        next = { loaded: true, failed: false, view: await api.autonomous.priceSource() };
      } catch {
        next = { loaded: true, failed: true, view: null };
      }
      if (!active || mine !== generation) return;
      setState(next);
      if (document.visibilityState !== "hidden") timer = setTimeout(() => void load(), PRICE_SOURCE_REFRESH_MS);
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
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);
  return state;
}

function PriceSourceBody() {
  const { loaded, failed, view } = usePriceSource();
  if (!loaded) return <p className="text-sm text-text-muted">Loading…</p>;
  return <PriceSourceStatus view={view} failed={failed} />;
}

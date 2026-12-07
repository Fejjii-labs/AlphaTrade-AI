"use client";

import { useCallback } from "react";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { StatusTone } from "@/components/ui/status-tile";
import { useAuth } from "@/contexts/AuthContext";
import { useAsyncData } from "@/hooks/useAsyncData";
import { useGuestSandbox } from "@/hooks/useGuestSandbox";
import { api } from "@/lib/api";
import type { PriceSourceView } from "@/lib/api/types";
import { priceSourceStatus, priceSourceSwitchText } from "@/lib/price-source";
import { cn } from "@/lib/utils";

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
export function PriceSourceStatus({ view, now }: { view: PriceSourceView | null; now?: number }) {
  const status = priceSourceStatus(view, now);
  const switches = view?.switches ?? [];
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

function PriceSourceBody() {
  const loader = useCallback(() => api.autonomous.priceSource(), []);
  const { data, loading, error } = useAsyncData<PriceSourceView>(loader, []);
  if (loading) return <p className="text-sm text-text-muted">Loading…</p>;
  // An unreadable answer is "Unknown", never a guess.
  return <PriceSourceStatus view={error ? null : (data ?? null)} />;
}

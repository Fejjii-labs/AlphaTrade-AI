"use client";

import Link from "next/link";
import { useCallback, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { useAuth } from "@/contexts/AuthContext";
import { useAsyncData } from "@/hooks/useAsyncData";
import { useGuestSandbox } from "@/hooks/useGuestSandbox";
import { api, ApiError } from "@/lib/api";
import type { DemoCloseTrade } from "@/lib/api/types";

import { OpenBotTradesSimulation } from "./OpenBotTradesSimulation";

/** What the owner sees for a trade's close request, in words. */
export function closeStatusText(trade: DemoCloseTrade): string | null {
  if (trade.close_status === "requested") return "Closing: waiting for the next bot cycle";
  if (trade.close_status === "sent") return "Closing: the bot's close order is on BloFin";
  if (trade.close_status === "refused") {
    return "Close refused: the bot cannot explain this position. Clear the hold, then try again.";
  }
  return null;
}

function side(trade: DemoCloseTrade): string {
  return trade.direction.toLowerCase() === "short" ? "short" : "long";
}

type Pending = { kind: "one"; trade: DemoCloseTrade } | { kind: "all" };

/**
 * The bot's open BloFin demo ladder trades, with "Close now" per trade and "Close all
 * bot trades". Owner only; the guest demo gets a local simulation (OpenBotTradesSimulation). The bot closes the position with
 * its own reduce-only order on its next cycle, so the journal and BloFin reconcile.
 */
export function OpenBotTrades() {
  const { membershipRole } = useAuth();
  const { isGuest } = useGuestSandbox();
  // The demo shows a simulation on sample trades; it never reads or closes real ones.
  if (isGuest) return <OpenBotTradesSimulation />;
  if (membershipRole !== "owner") return null;
  return (
    <Card id="open-bot-trades" className="scroll-mt-4">
      <CardHeader>
        <CardTitle>Open bot trades</CardTitle>
      </CardHeader>
      <CardContent>
        <OpenBotTradesList />
      </CardContent>
    </Card>
  );
}

function OpenBotTradesList() {
  const loader = useCallback(() => api.autonomous.demoTrades(), []);
  const { data, loading, error, reload } = useAsyncData(loader, []);
  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);

  const confirm = async () => {
    if (!pending) return;
    setBusy(true);
    setSendError(null);
    try {
      if (pending.kind === "one") await api.autonomous.closeDemoTrade(pending.trade.command_id);
      else await api.autonomous.closeAllDemoTrades();
      setPending(null);
      await reload();
    } catch (err) {
      setSendError(err instanceof ApiError ? err.message : "The close request could not be sent.");
    } finally {
      setBusy(false);
    }
  };

  if (loading) return <p className="text-sm text-text-muted">Loading…</p>;
  if (error || !data) return <p className="text-sm text-text-muted">Open bot trades unavailable.</p>;
  if (!data.enabled) {
    return <p className="text-sm text-text-muted">Close now is off: the bot does not manage demo exits.</p>;
  }
  if (!data.items.length) return <p className="text-sm text-text-muted">No open bot trades.</p>;
  const closable = data.items.some((t) => t.close_status === "none" || t.close_status === "refused");
  return (
    <div className="space-y-3" data-testid="open-bot-trades">
      <ul className="divide-y divide-border-subtle text-sm">
        {data.items.map((trade) => {
          const status = closeStatusText(trade);
          const closing = trade.close_status === "requested" || trade.close_status === "sent";
          return (
            <li key={trade.command_id} className="flex min-h-11 flex-wrap items-center justify-between gap-2 py-1">
              <div>
                <Link className="hover:text-accent" href={`/journal?trade_id=${encodeURIComponent(trade.journal_trade_id)}`}>
                  {trade.symbol} · {side(trade) === "short" ? "Short" : "Long"}
                </Link>
                {status ? (
                  <p className={trade.close_status === "refused" ? "text-xs text-danger" : "text-xs text-text-muted"}>
                    {status}
                  </p>
                ) : null}
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={closing}
                data-testid={`close-now-${trade.command_id}`}
                onClick={() => {
                  setSendError(null);
                  setPending({ kind: "one", trade });
                }}
              >
                {closing ? "Closing…" : "Close now"}
              </Button>
            </li>
          );
        })}
      </ul>
      <Button
        type="button"
        variant="destructive"
        size="sm"
        disabled={!closable}
        data-testid="close-all-bot-trades"
        onClick={() => {
          setSendError(null);
          setPending({ kind: "all" });
        }}
      >
        Close all bot trades
      </Button>
      <ConfirmDialog
        open={pending !== null}
        title={
          pending?.kind === "one"
            ? `Close ${pending.trade.symbol} ${side(pending.trade)} now?`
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
        testId="close-now-confirm"
      />
    </div>
  );
}

"use client";

import { useEffect, useRef, useState } from "react";
// Deliberately no "@/lib/api" import: the simulation makes no request (a test checks this file).

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";

/**
 * Demo only: "Close now" / "Close all bot trades" on made-up open trades. Everything happens
 * in this component's state; no request is made, so nothing reaches an exchange or the bot.
 */
export const CLOSE_SIMULATION_NOTE =
  "Simulation with sample trades. In the real app the bot closes the position with its own order on its next cycle. " +
  "Nothing is sent from the demo.";

/** How long the simulated "next bot cycle" takes before a trade shows as closed. */
export const SIMULATED_CYCLE_MS = 1500;

type SimStatus = "open" | "closing" | "closed";
type SimTrade = { id: string; coin: string; side: "Long" | "Short"; strategy: string; openR: string; status: SimStatus };

const SAMPLE_TRADES: SimTrade[] = [
  { id: "sim-btc", coin: "BTC", side: "Long", strategy: "Nested Continuation 1h", openR: "+0.6R", status: "open" },
  { id: "sim-tao", coin: "TAO", side: "Short", strategy: "D-line 30m", openR: "-0.2R", status: "open" },
];

type Pending = { kind: "one"; trade: SimTrade } | { kind: "all" };

const STATUS_TEXT: Record<SimStatus, string | null> = {
  open: null,
  closing: "Closing: waiting for the next bot cycle (simulation)",
  closed: "Closed at market by the bot (simulation)",
};

export function OpenBotTradesSimulation() {
  const [trades, setTrades] = useState<SimTrade[]>(SAMPLE_TRADES);
  const [pending, setPending] = useState<Pending | null>(null);
  const timers = useRef<ReturnType<typeof setTimeout>[]>([]);
  const firstClose = useRef<HTMLButtonElement>(null);
  useEffect(() => () => timers.current.forEach(clearTimeout), []);

  const close = (ids: string[]) => {
    const set = (status: SimStatus) =>
      setTrades((list) => list.map((t) => (ids.includes(t.id) && t.status !== "closed" ? { ...t, status } : t)));
    set("closing");
    timers.current.push(
      setTimeout(
        () => setTrades((list) => list.map((t) => (ids.includes(t.id) && t.status === "closing" ? { ...t, status: "closed" } : t))),
        SIMULATED_CYCLE_MS,
      ),
    );
  };

  const reset = () => {
    timers.current.forEach(clearTimeout);
    timers.current = [];
    setTrades(SAMPLE_TRADES);
    requestAnimationFrame(() => firstClose.current?.focus());
  };

  const confirm = () => {
    if (!pending) return;
    close(pending.kind === "one" ? [pending.trade.id] : trades.filter((t) => t.status === "open").map((t) => t.id));
    setPending(null);
  };

  const anyOpen = trades.some((t) => t.status === "open");
  const allClosed = trades.every((t) => t.status === "closed");
  return (
    <Card id="open-bot-trades" className="scroll-mt-4" data-testid="open-bot-trades-simulation">
      <CardHeader>
        <CardTitle>Open bot trades (sample)</CardTitle>
        <CardDescription>{CLOSE_SIMULATION_NOTE}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <ul className="divide-y divide-border-subtle text-sm">
          {trades.map((trade) => {
            const status = STATUS_TEXT[trade.status];
            return (
              <li key={trade.id} className="flex min-h-11 flex-wrap items-center justify-between gap-2 py-1">
                <div>
                  <p className="text-text-primary">
                    {trade.coin} · {trade.side} <span className="text-text-muted">· {trade.strategy} · {trade.openR} open</span>
                  </p>
                  <p role="status" className="text-xs text-text-muted" data-testid={`sim-status-${trade.id}`}>
                    {status}
                  </p>
                </div>
                <Button
                  ref={trade.id === SAMPLE_TRADES[0]!.id ? firstClose : undefined}
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={trade.status !== "open"}
                  data-testid={`close-now-${trade.id}`}
                  onClick={() => setPending({ kind: "one", trade })}
                >
                  {trade.status === "closing" ? "Closing…" : trade.status === "closed" ? "Closed" : "Close now"}
                </Button>
              </li>
            );
          })}
        </ul>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="destructive"
            size="sm"
            disabled={!anyOpen}
            data-testid="close-all-bot-trades"
            onClick={() => setPending({ kind: "all" })}
          >
            Close all bot trades
          </Button>
          {allClosed ? (
            <Button type="button" variant="ghost" size="sm" data-testid="sim-reset" onClick={reset}>
              Reset the sample
            </Button>
          ) : null}
        </div>
        <ConfirmDialog
          open={pending !== null}
          title={
            pending?.kind === "one"
              ? `Close ${pending.trade.coin} ${pending.trade.side.toLowerCase()} now?`
              : "Close all bot trades now?"
          }
          description={
            <>
              The bot cancels {pending?.kind === "one" ? "this trade's" : "each trade's"} take-profit orders and closes what
              is left at market with its own order on its next cycle. This is a simulation: nothing is sent.
            </>
          }
          confirmLabel={pending?.kind === "one" ? "Close now" : "Close all"}
          confirmVariant="destructive"
          onConfirm={confirm}
          onCancel={() => setPending(null)}
          testId="close-now-confirm"
        />
      </CardContent>
    </Card>
  );
}

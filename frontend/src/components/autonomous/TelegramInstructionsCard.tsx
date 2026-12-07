"use client";

import { useCallback } from "react";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useAuth } from "@/contexts/AuthContext";
import { useAsyncData } from "@/hooks/useAsyncData";
import { useGuestSandbox } from "@/hooks/useGuestSandbox";
import { api } from "@/lib/api";
import type { TelegramAlertItem, TelegramInstructionItem, TelegramInstructionsView } from "@/lib/api/types";

const STATE_WORDS: Record<TelegramInstructionItem["state"], string> = {
  watching: "Watching",
  triggered: "Triggered",
  entered: "Entered",
  skipped: "Skipped",
  refused: "Not armed",
  expired: "Expired",
  cancelled: "Cancelled",
  closed: "Closed",
  failed: "Failed",
};

/** What the row's state line says, with the reason and the entry latency when known. */
export function instructionStateText(item: TelegramInstructionItem): string {
  const base = STATE_WORDS[item.state];
  if (item.state === "entered" && typeof item.latency_ms === "number") {
    if (item.route === "venue") return `Filled on BloFin in ${item.latency_ms} ms`;
    return `${base} in ${(item.latency_ms / 1000).toFixed(1)} s`;
  }
  return item.reason ? `${base}: ${item.reason}` : base;
}

const ALERT_STATE_WORDS: Record<TelegramAlertItem["state"], string> = {
  watching: "Watching",
  sent: "Sent",
  expired: "Expired",
  cancelled: "Cancelled",
  failed: "Stopped",
};

/** An alert's state line: how often, and how many messages a repeating one has sent. */
export function alertStateText(alert: TelegramAlertItem): string {
  const base = ALERT_STATE_WORDS[alert.state];
  const cadence = alert.repeat ? "every time" : "once";
  const sent = alert.repeat && alert.sent > 0 ? ` · sent ${alert.sent}×` : "";
  return `${base} · ${cadence}${sent}`;
}

/** Where a level waits: resting on BloFin as a trigger order, or watched by the bot. */
export function instructionRouteText(item: TelegramInstructionItem): string | null {
  if (item.route === "venue") return "on BloFin";
  if (item.route === "bot") return "watched by bot";
  return null;
}

/**
 * Read-only list of the owner's Telegram trade instructions (BloFin demo). In the
 * "Try the demo" sandbox it shows the sandbox's sample instructions and a sample
 * Telegram exchange, labelled as a simulation.
 */
export function TelegramInstructionsCard() {
  const { membershipRole } = useAuth();
  const { isGuest } = useGuestSandbox();
  if (membershipRole !== "owner" && !isGuest) return null;
  return (
    <Card id="telegram-instructions" className="scroll-mt-4">
      <CardHeader>
        <CardTitle>Telegram instructions</CardTitle>
      </CardHeader>
      <CardContent>
        <TelegramInstructionsBody />
      </CardContent>
    </Card>
  );
}

function TelegramInstructionsBody() {
  const loader = useCallback(() => api.autonomous.telegramInstructions(), []);
  const { data, loading, error } = useAsyncData<TelegramInstructionsView>(loader, []);
  if (loading) return <p className="text-sm text-text-muted">Loading…</p>;
  if (error || !data) return <p className="text-sm text-text-muted">Telegram instructions unavailable.</p>;
  const alerts = data.alerts ?? [];
  return (
    <div className="space-y-4" data-testid="telegram-instructions">
      {data.simulation ? (
        <p className="text-xs font-medium text-warning" data-testid="telegram-instructions-simulation">
          Simulation · sample data, not real trades
        </p>
      ) : null}
      {data.items.length === 0 && alerts.length > 0 ? null : data.items.length === 0 ? (
        <p className="text-sm text-text-muted">
          {data.enabled
            ? "No Telegram instructions yet. Send one from your bound Telegram chat, e.g. “long ETH now sl 3120”."
            : "Telegram trade instructions are off."}
        </p>
      ) : (
        <ul className="divide-y divide-border-subtle text-sm">
          {data.items.map((item) => (
            <li key={item.id} className="space-y-0.5 py-2" data-testid={`telegram-instruction-${item.id}`}>
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <span className="font-medium">
                  {item.coin} {item.side === "short" ? "short" : "long"} · {item.entry}
                  {instructionRouteText(item) ? (
                    <span className="ml-2 text-xs font-normal text-text-muted" data-testid="telegram-instruction-route">
                      {instructionRouteText(item)}
                    </span>
                  ) : null}
                </span>
                <span className={item.state === "skipped" || item.state === "refused" ? "text-xs text-danger" : "text-xs text-text-muted"}>
                  {instructionStateText(item)}
                </span>
              </div>
              <p className="text-xs text-text-muted">
                Stop {item.stop}
                {item.targets.length ? ` · TP ${item.targets.join(" / ")}` : ""}
                {item.conditions.length ? ` · only if ${item.conditions.join(", ")}` : ""}
              </p>
            </li>
          ))}
        </ul>
      )}
      {alerts.length ? (
        <div className="space-y-1" data-testid="telegram-alerts">
          <p className="text-xs font-medium text-text-muted">Alerts · notify only, never trade</p>
          <ul className="divide-y divide-border-subtle text-sm">
            {alerts.map((alert) => (
              <li
                key={alert.id}
                className="flex flex-wrap items-baseline justify-between gap-2 py-2"
                data-testid={`telegram-alert-${alert.id}`}
              >
                <span className="font-medium">🔔 {alert.watch}</span>
                <span className="text-xs text-text-muted">{alertStateText(alert)}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : data.alerts_enabled && !data.simulation ? (
        <p className="text-xs text-text-muted">
          No alerts yet. Try “tell me when SOL hits 145” in your bound Telegram chat.
        </p>
      ) : null}
      {data.example.length ? (
        <div className="space-y-2" data-testid="telegram-example">
          <p className="text-xs font-medium text-text-muted">Example Telegram exchange (simulation)</p>
          {data.example.map((line, index) => (
            <div
              key={index}
              className={line.speaker === "owner" ? "ml-auto max-w-[85%] rounded bg-accent/10 p-2 text-xs" : "max-w-[85%] rounded bg-surface-muted p-2 text-xs"}
            >
              <p className="whitespace-pre-line">{line.text}</p>
              {line.button ? (
                <span className="mt-1 inline-block rounded border border-border-subtle px-2 py-0.5">{line.button}</span>
              ) : null}
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

import { Send } from "lucide-react";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import samples from "@/lib/guest-demo/telegram-samples.json";

/**
 * Demo only: the Telegram messages the bot sends for one made-up trade, written by the live
 * formatters (backend/src/app/services/guest_demo_telegram_sample.py). Nothing is sent.
 * Separate from the Bot page's "Telegram instructions" sample, which shows messages the owner
 * sends to the bot; this shows the trade updates the bot sends to the owner.
 */
export type TelegramSample = { kind: "opened" | "target" | "stop" | "runner" | "closed"; at: string; text: string };

export const TELEGRAM_SAMPLES = samples as TelegramSample[];

export const TELEGRAM_SAMPLE_INTRO =
  "Sample data: a made-up trade, shown with the exact messages the bot sends on Telegram when a trade opens, " +
  "a target fills, the stop moves and the trade closes, with the result in dollars next to every R. Nothing is sent from the demo.";

const KIND_LABEL: Record<TelegramSample["kind"], string> = {
  opened: "Trade opened",
  target: "Take-profit filled",
  stop: "Stop moved",
  runner: "Runner closed",
  closed: "Trade closed",
};

export function TelegramSamplePreview() {
  return (
    <Card data-testid="telegram-sample-preview">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Send className="h-4 w-4 text-accent" aria-hidden="true" />
          Telegram trade messages (sample)
        </CardTitle>
        <CardDescription>{TELEGRAM_SAMPLE_INTRO}</CardDescription>
      </CardHeader>
      <CardContent>
        <ol className="max-w-md space-y-3" aria-label="Sample Telegram messages, oldest first">
          {TELEGRAM_SAMPLES.map((message, index) => (
            <li key={index} data-testid="telegram-sample-message">
              <p className="text-caption mb-1 text-text-muted">{KIND_LABEL[message.kind]}</p>
              <div className="whitespace-pre-line rounded-card rounded-tl-sm border border-border-subtle bg-surface-2 px-3 py-2 text-sm text-text-primary">
                {message.text}
              </div>
            </li>
          ))}
        </ol>
      </CardContent>
    </Card>
  );
}

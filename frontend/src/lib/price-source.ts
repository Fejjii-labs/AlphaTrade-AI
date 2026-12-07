import type { StatusTone } from "@/components/ui/status-tile";
import type { PriceSourceReason, PriceSourceState, PriceSourceSwitch, PriceSourceView } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";
import { timeAgo } from "@/lib/scanner-status";

const SOURCE_WORDS: Record<PriceSourceState, string> = {
  binance: "Binance",
  bybit: "Bybit (backup)",
  mixed: "Some coins on Bybit (backup)",
  paused: "Paused",
};

const REASON_WORDS: Record<PriceSourceReason, string> = {
  banned: "Binance blocked this server",
  rate_limited: "Binance limited requests",
  unreachable: "Binance could not be reached",
  recovered: "Binance working again",
  restart: "Bot restarted",
};

export interface PriceSourceStatusText {
  tone: StatusTone;
  /** One plain line, e.g. "Bybit (backup)". */
  text: string;
  /** Why and since when, e.g. "Binance blocked this server · since Dec 7, 00:30". */
  detail?: string;
}

export function priceSourceReasonText(reason: PriceSourceReason | null | undefined): string | null {
  return reason ? REASON_WORDS[reason] : null;
}

/** The status line for the Bot page (and later the dashboard strip). Never a raw code. */
export function priceSourceStatus(view: PriceSourceView | null | undefined, now: number = Date.now()): PriceSourceStatusText {
  if (!view || view.state === "unknown") {
    return {
      tone: "unknown",
      text: "Unknown",
      detail: view?.checked_at
        ? `The bot has not reported its price source since ${timeAgo(view.checked_at, now)}.`
        : "The bot has not reported its price source yet.",
    };
  }
  const parts: string[] = [];
  const reason = priceSourceReasonText(view.reason);
  if (view.state !== "binance" && reason) parts.push(reason);
  if (view.state === "paused") parts.push("no backup is set up, so the bot is not reading prices");
  if (view.since) parts.push(`since ${formatDateTime(view.since)}`);
  const detail = parts.length ? parts.join(" · ") : undefined;
  if (view.state === "mixed") {
    const coins = view.backup_coins ?? [];
    const text = coins.length
      ? `Bybit (backup) for ${coins.join(", ")} · Binance for the other coins`
      : SOURCE_WORDS.mixed;
    return { tone: "warn", text, detail };
  }
  const tone: StatusTone = view.state === "binance" ? "ok" : view.state === "paused" ? "down" : "warn";
  return { tone, text: SOURCE_WORDS[view.state], detail };
}

/** "Dec 7, 2026, 00:30 · Binance → Bybit (backup) · Binance blocked this server". */
export function priceSourceSwitchText(item: PriceSourceSwitch): string {
  const coins = item.coins?.length ? ` (${item.coins.join(", ")})` : "";
  const reason = priceSourceReasonText(item.reason);
  const move = `${SOURCE_WORDS[item.from_source]} → ${SOURCE_WORDS[item.to_source]}${coins}`;
  return [formatDateTime(item.at), move, reason].filter(Boolean).join(" · ");
}

import type { StatusTone } from "@/components/ui/status-tile";
import type { PriceSourceReason, PriceSourceState, PriceSourceSwitch, PriceSourceView } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";
import { timeAgo } from "@/lib/scanner-status";

const SOURCE_WORDS: Record<PriceSourceState, string> = {
  binance: "Binance",
  bybit: "Bybit (backup)",
  mixed: "Some coins on Bybit (backup)",
  paused: "Paused",
  switching: "Switching to Bybit (backup)",
};

const REASON_WORDS: Record<PriceSourceReason, string> = {
  banned: "Binance blocked this server",
  rate_limited: "Binance limited requests",
  on_hold: "Binance reads are on hold for a moment",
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

/** "BTC, ETH" or, when the list was cut short, "BTC, ETH +3 more". */
export function coinListText(coins: string[] | undefined, count: number | undefined): string {
  const names = coins ?? [];
  const more = Math.max(0, (count ?? 0) - names.length);
  return [names.join(", "), more ? `+${more} more` : ""].filter(Boolean).join(" ");
}

/**
 * The status line for the Bot page (and later the dashboard strip). Never a raw code.
 * `failed`: the request itself failed, which is not the same as no report from the bot.
 */
export function priceSourceStatus(
  view: PriceSourceView | null | undefined,
  now: number = Date.now(),
  { failed = false }: { failed?: boolean } = {},
): PriceSourceStatusText {
  if (failed) return { tone: "unknown", text: "Unknown", detail: "Couldn't load the price source." };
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
    const coins = coinListText(view.backup_coins, view.backup_coin_count);
    const others = view.others_paused ? "other coins paused" : "Binance for the other coins";
    return { tone: "warn", text: coins ? `Bybit (backup) for ${coins} · ${others}` : SOURCE_WORDS.mixed, detail };
  }
  const tone: StatusTone = view.state === "binance" ? "ok" : view.state === "paused" ? "down" : "warn";
  return { tone, text: SOURCE_WORDS[view.state], detail };
}

/** "Dec 7, 2026, 00:30 · Binance → Bybit (backup) · Binance blocked this server". */
export function priceSourceSwitchText(item: PriceSourceSwitch): string {
  const list = coinListText(item.coins, item.coin_count);
  const coins = list ? ` (${list})` : "";
  const reason = priceSourceReasonText(item.reason);
  const move = `${SOURCE_WORDS[item.from_source]} → ${SOURCE_WORDS[item.to_source]}${coins}`;
  return [formatDateTime(item.at), move, reason].filter(Boolean).join(" · ");
}

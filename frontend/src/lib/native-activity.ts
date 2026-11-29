import type { NativeActivityItem, NativeActivityPage } from "./api/blofin-activity";

/** Native fill identity, never the linked command or a local execution projection. */
export function nativeIdentity(page: NativeActivityPage, item: NativeActivityItem): string {
  return JSON.stringify([page.organization_id, page.environment, page.account_uid,
    item.kind, item.kind === "fill" ? item.trade_id ?? item.native_id : item.native_id]);
}

export function nativeAccount(page: NativeActivityPage): string {
  return JSON.stringify([page.organization_id, page.environment, page.account_uid]);
}

export function mergeNativePages(previous: NativeActivityPage | null, next: NativeActivityPage): NativeActivityPage {
  if (next.identity_status !== "verified") return { ...next, items: [] };
  const items = new Map<string, NativeActivityItem>();
  if (previous?.identity_status === "verified" && nativeAccount(previous) === nativeAccount(next)) {
    for (const item of previous.items) items.set(nativeIdentity(previous, item), item);
  }
  for (const item of next.items) items.set(nativeIdentity(next, item), item);
  return { ...next, items: [...items.values()] };
}

/** Timestamp conversion only; quantities, prices and money never pass through Number. */
export function nativeTime(milliseconds: string | null | undefined): string {
  if (!milliseconds || !/^\d+$/.test(milliseconds)) return "Time unknown";
  const time = new Date(Number(milliseconds));
  return Number.isNaN(time.valueOf()) ? "Time unknown" : time.toLocaleString();
}

export function nativeMoney(value: string | null | undefined, currency: string | null | undefined): string {
  return value == null ? "Unknown" : `${value} ${currency || "(currency unknown)"}`;
}

const DECIMAL = /^\d+(\.\d+)?$/;

function isPositiveDecimal(value: string | null | undefined): value is string {
  return value != null && DECIMAL.test(value) && /[1-9]/.test(value);
}

/** Exact decimal product of two unsigned venue strings (no floating point). */
function multiplyDecimals(a: string, b: string): string {
  const scale = (a.split(".")[1] ?? "").length + (b.split(".")[1] ?? "").length;
  const digits = (BigInt(a.replace(".", "")) * BigInt(b.replace(".", ""))).toString().padStart(scale + 1, "0");
  const whole = digits.slice(0, digits.length - scale);
  const fraction = digits.slice(digits.length - scale).replace(/0+$/, "");
  return fraction ? `${whole}.${fraction}` : whole;
}

/** "1087.500" → "1,087.5": separators on the whole part, trailing zeros dropped, no rounding. */
export function groupDigits(value: string): string {
  const [whole, fraction = ""] = value.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const kept = fraction.replace(/0+$/, "");
  return kept ? `${grouped}.${kept}` : grouped;
}

/**
 * Coin amount for a contract count, from the instrument's BloFin contract value:
 * 1087 contracts of BTC-USDT (0.001 BTC each) → "1.087 BTC". Null when the contract value
 * or coin is unknown, or the contract is not linear: never guessed.
 */
export function contractCoinAmount(
  item: Pick<NativeActivityItem, "contract_multiplier" | "contract_type" | "base_currency" | "instrument">,
  quantity: string,
  show: (value: string) => string = groupDigits,
): string | null {
  if (!DECIMAL.test(quantity) || !isPositiveDecimal(item.contract_multiplier)) return null;
  if (item.contract_type && item.contract_type.toLowerCase() !== "linear") return null;
  const coin = item.base_currency || /^([A-Z0-9]+)-/.exec(item.instrument)?.[1];
  if (!coin) return null;
  return `${show(multiplyDecimals(quantity, item.contract_multiplier))} ${coin}`;
}

/**
 * "1,087 contracts (1.087 BTC)", or contracts alone when the coin amount is unknown.
 * Exact digits by default; `show` may round for compact rows.
 */
export function contractsText(
  item: NativeActivityItem,
  quantity: string = item.quantity,
  show: (value: string) => string = groupDigits,
): string {
  const contracts = DECIMAL.test(quantity) ? show(quantity) : quantity;
  const coin = contractCoinAmount(item, quantity, show);
  return `${contracts} contracts${coin ? ` (${coin})` : ""}`;
}

/**
 * The price to show: the native price, or the average fill price when the native price is
 * missing or zero (BloFin reports "0" for market orders). Null when neither is known.
 */
export function nativeDisplayPrice(
  item: Pick<NativeActivityItem, "price" | "average_price">,
): { value: string; average: boolean } | null {
  if (isPositiveDecimal(item.price)) return { value: item.price, average: false };
  if (isPositiveDecimal(item.average_price)) return { value: item.average_price, average: true };
  return null;
}

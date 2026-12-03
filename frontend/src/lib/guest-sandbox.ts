import { ApiError } from "@/lib/api/client";
import type { GuestDemoStatus, Organization } from "@/lib/api/types";

/** Shown wherever a feature is hidden or replaced for a demo (guest sandbox) workspace. */
export const GUEST_UNAVAILABLE_MESSAGE = "Not available in the demo";

export const GUEST_BLOCKED_CODE = "guest_sandbox_blocked";
/** 403 code when a guest asks for anything that would call a model (the demo agent is off). */
export const GUEST_AGENT_DISABLED_CODE = "guest_demo_agent_disabled";
export const GUEST_AGENT_OFF_TITLE = "AI agent: off in the demo";
export const GUEST_AGENT_OFF_MESSAGE =
  "The AI agent is switched off in the demo for security and cost reasons. The rest of the app is open to explore with sample data.";
export const GUEST_LIMIT_CODES: readonly string[] = ["guest_demo_limit_reached", "quota_exceeded"];

export type GuestState = {
  isGuest: boolean;
  /** ISO time the sandbox is cleaned up; null when unknown or not a guest. */
  expiresAt: string | null;
};

export const NOT_GUEST: GuestState = { isGuest: false, expiresAt: null };

type OrganizationLike = Pick<Organization, "is_guest_sandbox" | "guest_expires_at"> | null | undefined;

export function guestState(organization: OrganizationLike): GuestState {
  if (organization?.is_guest_sandbox !== true) return NOT_GUEST;
  return { isGuest: true, expiresAt: organization.guest_expires_at ?? null };
}

/** The login page shows "Try the demo" only when the server says it is on. */
export function shouldShowGuestDemo(status: GuestDemoStatus | null | undefined): boolean {
  return status?.enabled === true;
}

/** Milliseconds until the sandbox expires; null when there is no (valid) expiry. */
export function guestRemainingMs(expiresAt: string | null | undefined, now: number): number | null {
  if (!expiresAt) return null;
  const end = Date.parse(expiresAt);
  return Number.isFinite(end) ? end - now : null;
}

/** "42 min", "3 h", "2 h 15 min". Rounds minutes up so "0 min" is never shown while time is left. */
export function formatGuestRemaining(ms: number): string {
  const minutes = Math.max(1, Math.ceil(ms / 60_000));
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest === 0 || hours >= 6 ? `${hours} h` : `${hours} h ${rest} min`;
}

export type GuestBannerCopy = { expired: boolean; text: string };

/** Banner wording. An unknown expiry still says it is a demo, without a countdown. */
export function guestBannerCopy(expiresAt: string | null | undefined, now: number): GuestBannerCopy {
  const remaining = guestRemainingMs(expiresAt, now);
  if (remaining === null) return { expired: false, text: "Demo mode: sample data" };
  if (remaining <= 0) {
    return { expired: true, text: "This demo has expired. Start a new demo to keep exploring." };
  }
  return { expired: false, text: `Demo mode: sample data, resets in ${formatGuestRemaining(remaining)}` };
}

/** Error code from the app's error envelope (`{ error: { code } }`), if any. */
export function apiErrorCode(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null;
  const body = error.body as { error?: { code?: unknown } } | null;
  const code = body?.error?.code;
  return typeof code === "string" ? code : null;
}

/** True for the friendly "Demo limit reached..." 429s (and plain quota errors). */
export function isDemoLimitError(error: unknown): boolean {
  if (!(error instanceof ApiError) || error.status !== 429) return false;
  const code = apiErrorCode(error);
  return code !== null && GUEST_LIMIT_CODES.includes(code);
}

/** Friendly text for starting a demo; the server's own message is kept for 429/503. */
export function guestDemoStartMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 404) return "The demo is not available right now.";
    if (error.status === 429) {
      return error.message || "Too many demo starts from this network. Try again in a little while.";
    }
    if (error.status === 503) return error.message || "The demo is full right now. Please try again soon.";
  }
  return "Could not start the demo. Please try again.";
}

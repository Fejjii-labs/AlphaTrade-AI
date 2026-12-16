import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api/client";
import {
  apiErrorCode,
  formatGuestRemaining,
  guestBannerCopy,
  guestDemoStartMessage,
  guestRemainingMs,
  guestState,
  isDemoLimitError,
  NOT_GUEST,
  shouldShowGuestDemo,
} from "@/lib/guest-sandbox";
import { settingsSectionsFor } from "@/lib/navigation/settings-sections";

const NOW = Date.parse("2026-12-02T12:00:00Z");
const at = (minutes: number) => new Date(NOW + minutes * 60_000).toISOString();

describe("guestState", () => {
  it("is a guest only when the organization says so", () => {
    expect(guestState({ is_guest_sandbox: true, guest_expires_at: at(60) })).toEqual({
      isGuest: true,
      expiresAt: at(60),
    });
    expect(guestState({ is_guest_sandbox: false, guest_expires_at: null })).toBe(NOT_GUEST);
    expect(guestState({})).toBe(NOT_GUEST);
    expect(guestState(null)).toBe(NOT_GUEST);
    expect(guestState(undefined)).toBe(NOT_GUEST);
  });
});

describe("shouldShowGuestDemo", () => {
  it("shows the button only for an enabled status", () => {
    expect(shouldShowGuestDemo({ enabled: true, ttl_hours: 24, daily_message_limit: 10 })).toBe(true);
    expect(shouldShowGuestDemo({ enabled: false, ttl_hours: 24, daily_message_limit: 10 })).toBe(false);
    expect(shouldShowGuestDemo(null)).toBe(false);
    expect(shouldShowGuestDemo(undefined)).toBe(false);
  });
});

describe("remaining time", () => {
  it("formats minutes under an hour and hours above", () => {
    expect(formatGuestRemaining(30 * 1000)).toBe("1 min");
    expect(formatGuestRemaining(42 * 60_000)).toBe("42 min");
    expect(formatGuestRemaining(59 * 60_000 + 1)).toBe("1 h");
    expect(formatGuestRemaining(60 * 60_000)).toBe("1 h");
    expect(formatGuestRemaining(135 * 60_000)).toBe("2 h 15 min");
    expect(formatGuestRemaining(23 * 60 * 60_000)).toBe("23 h");
  });

  it("returns null for a missing or invalid expiry", () => {
    expect(guestRemainingMs(null, NOW)).toBeNull();
    expect(guestRemainingMs("not a date", NOW)).toBeNull();
    expect(guestRemainingMs(at(5), NOW)).toBe(5 * 60_000);
  });
});

describe("guestBannerCopy", () => {
  it("counts down in hours then minutes", () => {
    expect(guestBannerCopy(at(180 + 1), NOW)).toEqual({
      expired: false,
      text: "Demo mode: sample data, resets in 3 h 1 min",
    });
    expect(guestBannerCopy(at(12 * 60), NOW).text).toBe("Demo mode: sample data, resets in 12 h");
    expect(guestBannerCopy(at(45), NOW).text).toBe("Demo mode: sample data, resets in 45 min");
  });

  it("tells the guest to start a new demo once expired", () => {
    const copy = guestBannerCopy(at(0), NOW);
    expect(copy.expired).toBe(true);
    expect(copy.text).toMatch(/expired/i);
    expect(copy.text).toMatch(/new demo/i);
    expect(guestBannerCopy(at(-30), NOW).expired).toBe(true);
  });

  it("still says demo when the expiry is unknown", () => {
    expect(guestBannerCopy(null, NOW)).toEqual({ expired: false, text: "Demo mode: sample data" });
  });
});

describe("API errors", () => {
  const envelope = (status: number, code: string, message: string) =>
    new ApiError(message, status, { error: { code, message } });

  it("reads the code from the error envelope", () => {
    expect(apiErrorCode(envelope(429, "quota_exceeded", "x"))).toBe("quota_exceeded");
    expect(apiErrorCode(new ApiError("x", 500, null))).toBeNull();
    expect(apiErrorCode(new Error("x"))).toBeNull();
  });

  it("recognises demo limit and quota 429s only", () => {
    expect(isDemoLimitError(envelope(429, "guest_demo_limit_reached", "Demo limit reached."))).toBe(true);
    expect(isDemoLimitError(envelope(429, "quota_exceeded", "Demo limit reached."))).toBe(true);
    expect(isDemoLimitError(envelope(429, "rate_limited", "Slow down"))).toBe(false);
    expect(isDemoLimitError(envelope(403, "guest_sandbox_blocked", "No"))).toBe(false);
  });

  it("words demo start failures", () => {
    expect(guestDemoStartMessage(new ApiError("Not found", 404, null))).toMatch(/not available/i);
    expect(guestDemoStartMessage(new ApiError("The demo is full right now. Try later.", 503, null))).toBe(
      "The demo is full right now. Try later.",
    );
    expect(guestDemoStartMessage(new ApiError("", 429, null))).toMatch(/try again/i);
    expect(guestDemoStartMessage(new TypeError("fetch failed"))).toMatch(/could not start/i);
  });
});

describe("settingsSectionsFor", () => {
  it("drops exchange and markets for a guest only", () => {
    expect(settingsSectionsFor(true).map((s) => s.label)).toEqual(["Account", "Alerts"]);
    expect(settingsSectionsFor(false).map((s) => s.label)).toEqual(["Account", "Exchange", "Alerts", "Markets"]);
  });
});

import { describe, expect, it } from "vitest";

import type { DayReviewSetup } from "@/lib/api/research-day-review";

import {
  dayWindow,
  filterSetups,
  formatPrice,
  formatR,
  setupResult,
  setupWindow,
  skipReasonText,
  snapTime,
  summaryLine,
  TIMEFRAMES,
} from "./research-day-review";

const base: DayReviewSetup = {
  key: "a".repeat(32),
  symbol: "BTCUSDT",
  timeframe: "30m",
  direction: "long",
  family: "nested",
  stage: "N2",
  observed_at: "2026-11-30T10:07:00Z",
  state: "BLOCKED_BY_RISK",
  outcome: "turned_down",
  reached_final_check: true,
  skip_reason: "nested_stage_below_minimum_on_demo",
  gate: "stage_1",
  duplicates: 1,
  plan: null,
  markers: [],
  real: null,
  sim: null,
  feedback: null,
};

describe("day review helpers", () => {
  it("writes the summary line", () => {
    const setups: DayReviewSetup[] = [
      { ...base, sim: { status: "closed", reason: null, entry: "1", entry_time: null, stop: "1", targets: [], runner_fraction: null, ladder_rule: null, r: 1.5, exit_time: null, last_price: null, events: [] } },
      { ...base, key: "b".repeat(32), outcome: "traded", sim: { status: "open", reason: null, entry: "1", entry_time: null, stop: "1", targets: [], runner_fraction: null, ladder_rule: null, r: -0.25, exit_time: null, last_price: null, events: [] } },
      { ...base, key: "c".repeat(32), outcome: "never_confirmed", reached_final_check: false },
    ];
    expect(summaryLine(setups)).toBe(
      "3 setups · 2 reached the final check · 1 traded · taking all eligible would have made +1.25 R",
    );
    expect(summaryLine([])).toBe("0 setups · 0 reached the final check · 0 traded · nothing eligible to simulate");
  });

  it("formats R with a sign", () => {
    expect(formatR(1.234)).toBe("+1.23 R");
    expect(formatR(-0.5)).toBe("−0.50 R");
    expect(formatR(0)).toBe("0.00 R");
  });

  it("filters", () => {
    const setups = [base, { ...base, key: "x", symbol: "ETHUSDT", family: "sfp" as const, outcome: "traded" as const }];
    expect(filterSetups(setups, { coin: "ETHUSDT", family: "all", outcome: "all" })).toHaveLength(1);
    expect(filterSetups(setups, { coin: "all", family: "nested", outcome: "all" })).toEqual([base]);
    expect(filterSetups(setups, { coin: "all", family: "all", outcome: "never_confirmed" })).toEqual([]);
  });

  it("snaps marker times to the candle of the chart timeframe", () => {
    expect(snapTime("2026-11-30T10:07:00Z", "15m")).toBe(Date.parse("2026-11-30T10:00:00Z") / 1000);
    expect(snapTime("2026-11-30T10:07:00Z", "4h")).toBe(Date.parse("2026-11-30T08:00:00Z") / 1000);
    expect(snapTime("2026-11-30T10:07:40Z", "5m")).toBe(Date.parse("2026-11-30T10:05:00Z") / 1000);
    expect(snapTime("2026-11-30T23:59:00Z", "1d")).toBe(Date.parse("2026-11-30T00:00:00Z") / 1000);
  });

  it("keeps every chart window under the API's 500 candles", () => {
    const minutes = { "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440 } as const;
    for (const tf of TIMEFRAMES) {
      for (const w of [dayWindow("2026-11-30", tf), setupWindow(base, tf)]) {
        const candles = (Date.parse(w.end) - Date.parse(w.start)) / 60000 / minutes[tf];
        expect(candles).toBeGreaterThan(48);
        expect(candles).toBeLessThanOrEqual(500);
      }
    }
  });

  it("says the skip reason in plain words", () => {
    expect(skipReasonText("nested_stage_below_minimum_on_demo")).toBe("Stage below the minimum");
    expect(skipReasonText("not_evaluated")).toBe("Not evaluated by the bot");
    expect(skipReasonText("autonomous_symbol_position_open")).toBe("Coin already in a trade");
    expect(skipReasonText("demo_liquidation_inside_stop_buffer")).toBe("Liquidation would be too close to the stop");
    expect(skipReasonText("something_new")).toBe("Skipped by a safety check");
    expect(skipReasonText(null)).toBeNull();
  });

  it("prefers the real result for a traded setup", () => {
    expect(setupResult({ ...base, outcome: "traded", real: { status: "closed", r: -1 } }).text).toBe("−1.00 R (real, after fees)");
    expect(setupResult({ ...base, outcome: "traded", real: { status: "open", r: null } }).text).toBe("Open (real trade)");
    expect(setupResult(base).text).toBe("No plan to simulate");
  });
});

describe("formatPrice", () => {
  it("rounds large prices to cents and keeps small ones precise", () => {
    expect(formatPrice(2525.8975)).toBe("2,525.9");
    expect(formatPrice(0.1234567)).toBe("0.123457");
  });
});

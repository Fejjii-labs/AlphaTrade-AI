import { describe, expect, it } from "vitest";

import { pricePrecision } from "./CandleChart";

const at = (...lows: number[]) => lows.map((low) => ({ low }));

describe("pricePrecision", () => {
  it("keeps 2 decimals for coins at $10 or more", () => {
    expect(pricePrecision(at(91_000, 90_500))).toBe(2);
    expect(pricePrecision(at(142.5, 139.3))).toBe(2);
  });

  it("shows enough decimals for cheaper coins", () => {
    expect(pricePrecision(at(2.24, 1.69587))).toBe(5);
    expect(pricePrecision(at(0.52))).toBe(6);
    expect(pricePrecision(at(0.0000123))).toBe(8);
  });

  it("falls back to 2 with no usable price", () => {
    expect(pricePrecision([])).toBe(2);
    expect(pricePrecision(at(0))).toBe(2);
  });
});

import { describe, expect, it } from "vitest";

import { demoLimits } from "@/test/trading-limits-fixtures";

import {
  amountAsPercent,
  budgetUse,
  killSwitchProgress,
  percentAsAmount,
  percentOfEquity,
  plainNumber,
  plainPercent,
  signedPercent,
  todayPnlLabel,
  wholeDollars,
} from "./limits";

describe("limits formatting", () => {
  it("drops trailing zeros and never invents a value", () => {
    expect(plainNumber("50.00000000")).toBe("50");
    expect(plainNumber("0.50000000")).toBe("0.5");
    expect(plainNumber("100")).toBe("100");
    expect(plainNumber("1.25")).toBe("1.25");
    expect(plainNumber(null)).toBe("");
    expect(plainNumber("abc")).toBe("abc");
    expect(plainPercent("0.50000000")).toBe("0.5%");
    expect(plainPercent(null)).toBeNull();
  });

  it("writes signed percents and whole dollars", () => {
    expect(signedPercent("-1.00")).toBe("−1.0%");
    expect(signedPercent("0.44")).toBe("+0.4%");
    expect(signedPercent(null)).toBeNull();
    expect(wholeDollars("-1272.00")).toBe("−$1,272");
    expect(wholeDollars("1254.3")).toBe("$1,254");
    expect(percentOfEquity("1", "125430")).toBe("≈ $1,254 today");
    expect(percentOfEquity("1", null)).toBeNull();
  });

  it("converts a simulator amount to a percent of the balance and back", () => {
    expect(amountAsPercent("50", "10000")).toBe("0.5");
    expect(amountAsPercent(null, "10000")).toBe("");
    expect(percentAsAmount("0.5", "25000")).toBe("125");
    expect(percentAsAmount("", "25000")).toBeNull();
  });

  it("labels today's figures from the overview", () => {
    expect(todayPnlLabel(demoLimits)).toBe("−1.0% · −$1,272");
    expect(killSwitchProgress(demoLimits)).toBe("−1.0% of 5%");
    expect(budgetUse(demoLimits)).toMatchObject({ share: 20, tone: "ok", label: "Daily budget used 1% of 5%" });
    // The warning follows the server's refusal rule, not a share of the budget.
    expect(budgetUse({ ...demoLimits, daily_loss_used_percent: "4.00" })?.tone).toBe("ok");
    expect(budgetUse({ ...demoLimits, daily_loss_used_percent: "4.00", room_for_full_trade: false })).toMatchObject({
      tone: "near",
      note: "No room for another full-size trade",
    });
    expect(budgetUse({ ...demoLimits, daily_budget_reached: true })).toMatchObject({ tone: "reached", note: "No new trades today" });
    // 4.99% of 5% is 99% of the budget, never rounded up to 100%.
    expect(budgetUse({ ...demoLimits, daily_loss_used_percent: "4.99", room_for_full_trade: false })?.share).toBe(99);
    expect(budgetUse({ ...demoLimits, daily_loss_used_percent: null })).toBeNull();
    expect(todayPnlLabel(null)).toBeNull();
  });
});

import { expect, it } from "vitest";

import { isRealMoneyTrade, JOURNAL_ACCOUNT_OPTIONS, parseJournalAccount } from "./journal-account";

it("defaults to the demo view for anything but the real-money value", () => {
  expect(parseJournalAccount(null)).toBe("demo");
  expect(parseJournalAccount("")).toBe("demo");
  expect(parseJournalAccount("DEMO")).toBe("demo");
  expect(parseJournalAccount("real")).toBe("demo");
  expect(parseJournalAccount("real_money")).toBe("real_money");
});

it("offers exactly the demo and real-money accounts", () => {
  expect(JOURNAL_ACCOUNT_OPTIONS.map((o) => o.value)).toEqual(["demo", "real_money"]);
});

it("marks only live mirror rows as real money", () => {
  expect(isRealMoneyTrade({ source: "blofin_live_manual" })).toBe(true);
  for (const source of ["blofin_demo_manual", "paper_execution", "manual", "manual_demo_test"] as const) {
    expect(isRealMoneyTrade({ source })).toBe(false);
  }
});

import { expect, it } from "vitest";
import { formatMoney } from "./format";
it.each([["0E-8", "0.00"], ["0.0106", "0.0106"], ["82234.4", "82,234.40"], ["0.00493406", "0.00493406"], ["-0.00000001", "-0.00000001"], ["1000.125", "1,000.13"], [null, "—"], ["", "—"]])("formats monetary %s without losing meaningful precision", (input, output) => { expect(formatMoney(input)).toBe(output); });

import { formatMonetary, formatMoneyExact, formatMonetaryExact } from "./format";

it.each([["0E-8"], ["0.0106"], ["82234.4"], ["0.00493406"], ["-0.00000001"], ["1000.125"], ["1234.56"], ["-30.5"], ["0"], [null], [""], ["abc"]])(
  "formatMoneyExact matches formatMoney for ordinary values (%s)",
  (input) => {
    expect(formatMoneyExact(input)).toBe(formatMoney(input));
  },
);

it("formatMoneyExact formats a decimal string without float precision loss", () => {
  expect(formatMoneyExact("12345678901234567.89")).toBe("12,345,678,901,234,567.89");
  expect(formatMoneyExact("9007199254740993.005")).toBe("9,007,199,254,740,993.01");
  expect(formatMoneyExact("999.995")).toBe("1,000.00");
  expect(formatMoneyExact("-0.001")).toBe("-0.001");
});

it.each([["-30.5", "−30.50"], ["30.5", "+30.50"], ["0", "+0.00"], ["-0.001", "−0.00"], ["-0.005", "−0.01"], [null, "—"], ["", "—"]])(
  "formatMonetaryExact %s matches formatMonetary's style",
  (input, output) => {
    expect(formatMonetaryExact(input)).toBe(output);
    expect(formatMonetary(input)).toBe(output);
  },
);

it("formatMonetaryExact keeps every digit of a large decimal string", () => {
  expect(formatMonetaryExact("-12345678901234567.89")).toBe("−12345678901234567.89");
});

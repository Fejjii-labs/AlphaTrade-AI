import { describe, expect, it } from "vitest";
import { activityPage, nativeFill } from "@/test/native-activity-fixtures";
import { contractCoinAmount, contractsText, mergeNativePages, nativeDisplayPrice, nativeMoney, nativeTime } from "./native-activity";

describe("native accounting", () => {
  it("counts native fill identities once across overlapping pages, never matched commands", () => {
    const command_id = "22222222-2222-4222-8222-222222222222";
    const fill = nativeFill({ command_id, origin: "alphatrade_matched" });
    const result = mergeNativePages(activityPage({ items: [fill] }), activityPage({ items: [
      { ...fill, native_id: "alternate-projection" },
      nativeFill({ native_id: "fill-2", trade_id: "fill-2", command_id, origin: "alphatrade_matched" }),
    ] }));
    expect(result.items).toHaveLength(2);
    expect(result.items[0].quantity).toBe("0.123456789123456789");
  });
  it("discards former native accounts and withholds unverified data", () => {
    const previous = activityPage();
    expect(mergeNativePages(previous, activityPage({ account_uid: "new", items: [] })).items).toEqual([]);
    expect(mergeNativePages(previous, activityPage({ identity_status: "unverified" })).items).toEqual([]);
  });
  it("keeps exact signed amounts and distinguishes zero from unknown", () => {
    expect(nativeMoney("-0.000123456789123456789", null)).toBe("-0.000123456789123456789 (currency unknown)");
    expect(nativeMoney(null, "USDT")).toBe("Unknown");
    expect(nativeMoney("0", "USDT")).toBe("0 USDT");
    expect(nativeTime("not-time")).toBe("Time unknown");
    expect(nativeTime("99999999999999999999")).toBe("Time unknown");
  });
  it("converts contracts to coins with the instrument's contract value, exactly and never guessed", () => {
    expect(contractsText(nativeFill({ quantity: "1087" }))).toBe("1,087 contracts (1.087 BTC)");
    expect(contractsText(nativeFill({ instrument: "SOL-USDT", base_currency: "SOL", contract_multiplier: "1", quantity: "12.50" }))).toBe("12.5 contracts (12.5 SOL)");
    expect(contractCoinAmount(nativeFill({ instrument: "TAO-USDT", base_currency: null, contract_multiplier: "0.01" }), "30")).toBe("0.3 TAO");
    expect(contractsText(nativeFill({ contract_multiplier: null, quantity: "5" }))).toBe("5 contracts");
    expect(contractsText(nativeFill({ contract_multiplier: "0", quantity: "5" }))).toBe("5 contracts");
    expect(contractsText(nativeFill({ contract_type: "inverse", quantity: "5" }))).toBe("5 contracts");
  });
  it("falls back to the average fill price when the native price is missing or zero", () => {
    expect(nativeDisplayPrice({ price: "0", average_price: "91234.5" })).toEqual({ value: "91234.5", average: true });
    expect(nativeDisplayPrice({ price: null, average_price: "1.2" })).toEqual({ value: "1.2", average: true });
    expect(nativeDisplayPrice({ price: "100.5", average_price: "101" })).toEqual({ value: "100.5", average: false });
    expect(nativeDisplayPrice({ price: "0", average_price: "0" })).toBeNull();
  });
});

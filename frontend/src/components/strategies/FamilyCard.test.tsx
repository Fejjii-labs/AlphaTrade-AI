import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { BrainSetup, BrainStrategy } from "@/lib/api/brain-types";
import { expectNoIdentifiers } from "@/test/no-identifiers";
import { FamilyCard } from "./FamilyCard";
import { StrategyRules } from "./StrategyRules";

afterEach(cleanup);

const NOW = new Date(2026, 9, 27, 12, 0);
const setup = (i: number, daysAgo: number): BrainSetup =>
  ({
    setup_id: `0000000${i}-0000-4000-8000-000000000000`,
    family: "nested_continuation",
    symbol: "BTCUSDT",
    instrument: "BTCUSDT",
    direction: "long",
    timeframe: "15m",
    state: "CONFIRMED",
    stage: "N2_CONFIRMED",
    observed_at: new Date(NOW.getTime() - daysAgo * 86400000 - i * 60000).toISOString(),
  }) as unknown as BrainSetup;

describe("FamilyCard", () => {
  const strategies = [
    { version: 3, enabled: false, spec: { symbol: "ETHUSDT", trigger_timeframe: "15m" } },
    { version: 5, enabled: true, spec: { symbol: "BTCUSDT", trigger_timeframe: "15m" } },
  ] as unknown as BrainStrategy[];

  it("shows on/off, coins, latest version, 7-day results, the latest three setups and the rest behind More", () => {
    const setups = [setup(1, 0), setup(2, 0), setup(3, 1), setup(4, 3), setup(5, 6)];
    render(<FamilyCard id="nested" name="Nested Continuation" loading={false} strategies={strategies} outcomes={{ confirmed: 9, traded: 2, won: 1 }} setups={setups} />);
    const card = screen.getByTestId("strategy-family");
    expect(within(card).getByTestId("family-outcomes")).toHaveTextContent("9 confirmed · 2 traded · 1 won");
    expect(within(card).getByTestId("family-enabled")).toHaveTextContent("On");
    expect(card).toHaveTextContent("BTCUSDT, ETHUSDT · 15m · v5");
    const visible = within(card).getAllByRole("link").filter((link) => link.getAttribute("href")?.startsWith("/strategies/setups/"));
    expect(visible).toHaveLength(5);
    expect(visible[0]).toHaveTextContent("BTCUSDT · Long · Confirmed");
    expect(visible[0]).not.toHaveTextContent("15m");
    const more = within(card).getByText("More setups").closest("details")!;
    expect(more).not.toHaveAttribute("open");
    expect(within(more).getAllByRole("link")).toHaveLength(2);
    expect(within(card).getByRole("link", { name: "Ask Agent" })).toHaveAttribute("href", "/agent?discuss=nested");
    expect(within(card).getByRole("link", { name: "Versions" })).toHaveAttribute("href", "/strategies?family=nested");
    expectNoIdentifiers();
  });

  it("says when a family has no setups or results cannot be read", () => {
    render(<FamilyCard id="sfp" name="SFP" loading={false} strategies={null} outcomes={null} setups={[]} />);
    expect(screen.getByText("No setups in 7 days.")).toBeInTheDocument();
    expect(screen.getByTestId("family-outcomes")).toHaveTextContent("Results unavailable");
    expect(screen.queryByTestId("family-enabled")).not.toBeInTheDocument();
    expect(screen.queryByText("More setups")).not.toBeInTheDocument();
  });
});

describe("StrategyRules", () => {
  it("lists readable rules without raw JSON, IDs or schema markers", () => {
    render(
      <StrategyRules
        spec={{
          kind: "swing_failure_pattern/v1",
          symbol: "BTCUSDT",
          direction: "long",
          trigger_timeframe: "15m",
          parameters: { version: "sfp-research/v1", provisional: true, reclaim_window: 3, confirmation: "closed_break_of_reclaim_extreme", nested: { a: 1 }, strategy_id: "11111111-2222-4333-8444-555555555555" },
        }}
      />,
    );
    const rules = screen.getByTestId("strategy-rules");
    expect(rules).toHaveTextContent("CoinBTCUSDT");
    expect(rules).toHaveTextContent("Reclaim window3 candles (45 min on 15m)");
    expect(rules).toHaveTextContent("EntryCandle closes beyond the reclaim high/low");
    expect(rules).not.toHaveTextContent("{");
    expect(rules).not.toHaveTextContent("sfp-research");
    expect(rules).not.toHaveTextContent(/_/);
    expectNoIdentifiers();
  });

  it("explains Nested rules with units and hides internal fields", () => {
    render(
      <StrategyRules
        spec={{
          spec_version: "strategy-pattern-spec/v1",
          kind: "operational_nested_continuation/v1",
          name: "Nested Continuation operational proxy",
          symbol: "BTCUSDT",
          direction: "long",
          trigger_timeframe: "1h",
          parameters: {
            version: "nested-research/v1",
            minimum_impulse: "0.005",
            retracement_depth: "0.20",
            maximum_retracement: "0.75",
            retracement_duration: 12,
            confirmation_window: 24,
            relative_volume_threshold: "0",
            entry_trigger: "closed_break_of_impulse_extreme",
            max_sequence_bars: 96,
            brand_new_setting: "fast_mode",
          },
        }}
      />,
    );
    const rules = screen.getByTestId("strategy-rules");
    expect(rules).toHaveTextContent("Minimum impulse0.5% move");
    expect(rules).toHaveTextContent("Retracement20%–75% of the impulse");
    expect(rules).toHaveTextContent("Retracement duration12 candles (12 h on 1h)");
    expect(rules).toHaveTextContent("Confirmation window24 candles (1 d on 1h)");
    expect(rules).toHaveTextContent("EntryCandle closes beyond the impulse high/low");
    expect(rules).toHaveTextContent("Pattern must complete within96 candles (4 d on 1h)");
    expect(rules).toHaveTextContent("Minimum volumeNot required");
    expect(rules).toHaveTextContent("Brand new settingFast mode");
    expect(rules).not.toHaveTextContent(/Spec version|operational proxy|nested-research|_/);
  });

  it("explains D-line rules", () => {
    render(
      <StrategyRules
        spec={{
          kind: "d_line/v2",
          symbol: "BTCUSDT",
          direction: "short",
          trigger_timeframe: "30m",
          parameters: { minimum_touches: 2, entry_mode: "split", tp1_fraction: "0.15", minimum_reward_risk: "2", touch_tolerance_atr: "0.15" },
        }}
      />,
    );
    const rules = screen.getByTestId("strategy-rules");
    expect(rules).toHaveTextContent("Minimum touches2 touches");
    expect(rules).toHaveTextContent("EntryPart at the breakout, the rest at a retest of the line");
    expect(rules).toHaveTextContent("Closed at target 115% of the position");
    expect(rules).toHaveTextContent("Minimum reward to risk2 : 1");
    expect(rules).toHaveTextContent("Touch tolerance0.15 × ATR");
  });
});

describe("FamilyCard timeframes and skip reasons", () => {
  it("marks timeframes with no enabled strategy as off and lists the top five skip reasons in words", () => {
    const mixed = [
      { version: 1, enabled: false, spec: { symbol: "BTCUSDT", trigger_timeframe: "15m" } },
      { version: 2, enabled: true, spec: { symbol: "BTCUSDT", trigger_timeframe: "1h" } },
    ] as unknown as BrainStrategy[];
    const skipReasons = [
      { reason_code: "nested_timeframe_disabled_on_demo", count: 120 },
      { reason_code: "nested_stage_below_minimum_on_demo", count: 40 },
      { reason_code: "demo_prior_entry_requires_reconciliation", count: 12 },
      { reason_code: "open_journal", count: 8 },
      { reason_code: "demo_price_invalidates_setup", count: 9 },
      { reason_code: "blocked_cooldown", count: 3 },
      { reason_code: "x_unmapped_code", count: 1 },
    ];
    render(<FamilyCard id="nested" name="Nested" loading={false} strategies={mixed} outcomes={{ confirmed: 200, traded: 2, won: 1 }} setups={[]} skipReasons={skipReasons} />);
    expect(screen.getByTestId("family-enabled")).toHaveTextContent("On");
    expect(screen.getByTestId("family-scope")).toHaveTextContent(/^BTCUSDT · 15m off, 1h · v2$/);
    expect(screen.getByTestId("family-skip-reasons")).toHaveTextContent(
      "Why not traded: Timeframe not traded 120 · Stage below the minimum 40 · Coin already in a trade 20 · Entry zone missed 9 · Cooling down after a trade 3",
    );
    expect(screen.getByTestId("strategy-family")).not.toHaveTextContent(/_/);
  });

  it("shows no breakdown when nothing was skipped", () => {
    render(<FamilyCard id="sfp" name="SFP" loading={false} strategies={[]} outcomes={{ confirmed: 0, traded: 0, won: 0 }} setups={[]} skipReasons={[]} />);
    expect(screen.queryByTestId("family-skip-reasons")).not.toBeInTheDocument();
  });
});

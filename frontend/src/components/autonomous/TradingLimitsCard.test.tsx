import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AutonomousTradingSettingsView, TradingLimitsOverview, UserRiskSettings } from "@/lib/api/types";
import { autonomousBounds } from "@/test/autonomous-bounds-fixtures";
import { demoLimits, sampleLimits } from "@/test/trading-limits-fixtures";

import { TradingLimitsCard } from "./TradingLimitsCard";

const bot: AutonomousTradingSettingsView = {
  organization_id: "org",
  user_id: "user",
  daily_loss_limit_percent: "3",
  max_trades_per_day: 5,
  risk_per_trade_percent: null,
  strategy_id: "strategy-1",
  strategy_ids: ["strategy-1"],
  strategy_scope: "selected",
  symbol: "BTCUSDT",
  using_defaults: false,
  account_max_trades_per_day: 3,
  effective_max_trades_per_day: 3,
  strategy_options: [
    { strategy_id: "strategy-1", name: "Nested BTC", approved: true, paper_eligible: true },
    { strategy_id: "strategy-2", name: "SFP ETH", approved: true, paper_eligible: true },
    { strategy_id: "strategy-3", name: "Draft idea", approved: false, paper_eligible: false },
  ],
  symbol_options: ["BTCUSDT", "ETHUSDT"],
  max_daily_loss_percent_ceiling: "6",
  max_risk_per_trade_percent_ceiling: "5",
};

const account: UserRiskSettings = {
  organization_id: "org",
  user_id: "user",
  daily_loss_limit: "50",
  daily_target: null,
  max_trades_per_day: 3,
  max_risk_per_trade_percent: "1",
  default_account_balance: "10000",
  timezone: "UTC",
  green_day_protection_enabled: true,
  one_loss_stop_enabled: false,
  overtrading_guard_enabled: true,
  notes: null,
  using_defaults: false,
  timezone_fallback: false,
};

vi.mock("@/lib/api", () => ({
  api: {
    autonomous: { updateSettings: vi.fn() },
    riskPolicy: { demoBotSettings: vi.fn(), updateDemoBotSettings: vi.fn() },
    risk: { updateSettings: vi.fn(), resetSettings: vi.fn() },
  },
  ApiError: class ApiError extends Error {
    status: number;
    constructor(message: string, status: number) {
      super(message);
      this.status = status;
    }
  },
}));

const onBotSaved = vi.fn();
const onAccountSaved = vi.fn();
const onLimitsChanged = vi.fn();
const demoRow = {
  risk_per_trade_pct: "1.00",
  daily_stop_pct: "5.00",
  leverage: 10,
  margin_mode: "isolated" as const,
  grade_risk_overrides: {},
  grades_gate_entries: false,
};

function renderCard(owner = true, limits: TradingLimitsOverview | null = demoLimits) {
  render(
    <TradingLimitsCard
      bot={bot}
      account={account}
      owner={owner}
      ownerReason={owner ? null : "Owner only (your role: Trader)"}
      onBotSaved={onBotSaved}
      onAccountSaved={onAccountSaved}
      limits={limits}
      onLimitsChanged={onLimitsChanged}
    />,
  );
}

const save = () => fireEvent.click(screen.getByTestId("limits-save"));
const change = (testId: string, value: string) =>
  fireEvent.change(screen.getByTestId(testId), { target: { value } });

describe("TradingLimitsCard", () => {
  beforeEach(async () => {
    const { api } = await import("@/lib/api");
    vi.mocked(api.autonomous.updateSettings).mockReset().mockImplementation(async (body) => ({ ...bot, ...body }) as AutonomousTradingSettingsView);
    vi.mocked(api.risk.updateSettings).mockReset().mockImplementation(async (body) => ({ ...account, ...body }) as UserRiskSettings);
    vi.mocked(api.risk.resetSettings).mockReset().mockResolvedValue({ ...account, using_defaults: true });
    vi.mocked(api.riskPolicy.demoBotSettings).mockReset().mockResolvedValue(demoRow);
    vi.mocked(api.riskPolicy.updateDemoBotSettings).mockReset().mockImplementation(async (body) => body);
    onLimitsChanged.mockReset();
    onBotSaved.mockReset();
    onAccountSaved.mockReset();
  });
  afterEach(cleanup);

  it("holds every agreed parameter in one form", () => {
    renderCard();
    for (const testId of [
      "risk-max-trades",
      "autonomous-max-trades",
      "demo-risk-per-trade",
      "risk-daily-loss-percent",
      "risk-daily-target-percent",
      "risk-max-risk-percent",
      "autonomous-risk-per-trade",
      "risk-default-balance",
      "autonomous-strategy",
      "autonomous-symbol",
    ]) {
      expect(screen.getByTestId(testId)).toBeInTheDocument();
    }
    expect(screen.getByTestId("autonomous-effective-max-trades")).toHaveTextContent(
      "Effective 3 · capped by the account cap of 3",
    );
    expect(screen.getByTestId("limits-save")).toBeDisabled();
  });

  it("shows what the bot uses in percent of live equity with today's dollar equivalent", () => {
    renderCard();
    expect(screen.getByTestId("limits-caps")).toHaveTextContent("What the bot uses");
    expect(screen.getByTestId("demo-limits-equity")).toHaveTextContent("Practice account equity $125,430");
    expect(screen.getByTestId("demo-limits-equity")).toHaveTextContent("Practice account · as of 14:28 UTC");
    expect(screen.getByTestId("demo-risk-per-trade")).toHaveValue("1");
    expect(screen.getByTestId("demo-limit-risk")).toHaveTextContent("≈ $1,254 today");
    expect(screen.getByTestId("demo-limit-risk-overrides")).toHaveTextContent("SFP forward test: 0.25%");
    const budget = screen.getByTestId("demo-limit-budget");
    expect(budget).toHaveTextContent("5%");
    expect(budget).toHaveTextContent("≈ $6,272 today");
    expect(budget).toHaveTextContent("Enforced: a new trade is refused");
    expect(budget).not.toHaveTextContent(/reference only/i);
    expect(screen.getByTestId("demo-limit-budget-used")).toHaveTextContent("Used today: 1% of equity (20% of the budget)");
    const kill = screen.getByTestId("demo-limit-kill-switch");
    expect(kill).toHaveTextContent("−5% on the day");
    expect(screen.getByTestId("demo-limit-kill-progress")).toHaveTextContent("Today: −1.0% of 5%");
    expect(screen.getByTestId("demo-limit-kill-effect")).toHaveTextContent(
      "Pauses all new trades (bot and Telegram); open trades keep their stops.",
    );
    expect(kill.querySelector("input")).toBeNull();
    // The simulator's −10% level lives under Paper simulator only, and no setting names leak into the page.
    const section = screen.getByTestId("limits-caps");
    expect(section).not.toHaveTextContent("10%");
    expect(screen.getByTestId("trading-limits-card")).not.toHaveTextContent(/[A-Z]{3,}_[A-Z_]+|deployment setting|risk model v2/);
  });

  it("offers the risk input only to the configured risk owner, with a reason for other owners", () => {
    renderCard(true, { ...demoLimits, can_edit_risk: false });
    expect(screen.queryByTestId("demo-risk-per-trade")).toBeNull();
    expect(screen.getByTestId("demo-limit-risk")).toHaveTextContent("1%");
    expect(screen.getByTestId("demo-limit-risk-readonly")).toHaveTextContent(
      "Only the configured risk owner can change the risk per trade.",
    );
  });

  it("has no dollar-denominated limit and keeps simulator values in their own section", () => {
    renderCard();
    const card = screen.getByTestId("trading-limits-card");
    expect(card).not.toHaveTextContent("daily loss limit (amount)");
    expect(card).not.toHaveTextContent("Position size: account balance");
    expect(screen.queryByTestId("risk-daily-loss-limit")).toBeNull();
    expect(screen.queryByTestId("autonomous-daily-loss-percent")).toBeNull();
    const simulator = screen.getByTestId("limits-paper-simulator");
    expect(simulator).toHaveTextContent("Paper simulator (not the practice account)");
    expect(simulator).toHaveTextContent("The bot on the practice account does not read them");
    for (const testId of ["risk-default-balance", "risk-max-risk-percent", "autonomous-risk-per-trade", "risk-daily-loss-percent"]) {
      expect(simulator).toContainElement(screen.getByTestId(testId));
    }
    // $50 on a 10,000 simulated balance reads as 0.5%, and 10000 has no trailing zeros.
    expect(screen.getByTestId("risk-daily-loss-percent")).toHaveValue("0.5");
    expect(screen.getByTestId("limits-simulator-stop")).toHaveTextContent("Simulator stop: −10% of the simulated balance");
    expect(screen.getByTestId("limits-trades")).toHaveTextContent("Account cap: all trades, manual and bot");
    expect(screen.getByTestId("limits-trades")).toHaveTextContent("Bot cap: the bot's own trades");
  });

  it("formats decimal strings without trailing zeros", () => {
    render(
      <TradingLimitsCard
        bot={{ ...bot, risk_per_trade_percent: "0.50000000" }}
        account={{ ...account, default_account_balance: "10000.00000000", max_risk_per_trade_percent: "1.00000000", daily_loss_limit: "50.00000000" }}
        owner
        ownerReason={null}
        onBotSaved={onBotSaved}
        onAccountSaved={onAccountSaved}
        limits={{ ...demoLimits, risk_per_trade_percent: "0.50000000", daily_loss_budget_percent: "5.00" }}
      />,
    );
    expect(screen.getByTestId("demo-risk-per-trade")).toHaveValue("0.5");
    expect(screen.getByTestId("autonomous-risk-per-trade")).toHaveValue("0.5");
    expect(screen.getByTestId("risk-default-balance")).toHaveValue("10000");
    expect(screen.getByTestId("risk-max-risk-percent")).toHaveValue("1");
    expect(screen.getByTestId("trading-limits-card")).not.toHaveTextContent(/\d\.\d*0{4}/);
  });

  it("says Unavailable when the limits or the equity reading are missing", () => {
    renderCard(true, null);
    expect(screen.getByTestId("demo-limits-unavailable")).toHaveTextContent("Unavailable");
    cleanup();
    renderCard(true, { ...demoLimits, equity: null, equity_as_of: null, equity_source: null, pnl_today: null, pnl_today_percent: null, daily_loss_used: null, daily_loss_used_percent: null, daily_budget_reached: null });
    expect(screen.getByTestId("demo-limits-equity")).toHaveTextContent("Practice account equity Unavailable");
    expect(screen.getByTestId("demo-limit-budget-used")).toHaveTextContent("Used today: Unavailable");
    expect(screen.getByTestId("demo-limit-kill-progress")).toHaveTextContent("Today: Unavailable");
    expect(screen.getByTestId("demo-limit-risk")).not.toHaveTextContent("≈");
  });

  it("shows the guest demo the same rows as sample data, read-only", () => {
    renderCard(true, sampleLimits);
    expect(screen.getByTestId("demo-limits-equity")).toHaveTextContent("Sample data");
    expect(screen.queryByTestId("demo-risk-per-trade")).toBeNull();
    expect(screen.getByTestId("demo-limit-risk")).toHaveTextContent("1%");
    expect(screen.getByTestId("demo-limit-budget")).toHaveTextContent("5%");
    expect(screen.getByTestId("demo-limit-kill-progress")).toHaveTextContent("−1.0% of 5%");
  });

  it("saves the bot's risk per trade and changes nothing else on its row, leverage included", async () => {
    const { api } = await import("@/lib/api");
    renderCard();
    change("demo-risk-per-trade", "0.5");
    save();
    await waitFor(() => expect(screen.getByTestId("limits-saved")).toHaveTextContent("Bot risk per trade saved."));
    expect(api.riskPolicy.updateDemoBotSettings).toHaveBeenCalledExactlyOnceWith({ ...demoRow, risk_per_trade_pct: "0.5" });
    // Leverage goes back exactly as read just before the save.
    expect(vi.mocked(api.riskPolicy.updateDemoBotSettings).mock.calls[0][0].leverage).toBe(demoRow.leverage);
    expect(onLimitsChanged).toHaveBeenCalledOnce();
    expect(api.risk.updateSettings).not.toHaveBeenCalled();
    expect(api.autonomous.updateSettings).not.toHaveBeenCalled();
  });

  it("refuses a demo risk per trade above the daily loss budget before calling the server", async () => {
    const { api } = await import("@/lib/api");
    renderCard();
    change("demo-risk-per-trade", "6");
    save();
    await waitFor(() => expect(screen.getByTestId("limits-error")).toHaveTextContent("at most the daily loss budget (5%)"));
    expect(api.riskPolicy.updateDemoBotSettings).not.toHaveBeenCalled();
  });

  it("saves only bot settings when only bot fields change", async () => {
    const { api } = await import("@/lib/api");
    renderCard();
    fireEvent.click(screen.getByTestId("autonomous-strategy-strategy-2"));
    change("autonomous-symbol", "ETHUSDT");
    change("autonomous-risk-per-trade", "0.5");
    save();
    await waitFor(() => expect(screen.getByTestId("limits-saved")).toHaveTextContent("Bot settings saved."));
    expect(api.risk.updateSettings).not.toHaveBeenCalled();
    expect(api.autonomous.updateSettings).toHaveBeenCalledExactlyOnceWith({
      max_trades_per_day: 5,
      strategy_ids: ["strategy-1", "strategy-2"],
      strategy_scope: "selected",
      symbol: "ETHUSDT",
      risk_per_trade_percent: "0.5",
    });
    expect(onBotSaved).toHaveBeenCalledOnce();
  });

  it("does not tell demo users strategies must be paper-eligible", () => {
    renderCard();
    const section = screen.getByTestId("autonomous-strategy");
    expect(section).toHaveTextContent("Every approved and enabled strategy");
    expect(section).toHaveTextContent("the practice account does not");
    expect(section).not.toHaveTextContent("approved, paper-eligible strategy");
    expect(section).not.toHaveTextContent("not approved and paper-eligible");
  });

  it("lets the owner pick several approved strategies but not an unapproved one", async () => {
    const { api } = await import("@/lib/api");
    renderCard();
    expect(screen.getByTestId("autonomous-strategy-strategy-1")).toBeChecked();
    expect(screen.getByTestId("autonomous-strategy-strategy-3")).toBeDisabled();
    expect(screen.getByTestId("autonomous-strategy")).toHaveTextContent("Not approved");
    fireEvent.click(screen.getByTestId("autonomous-strategy-strategy-1"));
    fireEvent.click(screen.getByTestId("autonomous-strategy-strategy-2"));
    save();
    await waitFor(() => expect(api.autonomous.updateSettings).toHaveBeenCalledOnce());
    expect(vi.mocked(api.autonomous.updateSettings).mock.calls[0][0]).toMatchObject({
      strategy_ids: ["strategy-2"],
      strategy_scope: "selected",
    });
  });

  it("saves the every-eligible-strategy mode and locks the checklist", async () => {
    const { api } = await import("@/lib/api");
    renderCard();
    fireEvent.click(screen.getByTestId("autonomous-strategy-scope-all"));
    expect(screen.getByTestId("autonomous-strategy-strategy-2")).toBeDisabled();
    save();
    await waitFor(() => expect(api.autonomous.updateSettings).toHaveBeenCalledOnce());
    expect(vi.mocked(api.autonomous.updateSettings).mock.calls[0][0]).toMatchObject({
      strategy_scope: "all_eligible",
    });
  });

  it("clears the paper bot's risk per trade back to grade risk when left empty, and never sends a daily loss percent", async () => {
    const { api } = await import("@/lib/api");
    renderCard();
    change("autonomous-max-trades", "4");
    save();
    await waitFor(() => expect(api.autonomous.updateSettings).toHaveBeenCalledOnce());
    const body = vi.mocked(api.autonomous.updateSettings).mock.calls[0][0];
    expect(body).toMatchObject({ max_trades_per_day: 4, clear_risk_per_trade_percent: true });
    expect(body).not.toHaveProperty("daily_loss_limit_percent");
  });

  it("saves only account limits when only account fields change", async () => {
    const { api } = await import("@/lib/api");
    renderCard();
    change("risk-default-balance", "25000");
    save();
    await waitFor(() => expect(screen.getByTestId("limits-saved")).toHaveTextContent("Account settings saved."));
    expect(api.autonomous.updateSettings).not.toHaveBeenCalled();
    // A balance change never rescales the stored warning: it goes back as 50.
    expect(api.risk.updateSettings).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ default_account_balance: "25000", max_trades_per_day: 3, daily_loss_limit: "50" }),
    );
    expect(onAccountSaved).toHaveBeenCalledOnce();
  });

  it("sends the stored simulator amount back untouched when neither its percent nor the balance changed", async () => {
    const { api } = await import("@/lib/api");
    render(
      <TradingLimitsCard
        bot={bot}
        account={{ ...account, daily_loss_limit: "7", default_account_balance: "12345" }}
        owner
        ownerReason={null}
        onBotSaved={onBotSaved}
        onAccountSaved={onAccountSaved}
        limits={demoLimits}
      />,
    );
    change("risk-max-trades", "4");
    save();
    await waitFor(() => expect(api.risk.updateSettings).toHaveBeenCalledOnce());
    expect(vi.mocked(api.risk.updateSettings).mock.calls[0][0]).toMatchObject({ daily_loss_limit: "7", daily_target: null });
  });

  it("saves the account cap before the bot cap so a raised account cap is in place", async () => {
    const { api } = await import("@/lib/api");
    const order: string[] = [];
    vi.mocked(api.risk.updateSettings).mockImplementation(async (body) => {
      order.push("account");
      return { ...account, ...body } as UserRiskSettings;
    });
    vi.mocked(api.autonomous.updateSettings).mockImplementation(async (body) => {
      order.push("bot");
      return { ...bot, ...body } as AutonomousTradingSettingsView;
    });
    renderCard();
    change("risk-max-trades", "10");
    change("autonomous-max-trades", "8");
    save();
    await waitFor(() =>
      expect(screen.getByTestId("limits-saved")).toHaveTextContent("Account settings saved. Bot settings saved."),
    );
    expect(order).toEqual(["account", "bot"]);
  });

  it("does not save bot limits when the account save fails", async () => {
    const { api } = await import("@/lib/api");
    vi.mocked(api.risk.updateSettings).mockRejectedValue(new Error("max_trades_per_day invalid"));
    renderCard();
    change("risk-max-trades", "10");
    change("autonomous-max-trades", "8");
    save();
    await waitFor(() =>
      expect(screen.getAllByTestId("limits-error").map((el) => el.textContent)).toEqual([
        "Account settings not saved: max_trades_per_day invalid.",
        "Bot settings not saved: skipped because the account settings failed.",
      ]),
    );
    expect(api.autonomous.updateSettings).not.toHaveBeenCalled();
  });

  it("says the account half saved when only the bot half fails", async () => {
    const { api, ApiError } = await import("@/lib/api");
    vi.mocked(api.autonomous.updateSettings).mockRejectedValue(new ApiError("max_trades_per_day_exceeds_account", 422, null));
    renderCard();
    change("risk-max-trades", "4");
    change("autonomous-max-trades", "25");
    save();
    await waitFor(() =>
      expect(screen.getByTestId("limits-error")).toHaveTextContent(
        "Bot settings not saved (earlier changes were saved): Bot max trades per day cannot exceed",
      ),
    );
    expect(screen.getByTestId("limits-saved")).toHaveTextContent("Account settings saved.");
  });

  it("ignores a second submit while a save is in flight", async () => {
    const { api } = await import("@/lib/api");
    let release: () => void = () => {};
    vi.mocked(api.risk.updateSettings).mockImplementation(
      (body) => new Promise((resolve) => { release = () => resolve({ ...account, ...body } as UserRiskSettings); }),
    );
    renderCard();
    change("risk-default-balance", "25000");
    const form = screen.getByTestId("limits-save").closest("form")!;
    fireEvent.submit(form);
    fireEvent.submit(form);
    release();
    await waitFor(() => expect(screen.getByTestId("limits-saved")).toHaveTextContent("Account settings saved."));
    expect(api.risk.updateSettings).toHaveBeenCalledOnce();
  });

  it("explains a bot cap above the account cap", async () => {
    const { api, ApiError } = await import("@/lib/api");
    vi.mocked(api.autonomous.updateSettings).mockRejectedValue(new ApiError("max_trades_per_day_exceeds_account", 422, null));
    renderCard();
    change("autonomous-max-trades", "25");
    save();
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent("Bot max trades per day cannot exceed the account limit of 3."),
    );
  });

  it("never sends bot settings for a non-owner and keeps account limits savable", async () => {
    const { api } = await import("@/lib/api");
    renderCard(false);
    expect(screen.getByTestId("autonomous-max-trades")).toBeDisabled();
    change("risk-daily-loss-percent", "0.75");
    save();
    await waitFor(() => expect(api.risk.updateSettings).toHaveBeenCalledOnce());
    expect(api.autonomous.updateSettings).not.toHaveBeenCalled();
  });

  it("reads every limit hint from the server bounds, not the client", () => {
    render(
      <TradingLimitsCard
        bot={bot}
        account={account}
        owner
        ownerReason={null}
        onBotSaved={onBotSaved}
        onAccountSaved={onAccountSaved}
        bounds={{
          ...autonomousBounds,
          bot_daily_loss_limit_percent: { ...autonomousBounds.bot_daily_loss_limit_percent, max: "4" },
          bot_risk_per_trade_percent: { ...autonomousBounds.bot_risk_per_trade_percent, max: "3" },
          account_max_trades_per_day: { ...autonomousBounds.account_max_trades_per_day, max: "50" },
        }}
      />,
    );
    const card = screen.getByTestId("trading-limits-card");
    expect(card).toHaveTextContent("Max 3%. Empty: the paper bot sizes by trade grade.");
    expect(card).toHaveTextContent("Allowed Max 10%");
    expect(screen.getByTestId("autonomous-effective-max-trades")).toHaveTextContent("allowed 1–1000");
    expect(screen.getByTestId("risk-max-trades")).toHaveAttribute("min", "1");
    expect(screen.getByTestId("risk-max-trades")).toHaveAttribute("max", "50");
  });

  it("falls back to the ceilings on the bot view without bounds and links the watchlist", () => {
    renderCard();
    const card = screen.getByTestId("trading-limits-card");
    expect(card).toHaveTextContent("Max 5%. Empty: the paper bot sizes by trade grade.");
    expect(screen.getByRole("link", { name: "Edit watchlist" })).toHaveAttribute("href", "/settings/watcher");
  });

  it("resets account limits to defaults", async () => {
    const { api } = await import("@/lib/api");
    renderCard();
    fireEvent.click(screen.getByTestId("risk-settings-reset"));
    expect(screen.getByRole("dialog", { name: "Reset account settings to defaults?" })).toBeInTheDocument();
    expect(api.risk.resetSettings).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("risk-reset-confirm-cancel"));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.risk.resetSettings).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("risk-settings-reset"));
    fireEvent.click(screen.getByTestId("risk-reset-confirm-confirm"));
    await waitFor(() => expect(screen.getByTestId("limits-saved")).toHaveTextContent("Account settings reset to defaults."));
    expect(api.risk.resetSettings).toHaveBeenCalledOnce();
    expect(onAccountSaved).toHaveBeenCalledWith(expect.objectContaining({ using_defaults: true }));
  });
});

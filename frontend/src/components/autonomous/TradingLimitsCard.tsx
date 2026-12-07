"use client";

import { formatStrategyLabel } from "@/lib/format";

import Link from "next/link";
import { FormEvent, type ReactNode, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { api, ApiError } from "@/lib/api";
import type {
  AutonomousStrategyOption,
  AutonomousStrategyScope,
  AutonomousTradingSettingsView,
  TradingLimitsOverview,
  UserRiskSettings,
  UserRiskSettingsUpdate,
} from "@/lib/api/types";
import { amountAsPercent, percentAsAmount, plainNumber } from "@/lib/limits";

import { type Bounds, boundHint, inputLimits } from "./bounds";
import { DemoBotLimits } from "./DemoBotLimits";
import { friendlyError } from "@/lib/api/client";

type BotForm = {
  max_trades_per_day: string;
  risk_per_trade_percent: string;
  strategy_ids: string[];
  strategy_scope: AutonomousStrategyScope;
  symbol: string;
};

/** Simulator amounts are edited as a percent of the simulated balance. */
type AccountForm = {
  daily_loss_percent: string;
  daily_target_percent: string;
  max_trades_per_day: string;
  max_risk_per_trade_percent: string;
  default_account_balance: string;
  timezone: string;
  green_day_protection_enabled: boolean;
  one_loss_stop_enabled: boolean;
  overtrading_guard_enabled: boolean;
  notes: string;
};

function toBotForm(data: AutonomousTradingSettingsView): BotForm {
  return {
    max_trades_per_day: String(data.max_trades_per_day),
    risk_per_trade_percent: plainNumber(data.risk_per_trade_percent),
    strategy_ids: data.strategy_ids ?? (data.strategy_id ? [data.strategy_id] : []),
    strategy_scope: data.strategy_scope ?? "selected",
    symbol: data.symbol ?? "",
  };
}

function toAccountForm(settings: UserRiskSettings): AccountForm {
  return {
    daily_loss_percent: amountAsPercent(settings.daily_loss_limit, settings.default_account_balance),
    daily_target_percent: amountAsPercent(settings.daily_target, settings.default_account_balance),
    max_trades_per_day: String(settings.max_trades_per_day),
    max_risk_per_trade_percent: plainNumber(settings.max_risk_per_trade_percent),
    default_account_balance: plainNumber(settings.default_account_balance),
    timezone: settings.timezone,
    green_day_protection_enabled: settings.green_day_protection_enabled,
    one_loss_stop_enabled: settings.one_loss_stop_enabled,
    overtrading_guard_enabled: settings.overtrading_guard_enabled,
    notes: settings.notes ?? "",
  };
}

const optional = (value: string) => (value.trim() ? value.trim() : null);

/**
 * The API stores the simulator's daily loss warning and target as amounts. An
 * untouched percent sends the stored amount back exactly as it is, even when
 * the simulated balance changes, so a balance edit never rescales them. Only a
 * percent the person typed is turned into an amount, of the balance being saved.
 */
function simulatorAmount(
  percent: string,
  balance: string,
  before: { percent: string; amount: string | null },
): string | null {
  if (percent === before.percent) return before.amount;
  return percent.trim() ? percentAsAmount(percent, balance) : null;
}

function toAccountPayload(form: AccountForm, saved: UserRiskSettings): UserRiskSettingsUpdate {
  const before = toAccountForm(saved);
  const balance = form.default_account_balance.trim();
  return {
    daily_loss_limit: simulatorAmount(form.daily_loss_percent, balance, {
      percent: before.daily_loss_percent,
      amount: saved.daily_loss_limit,
    }),
    daily_target: simulatorAmount(form.daily_target_percent, balance, {
      percent: before.daily_target_percent,
      amount: saved.daily_target,
    }),
    max_trades_per_day: Number(form.max_trades_per_day),
    max_risk_per_trade_percent: form.max_risk_per_trade_percent.trim(),
    default_account_balance: balance,
    timezone: form.timezone.trim() || "UTC",
    green_day_protection_enabled: form.green_day_protection_enabled,
    one_loss_stop_enabled: form.one_loss_stop_enabled,
    overtrading_guard_enabled: form.overtrading_guard_enabled,
    notes: optional(form.notes),
  };
}

function toBotPayload(form: BotForm): Record<string, unknown> {
  const risk = form.risk_per_trade_percent.trim();
  return {
    max_trades_per_day: Number(form.max_trades_per_day),
    strategy_ids: form.strategy_ids,
    strategy_scope: form.strategy_scope,
    symbol: form.symbol || null,
    ...(risk ? { risk_per_trade_percent: risk } : { clear_risk_per_trade_percent: true }),
  };
}

/** Risk per trade the bot may be saved at: above 0% and at most the daily loss budget. */
function demoRiskError(value: string, limits: TradingLimitsOverview): string | null {
  const risk = Number(value.trim());
  const budget = Number(limits.daily_loss_budget_percent);
  if (!value.trim() || !Number.isFinite(risk) || risk <= 0 || (Number.isFinite(budget) && risk > budget)) {
    return `Bot risk per trade not saved: it must be above 0% and at most the daily loss budget (${plainNumber(limits.daily_loss_budget_percent)}%).`;
  }
  return null;
}

export function botValidationMessage(code: string, ceilings: AutonomousTradingSettingsView): string {
  const map: Record<string, string> = {
    daily_loss_limit_exceeds_ceiling: `Bot daily loss limit cannot exceed ${ceilings.max_daily_loss_percent_ceiling}% (code ceiling).`,
    daily_loss_limit_non_positive: "Bot daily loss limit must be greater than 0%.",
    daily_loss_limit_invalid: "Bot daily loss limit must be a number.",
    max_trades_per_day_non_positive: "Bot max trades per day must be at least 1.",
    max_trades_per_day_invalid: "Bot max trades per day must be a whole number.",
    max_trades_per_day_exceeds_account: `Bot max trades per day cannot exceed the account limit of ${ceilings.account_max_trades_per_day}.`,
    risk_per_trade_exceeds_ceiling: `Bot risk per trade cannot exceed ${ceilings.max_risk_per_trade_percent_ceiling}% (paper/demo ceiling).`,
    risk_per_trade_non_positive: "Bot risk per trade must be greater than 0% when set.",
    risk_per_trade_invalid: "Bot risk per trade must be a number when set.",
    symbol_not_watched: "Choose a coin from your monitoring watchlist.",
    strategy_not_available: "Choose enabled strategies only.",
    strategy_selection_conflict: "Could not save the strategy selection. Reload and try again.",
  };
  return map[code] ?? `Could not save bot settings (${code}).`;
}

/** Why the bot would skip this strategy today; null when it can trade it. */
function strategyBlocker(option: AutonomousStrategyOption): string | null {
  if (!option.approved) return "Not approved";
  if (!option.paper_eligible) return "Not paper-eligible (paper loop only; demo can trade it)";
  return null;
}

const same = <T,>(a: T, b: T) => JSON.stringify(a) === JSON.stringify(b);
const selectClass = "min-h-11 w-full rounded-control border border-border-subtle bg-surface-1 px-3";

function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <label className="space-y-1 text-sm">
      <span className="text-text-secondary">{label}</span>
      {children}
      {hint ? <span className="block text-xs text-text-muted">{hint}</span> : null}
    </label>
  );
}

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <fieldset id={id} className="scroll-mt-4 space-y-3" data-testid={`limits-${id}`}>
      <legend className="text-sm font-semibold text-text-primary">{title}</legend>
      {children}
    </fieldset>
  );
}

type Props = {
  bot: AutonomousTradingSettingsView;
  account: UserRiskSettings;
  /** PATCH /autonomous/settings is owner-only; account limits accept traders. */
  owner: boolean;
  ownerReason: string | null;
  onBotSaved: (view: AutonomousTradingSettingsView) => void;
  onAccountSaved: (settings: UserRiskSettings) => void;
  /** GET /autonomous/settings/bounds; null falls back to the ceilings on the bot view. */
  bounds?: Bounds;
  /** GET /autonomous/limits; null when it could not be loaded (rows say "Unavailable"). */
  limits?: TradingLimitsOverview | null;
  /** Called after the demo bot's risk per trade is saved, to reload `limits`. */
  onLimitsChanged?: () => void;
};

/**
 * One form for every limit, all in percent of equity. The first section is what
 * the BloFin demo bot trades under (GET /autonomous/limits). The two trade caps
 * (account: all trades; bot: held to ≤ account) stay separate values. Values
 * that only drive the internal paper simulator sit in their own section. One
 * save writes whichever part changed, account first so a raised account cap is
 * in place before the bot cap is checked against it.
 */
export function TradingLimitsCard({
  bot,
  account,
  owner,
  ownerReason,
  onBotSaved,
  onAccountSaved,
  bounds = null,
  limits = null,
  onLimitsChanged,
}: Props) {
  const [botForm, setBotForm] = useState(() => toBotForm(bot));
  const [accountForm, setAccountForm] = useState(() => toAccountForm(account));
  const savedDemoRisk = plainNumber(limits?.risk_per_trade_percent);
  const [demoRisk, setDemoRisk] = useState<string | null>(null);
  const demoLimits = limits?.risk_model === "demo_v2" && !limits.is_sample;
  // Only the configured risk owner may save the bot's risk row (403 for anyone else).
  const demoEditable = demoLimits && limits?.can_edit_risk === true;
  const riskNote =
    owner && demoLimits && !demoEditable ? "Only the configured risk owner can change the risk per trade." : null;
  const demoDirty = demoEditable && demoRisk !== null && demoRisk.trim() !== savedDemoRisk;
  const [saving, setSaving] = useState(false);
  // Synchronous guard: state updates are async, so a fast double submit could
  // otherwise start two save sequences before `saving` re-renders the button.
  const inFlight = useRef(false);
  const [errors, setErrors] = useState<string[]>([]);
  const [saved, setSaved] = useState<string | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);

  const botDirty = owner && !same(botForm, toBotForm(bot));
  const accountDirty = !same(accountForm, toAccountForm(account));
  const setBot = (patch: Partial<BotForm>) => setBotForm({ ...botForm, ...patch });
  const setAccount = (patch: Partial<AccountForm>) => setAccountForm({ ...accountForm, ...patch });

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (inFlight.current) return;
    inFlight.current = true;
    setSaving(true);
    setErrors([]);
    setSaved(null);
    try {
      const failures: string[] = [];
      const done: string[] = [];
      if (demoDirty && limits && demoRisk !== null) {
        const invalid = demoRiskError(demoRisk, limits);
        if (invalid) {
          failures.push(invalid);
        } else {
          try {
            // The bot's risk row also holds leverage and grade overrides: read it just before
            // saving and send it back unchanged except for the risk per trade.
            const current = await api.riskPolicy.demoBotSettings();
            await api.riskPolicy.updateDemoBotSettings({ ...current, risk_per_trade_pct: demoRisk.trim() });
            setDemoRisk(null);
            onLimitsChanged?.();
            done.push("Bot risk per trade saved.");
          } catch (err) {
            failures.push(`Bot risk per trade not saved: ${friendlyError(err, "unknown error")}.`);
          }
        }
      }
      if (accountDirty && failures.length === 0) {
        try {
          const updated = await api.risk.updateSettings(toAccountPayload(accountForm, account));
          setAccountForm(toAccountForm(updated));
          onAccountSaved(updated);
          done.push("Account settings saved.");
        } catch (err) {
          failures.push(
            `Account settings not saved: ${friendlyError(err, "unknown error")}.`,
          );
          if (botDirty) failures.push("Bot settings not saved: skipped because the account settings failed.");
        }
      }
      if (botDirty && failures.length === 0) {
        try {
          const updated = await api.autonomous.updateSettings(toBotPayload(botForm));
          setBotForm(toBotForm(updated));
          onBotSaved(updated);
          done.push("Bot settings saved.");
        } catch (err) {
          const reason = err instanceof ApiError ? botValidationMessage(err.message, bot) : "unknown error.";
          failures.push(
            done.length ? `Bot settings not saved (earlier changes were saved): ${reason}` : `Bot settings not saved: ${reason}`,
          );
        }
      }
      setErrors(failures);
      setSaved(done.length ? done.join(" ") : null);
    } finally {
      setSaving(false);
      inFlight.current = false;
    }
  }

  async function handleReset() {
    setConfirmReset(false);
    if (inFlight.current) return;
    inFlight.current = true;
    setSaving(true);
    setErrors([]);
    setSaved(null);
    try {
      const updated = await api.risk.resetSettings();
      setAccountForm(toAccountForm(updated));
      onAccountSaved(updated);
      setSaved("Account settings reset to defaults.");
    } catch (err) {
      setErrors([friendlyError(err, "Unable to reset account settings.")]);
    } finally {
      setSaving(false);
      inFlight.current = false;
    }
  }

  // Every hint below is read from the server; nothing here is a client-side limit.
  const botRiskMax = plainNumber(bounds?.bot_risk_per_trade_percent.max ?? bot.max_risk_per_trade_percent_ceiling);
  const accountTradesLimits = bounds ? inputLimits(bounds.account_max_trades_per_day) : { min: "1" };
  const botTradesHint = boundHint(bounds?.bot_max_trades_per_day);
  const accountRiskHint = boundHint(bounds?.account_max_risk_per_trade_percent, "%");
  const effectiveNote = bot.using_defaults
    ? "the bot cap applies once saved"
    : bot.effective_max_trades_per_day < bot.max_trades_per_day
      ? `capped by the account cap of ${bot.account_max_trades_per_day}`
      : `account cap ${bot.account_max_trades_per_day}`;
  const toggle = (label: string, key: "green_day_protection_enabled" | "one_loss_stop_enabled" | "overtrading_guard_enabled", testId: string) => (
    <label className="flex min-h-11 items-center gap-2">
      <input
        type="checkbox"
        data-testid={testId}
        checked={accountForm[key]}
        onChange={(e) => setAccount({ [key]: e.target.checked })}
      />
      {label}
    </label>
  );

  return (
    <Card id="limits" data-testid="trading-limits-card" className="scroll-mt-4">
      <CardHeader>
        <CardTitle>Trading limits</CardTitle>
      </CardHeader>
      <CardContent>
        <form className="space-y-6" onSubmit={(e) => void handleSubmit(e)}>
          <p className="text-xs text-text-muted" data-testid="limits-intro">
            Every limit is a percent of the practice account&apos;s live equity, so it scales as the account changes.
            Dollar figures are today&apos;s equivalents, shown for reference.
          </p>
          <Section id="caps" title="What the bot uses">
            <DemoBotLimits
              limits={limits}
              riskNote={riskNote}
              riskInput={
                demoEditable ? (
                  <Input
                    data-testid="demo-risk-per-trade"
                    aria-label="Risk per trade (% of equity)"
                    inputMode="decimal"
                    className="w-24"
                    value={demoRisk ?? savedDemoRisk}
                    onChange={(e) => setDemoRisk(e.target.value)}
                  />
                ) : null
              }
            />
          </Section>
          <Section id="trades" title="Max trades per day">
            <div className="grid gap-4 md:grid-cols-2">
              <Field label="Account cap: all trades, manual and bot">
                <Input
                  data-testid="risk-max-trades"
                  type="number"
                  {...accountTradesLimits}
                  value={accountForm.max_trades_per_day}
                  onChange={(e) => setAccount({ max_trades_per_day: e.target.value })}
                />
              </Field>
              <Field
                label="Bot cap: the bot's own trades (≤ account cap)"
                hint={
                  <span data-testid="autonomous-effective-max-trades">
                    Effective {bot.effective_max_trades_per_day} · {effectiveNote}
                    {botTradesHint ? ` · allowed ${botTradesHint}` : ""}
                  </span>
                }
              >
                <Input
                  data-testid="autonomous-max-trades"
                  inputMode="numeric"
                  disabled={!owner}
                  value={botForm.max_trades_per_day}
                  onChange={(e) => setBot({ max_trades_per_day: e.target.value })}
                />
              </Field>
            </div>
          </Section>
          <Section id="target" title="Strategy and coin">
            <div className="grid gap-4 md:grid-cols-2">
              <div className="space-y-2 text-sm" role="group" aria-labelledby="autonomous-strategy-label" data-testid="autonomous-strategy">
                <span id="autonomous-strategy-label" className="text-text-secondary">
                  Strategies (long or short)
                </span>
                <label className="flex min-h-11 items-center gap-2">
                  <input
                    type="radio"
                    name="autonomous-strategy-scope"
                    data-testid="autonomous-strategy-scope-selected"
                    disabled={!owner}
                    checked={botForm.strategy_scope === "selected"}
                    onChange={() => setBot({ strategy_scope: "selected" })}
                  />
                  Only the strategies ticked below
                </label>
                <label className="flex min-h-11 items-center gap-2">
                  <input
                    type="radio"
                    name="autonomous-strategy-scope"
                    data-testid="autonomous-strategy-scope-all"
                    disabled={!owner}
                    checked={botForm.strategy_scope === "all_eligible"}
                    onChange={() => setBot({ strategy_scope: "all_eligible" })}
                  />
                  Every approved and enabled strategy
                </label>
                <ul className="space-y-1 border-l border-border-subtle pl-3">
                  {bot.strategy_options.map((option) => {
                    const checked = botForm.strategy_ids.includes(option.strategy_id);
                    const blocker = strategyBlocker(option);
                    return (
                      <li key={option.strategy_id}>
                        <label className="flex min-h-11 items-center gap-2">
                          <input
                            type="checkbox"
                            data-testid={`autonomous-strategy-${option.strategy_id}`}
                            // Unapproved strategies can be unticked but not newly picked.
                            disabled={!owner || botForm.strategy_scope === "all_eligible" || (!option.approved && !checked)}
                            checked={checked}
                            onChange={() =>
                              setBot({
                                strategy_ids: checked
                                  ? botForm.strategy_ids.filter((id) => id !== option.strategy_id)
                                  : [...botForm.strategy_ids, option.strategy_id],
                              })
                            }
                          />
                          <span>{formatStrategyLabel(option.name)}</span>
                          {blocker ? <span className="text-xs text-text-muted">· {blocker}</span> : null}
                        </label>
                      </li>
                    );
                  })}
                </ul>
                <span className="block text-xs text-text-muted">
                  {bot.strategy_options.length === 0
                    ? "No enabled strategies yet. Enable one under Strategies."
                    : "The bot trades approved and enabled strategies. The internal paper loop also needs paper eligibility; the practice account does not. One open or pending trade per coin: the first setup wins."}
                </span>
              </div>
              <Field
                label="Coin (from watchlist)"
                hint={
                  <span data-testid="autonomous-symbol-hint">
                    {bot.symbol_options.length === 0 ? "No enabled coins on the watchlist. " : null}
                    <Link href="/settings/watcher" className="underline">
                      Edit watchlist
                    </Link>
                  </span>
                }
              >
                <select
                  data-testid="autonomous-symbol"
                  className={selectClass}
                  disabled={!owner}
                  value={botForm.symbol}
                  onChange={(e) => setBot({ symbol: e.target.value })}
                >
                  <option value="">Select coin</option>
                  {bot.symbol_options.map((symbol) => (
                    <option key={symbol} value={symbol}>
                      {symbol}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
          </Section>
          <details className="text-sm" data-testid="limits-paper-simulator">
            <summary className="min-h-11 cursor-pointer text-text-secondary">Paper simulator (not the practice account)</summary>
            <div className="space-y-4 pt-2">
              <p className="text-xs text-text-muted">
                These values drive the internal paper simulator and manual paper trades.{" "}
                {limits?.risk_model === "demo_v2"
                  ? "The bot on the practice account does not read them; it uses the limits above. "
                  : limits?.practice_account_linked
                    ? "While the practice account's percent limits are off, the bot also sizes practice-account orders with \"Paper bot: risk per trade\" below. "
                    : null}
                Percentages here are of the simulated balance.
              </p>
              <div className="grid gap-4 md:grid-cols-2">
                <Field
                  label="Simulated balance"
                  hint={
                    accountForm.default_account_balance.trim() !== toAccountForm(account).default_account_balance
                      ? "The saved daily loss warning and profit target keep their amounts; their percent of the new balance changes."
                      : "The simulator's starting balance. Size = balance × risk % ÷ stop distance."
                  }
                >
                  <Input
                    data-testid="risk-default-balance"
                    value={accountForm.default_account_balance}
                    onChange={(e) => setAccount({ default_account_balance: e.target.value })}
                  />
                </Field>
                <Field label="Max risk per trade (%)" hint={accountRiskHint ? `Allowed ${accountRiskHint}` : undefined}>
                  <Input
                    data-testid="risk-max-risk-percent"
                    value={accountForm.max_risk_per_trade_percent}
                    onChange={(e) => setAccount({ max_risk_per_trade_percent: e.target.value })}
                  />
                </Field>
                <Field
                  label="Paper bot: risk per trade (%)"
                  hint={`Max ${botRiskMax}%. ${
                    bot.using_defaults
                      ? "Applies once you save."
                      : bot.risk_per_trade_percent
                        ? `The paper bot sizes every trade at ${plainNumber(bot.risk_per_trade_percent)}%.`
                        : "Empty: the paper bot sizes by trade grade."
                  }`}
                >
                  <Input
                    data-testid="autonomous-risk-per-trade"
                    inputMode="decimal"
                    placeholder="Grade-based"
                    disabled={!owner}
                    value={botForm.risk_per_trade_percent}
                    onChange={(e) => setBot({ risk_per_trade_percent: e.target.value })}
                  />
                </Field>
                <Field label="Daily loss warning (% of simulated balance)" hint="Warning only. It does not stop trading.">
                  <Input
                    data-testid="risk-daily-loss-percent"
                    inputMode="decimal"
                    placeholder="Off"
                    value={accountForm.daily_loss_percent}
                    onChange={(e) => setAccount({ daily_loss_percent: e.target.value })}
                  />
                </Field>
                <Field label="Daily profit target (% of simulated balance)">
                  <Input
                    data-testid="risk-daily-target-percent"
                    inputMode="decimal"
                    placeholder="Off"
                    value={accountForm.daily_target_percent}
                    onChange={(e) => setAccount({ daily_target_percent: e.target.value })}
                  />
                </Field>
                {limits ? (
                  <p className="self-end text-xs text-text-muted" data-testid="limits-simulator-stop">
                    Simulator stop: −{plainNumber(limits.simulator_equity_stop_percent)}% of the simulated balance on
                    the day. It switches the kill switch on. Read-only.
                  </p>
                ) : null}
              </div>
            </div>
          </details>
          <details className="text-sm">
            <summary className="min-h-11 cursor-pointer text-text-secondary">More account rules (timezone, guards)</summary>
            <div className="space-y-4 pt-2">
              <Field label="Timezone">
                <Input data-testid="risk-timezone" value={accountForm.timezone} onChange={(e) => setAccount({ timezone: e.target.value })} />
              </Field>
              <div className="text-text-secondary">
                {toggle("Green day protection", "green_day_protection_enabled", "risk-green-day")}
                {toggle("One loss stop", "one_loss_stop_enabled", "risk-one-loss-stop")}
                {toggle("Overtrading guard", "overtrading_guard_enabled", "risk-overtrading-guard")}
              </div>
              <Field label="Notes (optional)">
                <Input data-testid="risk-notes" value={accountForm.notes} onChange={(e) => setAccount({ notes: e.target.value })} />
              </Field>
            </div>
          </details>
          {account.using_defaults ? (
            <p className="text-xs text-warning" data-testid="risk-using-defaults">
              Account settings use defaults until you save.
            </p>
          ) : null}
          {errors.map((message) => (
            <p key={message} className="text-sm text-danger" role="alert" data-testid="limits-error">
              {message}
            </p>
          ))}
          {saved ? (
            <p className="text-sm text-success" role="status" data-testid="limits-saved">
              {saved}
            </p>
          ) : null}
          <div className="flex flex-wrap items-baseline gap-3">
            <Button type="submit" disabled={saving || (!botDirty && !accountDirty && !demoDirty)} data-testid="limits-save">
              {saving ? "Saving…" : "Save limits"}
            </Button>
            <Button type="button" variant="secondary" disabled={saving} onClick={() => setConfirmReset(true)} data-testid="risk-settings-reset">
              Reset account defaults
            </Button>
            <ConfirmDialog
              open={confirmReset}
              title="Reset account settings to defaults?"
              description={
                <>
                  The account trade cap, the paper simulator values (balance, risk per trade, daily loss warning
                  and target), timezone and guards return to the system defaults. Unsaved edits in this form are
                  discarded. A simulated balance change is audited and reaches the simulator equity stop from the
                  next UTC day. The kill switch and the bot&apos;s limits are not changed.
                </>
              }
              confirmLabel="Reset to defaults"
              confirmVariant="destructive"
              onConfirm={() => void handleReset()}
              onCancel={() => setConfirmReset(false)}
              testId="risk-reset-confirm"
            />
            {ownerReason ? (
              <p className="text-sm text-text-muted" data-testid="autonomous-save-owner-reason">
                Bot settings: {ownerReason}
              </p>
            ) : null}
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

import { skipReasonLabel } from "@/lib/bot-reasons";
import type {
  ChartTimeframe,
  DayReviewFamily,
  DayReviewOutcome,
  DayReviewSetup,
} from "@/lib/api/research-day-review";

export const TIMEFRAMES: readonly ChartTimeframe[] = ["5m", "15m", "30m", "1h", "4h", "1d"];
const TF_SECONDS: Record<ChartTimeframe, number> = { "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400 };
const DAY_MS = 86_400_000;
// Days of context before / after on each chart timeframe (always under the API's 500 candles).
// 5m: a day and a bit (about 460 candles); 1D: two months of context.
const PAD_DAYS: Record<ChartTimeframe, [number, number]> = {
  "5m": [0.3, 0.3],
  "15m": [1, 1],
  "30m": [3, 1],
  "1h": [6, 2],
  "4h": [30, 5],
  "1d": [60, 5],
};

// Setup charts are tighter: the pattern and the trade, not the whole week.
const SETUP_PAD_DAYS: Record<ChartTimeframe, [number, number]> = {
  "5m": [0.25, 0.75],
  "15m": [0.5, 1],
  "30m": [1, 1.5],
  "1h": [2, 3],
  "4h": [10, 10],
  "1d": [60, 10],
};

export const OUTCOME_LABEL: Record<DayReviewOutcome, string> = {
  traded: "Traded",
  turned_down: "Turned down",
  never_confirmed: "Never confirmed",
};
export const FAMILY_LABEL: Record<DayReviewFamily, string> = { nested: "Nested", d_line: "D-line", sfp: "SFP" };
/** Theme tokens for each outcome (traded green, turned down orange, never confirmed grey). */
export const OUTCOME_TOKEN: Record<DayReviewOutcome, string> = {
  traded: "--color-success",
  turned_down: "--color-highlight",
  never_confirmed: "--color-text-muted",
};

export type DayReviewFilters = { coin: string; family: "all" | DayReviewFamily; outcome: "all" | DayReviewOutcome };
export const ALL_FILTERS: DayReviewFilters = { coin: "all", family: "all", outcome: "all" };

export function todayUtc(now: Date = new Date()): string {
  return now.toISOString().slice(0, 10);
}

export function formatR(value: number): string {
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return `${sign}${Math.abs(value).toFixed(2)} R`;
}

export function filterSetups(setups: readonly DayReviewSetup[], filters: DayReviewFilters): DayReviewSetup[] {
  return setups.filter(
    (s) =>
      (filters.coin === "all" || s.symbol === filters.coin) &&
      (filters.family === "all" || s.family === filters.family) &&
      (filters.outcome === "all" || s.outcome === filters.outcome),
  );
}

/** "151 setups · 25 reached the final check · 1 traded · taking all eligible would have made +X R" */
export function summaryLine(setups: readonly DayReviewSetup[]): string {
  const eligible = setups.filter((s) => s.reached_final_check);
  const simulated = eligible.filter((s) => s.sim?.r != null);
  const total = simulated.reduce((sum, s) => sum + (s.sim?.r ?? 0), 0);
  const traded = setups.filter((s) => s.outcome === "traded").length;
  const parts = [
    `${setups.length} ${setups.length === 1 ? "setup" : "setups"}`,
    `${eligible.length} reached the final check`,
    `${traded} traded`,
  ];
  parts.push(
    simulated.length
      ? `taking all eligible would have made ${formatR(Math.round(total * 100) / 100)}`
      : "nothing eligible to simulate",
  );
  return parts.join(" · ");
}

export function coinsOf(setups: readonly DayReviewSetup[]): string[] {
  return [...new Set(setups.map((s) => s.symbol))].sort();
}

function dayStartMs(day: string): number {
  return Date.parse(`${day}T00:00:00Z`);
}

/** Candle window for the day overview chart. */
export function dayWindow(day: string, tf: ChartTimeframe): { start: string; end: string } {
  const [before, after] = PAD_DAYS[tf];
  const start = dayStartMs(day);
  return {
    start: new Date(start - before * DAY_MS).toISOString(),
    end: new Date(start + (1 + after) * DAY_MS).toISOString(),
  };
}

export function setupTime(setup: DayReviewSetup): string {
  return setup.plan?.confirmed_at ?? setup.observed_at;
}

/** Candle window centred on one setup. */
export function setupWindow(setup: DayReviewSetup, tf: ChartTimeframe): { start: string; end: string } {
  const [before, after] = SETUP_PAD_DAYS[tf];
  const at = Date.parse(setupTime(setup));
  return {
    start: new Date(at - before * DAY_MS).toISOString(),
    end: new Date(at + after * DAY_MS).toISOString(),
  };
}

/** Epoch seconds of the candle (of ``tf``) that contains ``iso``. */
export function snapTime(iso: string, tf: ChartTimeframe): number {
  const seconds = Math.floor(Date.parse(iso) / 1000);
  return seconds - (seconds % TF_SECONDS[tf]);
}

const EXTRA_SKIP: Record<string, string> = {
  not_evaluated: "Not evaluated by the bot",
  autonomous_symbol_position_open: "Coin already in a trade",
  sfp_forward_test_stopped: "SFP forward test has stopped",
  sfp_forward_test_start_missing: "SFP forward test has no start date",
  sfp_quote_reward_risk_below_minimum: "Reward too small for the risk",
};

/** The recorded skip reason in plain words (never a raw code). */
export function skipReasonText(code: string | null): string | null {
  if (!code) return null;
  return EXTRA_SKIP[code.trim().toLowerCase()] ?? skipReasonLabel(code);
}

const NOT_SIMULATED: Record<string, string> = {
  price_through_stop_at_entry: "Price was already through the stop at the entry.",
  price_past_first_target_at_entry: "Price was already past the first target at the entry.",
  no_candles_after_confirmation: "No candles after the confirmation yet.",
  candles_unavailable: "Candles could not be read; retried on the next run.",
  simulation_error: "This setup could not be simulated; retried on the next run.",
  no_plan: "No entry, stop and target were recorded.",
  no_target: "No target was recorded.",
  invalidated_by_price: "The plan was invalid at the entry price.",
};

export function notSimulatedText(reason: string | null): string {
  return (reason && NOT_SIMULATED[reason]) || "Not simulated.";
}

export const EVENT_LABEL: Record<string, string> = {
  pattern_start: "Start",
  impulse: "Impulse",
  pullback: "Pullback",
  confirmation: "Confirmed",
  entry: "Entry",
  tp1: "TP1",
  tp2: "TP2",
  tp3: "TP3",
  stop: "Exit",
  breakeven: "Break-even",
  trail: "Trail",
  open: "Open",
};

/** Result in R for one setup: real when traded, simulated otherwise. */
export function setupResult(setup: DayReviewSetup): { text: string; kind: "real" | "simulated" | "none"; value: number | null } {
  if (setup.outcome === "traded" && setup.real) {
    if (setup.real.status === "open") return { text: "Open (real trade)", kind: "real", value: null };
    if (setup.real.r != null) return { text: `${formatR(setup.real.r)} (real, after fees)`, kind: "real", value: setup.real.r };
  }
  const sim = setup.sim;
  if (!sim) return { text: "No plan to simulate", kind: "none", value: null };
  if (sim.status === "not_simulated" || sim.r == null) return { text: notSimulatedText(sim.reason), kind: "none", value: null };
  const open = sim.status === "open" ? ", still open at the last price" : "";
  return { text: `${formatR(sim.r)} (simulated${open})`, kind: "simulated", value: sim.r };
}

export function setupTitle(setup: DayReviewSetup): string {
  const time = new Date(setupTime(setup)).toISOString().slice(11, 16);
  const stage = setup.stage && !setup.stage.startsWith("dline_") ? ` ${setup.stage}` : "";
  return `${time} UTC · ${FAMILY_LABEL[setup.family]}${stage} ${setup.direction} ${setup.timeframe}`;
}

/** A price for display: 2 decimals from 100 up, otherwise up to 6 decimals. */
export function formatPrice(value: number): string {
  return value.toLocaleString("en-US", { maximumFractionDigits: Math.abs(value) >= 100 ? 2 : 6 });
}

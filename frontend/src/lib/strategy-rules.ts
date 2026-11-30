/**
 * A strategy spec as plain rule lines: a label, the value with its unit, and a
 * one-line explanation. Internal fields (schema markers, names, ids) are left
 * out; an unknown parameter gets a humanised label, never its raw key.
 */

export interface RuleLine {
  label: string;
  value: string;
  hint?: string;
}

type Value = unknown;
type Format = (value: Value, timeframe: string | undefined) => string | null;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const HIDDEN = new Set(["kind", "version", "spec_version", "name", "provisional", "paper_only", "retest_policy"]);
const MINUTES: Record<string, number> = { m: 1, h: 60, d: 1440, w: 10080 };

function num(value: Value): number | null {
  const n = typeof value === "number" ? value : typeof value === "string" ? Number(value) : Number.NaN;
  return Number.isFinite(n) ? n : null;
}

function trim(n: number): string {
  return n.toLocaleString("en-US", { maximumFractionDigits: 2 });
}

function duration(minutes: number): string {
  if (minutes % 1440 === 0) return `${minutes / 1440} d`;
  if (minutes % 60 === 0) return `${minutes / 60} h`;
  return minutes > 60 ? `${trim(minutes / 60)} h` : `${minutes} min`;
}

const percent = (n: number) => `${trim(n * 100)}%`;

const pct: Format = (v) => (num(v) == null ? null : percent(num(v)!));

const candles: Format = (v, timeframe) => {
  const n = num(v);
  if (n == null) return null;
  const text = `${trim(n)} ${n === 1 ? "candle" : "candles"}`;
  const match = timeframe?.match(/^(\d+)([mhdw])$/);
  if (!match) return text;
  return `${text} (${duration(n * Number(match[1]) * MINUTES[match[2]!]!)} on ${timeframe})`;
};

const count =
  (one: string, many: string): Format =>
  (v) => {
    const n = num(v);
    return n == null ? null : `${trim(n)} ${n === 1 ? one : many}`;
  };

const atr: Format = (v) => (num(v) == null ? null : `${trim(num(v)!)} × ATR`);
const ratio: Format = (v) => (num(v) == null ? null : `${trim(num(v)!)} : 1`);
const degrees: Format = (v) => (num(v) == null ? null : `${trim(num(v)!)}°`);
const share: Format = (v) => (num(v) == null ? null : `${percent(num(v)!)} of the position`);
const orNone =
  (format: Format, none: string): Format =>
  (v, tf) =>
    num(v) === 0 ? none : format(v, tf);
const choice =
  (labels: Record<string, string>): Format =>
  (v) =>
    typeof v === "string" ? (labels[v] ?? humanise(v)) : null;

const SWINGS = "Candles on each side that make a swing high or low";
const RULES: Record<string, { label: string; format: Format; hint?: string }> = {
  symbol: { label: "Coin", format: (v) => (typeof v === "string" ? v : null) },
  direction: { label: "Direction", format: choice({ long: "Long", short: "Short" }) },
  trigger_timeframe: { label: "Timeframe", format: (v) => (typeof v === "string" ? v : null) },
  // Nested Continuation
  pivot_sensitivity: { label: "Swing sensitivity", format: count("candle", "candles"), hint: SWINGS },
  minimum_impulse: { label: "Minimum impulse", format: (v) => (pct(v, undefined) ? `${pct(v, undefined)} move` : null), hint: "Smallest first move that counts" },
  retracement_duration: { label: "Retracement duration", format: candles, hint: "Longest pullback allowed" },
  structural_invalidation: { label: "Invalidation buffer", format: orNone(pct, "None"), hint: "Extra room past the swing before the setup is cancelled" },
  confirmation_window: { label: "Confirmation window", format: candles, hint: "Time allowed for the entry signal" },
  relative_volume_threshold: { label: "Minimum volume", format: orNone((v) => `${trim(num(v)!)}× average`, "Not required") },
  entry_trigger: { label: "Entry", format: choice({ closed_break_of_impulse_extreme: "Candle closes beyond the impulse high/low" }) },
  max_sequence_bars: { label: "Pattern must complete within", format: candles },
  // SFP
  level_lookback: { label: "Level lookback", format: candles, hint: "How far back swing levels are found" },
  pivot_width: { label: "Swing sensitivity", format: count("candle", "candles"), hint: SWINGS },
  minimum_level_significance: { label: "Minimum level strength", format: pct },
  equal_level_tolerance: { label: "Equal-level tolerance", format: pct, hint: "Levels this close count as one" },
  reclaim_window: { label: "Reclaim window", format: candles, hint: "Time for price to close back inside the level" },
  breakout_confirmation_closes: { label: "Confirmation closes", format: count("candle close", "candle closes") },
  structural_invalidation_buffer: { label: "Invalidation buffer", format: orNone(pct, "None") },
  expiry_bars: { label: "Setup expires after", format: candles },
  required_evidence_max_age_bars: { label: "Data must be newer than", format: candles },
  quality_lookback: { label: "Quality lookback", format: candles },
  htf_alignment_tolerance: { label: "Higher-timeframe tolerance", format: pct },
  stop_buffer: { label: "Stop buffer", format: pct, hint: "Stop distance beyond the sweep" },
  min_stop_ticks: { label: "Minimum stop distance", format: count("price step", "price steps") },
  min_stop_atr_multiple: { label: "Minimum stop distance (volatility)", format: atr, hint: "ATR is the average candle range" },
  confirmation: { label: "Entry", format: choice({ closed_break_of_reclaim_extreme: "Candle closes beyond the reclaim high/low" }) },
  approach_proximity: { label: "Approach alert distance", format: pct },
  approach_cooldown_seconds: { label: "Approach alert pause", format: (v) => (num(v) == null ? null : duration(num(v)! / 60)) },
  // D-line
  lookback: { label: "Trendline lookback", format: candles },
  minimum_touches: { label: "Minimum touches", format: count("touch", "touches") },
  preferred_touches: { label: "Preferred touches", format: count("touch", "touches") },
  minimum_touch_separation: { label: "Candles between touches", format: candles },
  minimum_separation: { label: "Candles between touches", format: candles },
  touch_tolerance_atr: { label: "Touch tolerance", format: atr, hint: "ATR is the average candle range" },
  touch_atr: { label: "Touch tolerance", format: atr, hint: "ATR is the average candle range" },
  atr_period: { label: "Volatility (ATR) period", format: candles },
  atr_per_bar_at_45_degrees: { label: "Slope that counts as 45°", format: (v) => (atr(v, undefined) ? `${atr(v, undefined)} per candle` : null) },
  ideal_angle_degrees: { label: "Ideal line angle", format: degrees },
  angle_tolerance_degrees: { label: "Angle tolerance", format: (v) => (degrees(v, undefined) ? `± ${degrees(v, undefined)}` : null) },
  confidence_at_band_edge: { label: "Confidence at the angle limit", format: pct },
  two_touch_quality_factor: { label: "Two-touch line quality", format: pct },
  htf_pivot_width: { label: "Higher-timeframe swing sensitivity", format: count("candle", "candles") },
  htf_lookback: { label: "Higher-timeframe lookback", format: count("candle", "candles") },
  entry_mode: {
    label: "Entry",
    format: choice({
      split: "Part at the breakout, the rest at a retest of the line",
      breakout: "At the breakout",
      retest: "On a retest of the line",
    }),
  },
  breakout_fraction: { label: "Bought at the breakout", format: share },
  retest_expiry_bars: { label: "Retest order expires after", format: candles },
  retest_window: { label: "Retest window", format: candles },
  retest_tolerance_atr: { label: "Retest tolerance", format: atr },
  signal_expiry_bars: { label: "Signal expires after", format: candles },
  stop_buffer_ticks: { label: "Stop buffer", format: count("price step", "price steps") },
  stop_buffer_atr: { label: "Stop buffer", format: atr },
  break_buffer_atr: { label: "Breakout buffer", format: atr },
  minimum_stop_ticks: { label: "Minimum stop distance", format: count("price step", "price steps") },
  tp1_distance_fraction: { label: "First target distance", format: pct },
  tp1_fraction: { label: "Closed at target 1", format: share },
  tp2_fraction: { label: "Closed at target 2", format: share },
  tp3_fraction: { label: "Closed at target 3", format: share },
  runner_fraction: { label: "Left to run", format: share },
  runner_trail_lookback_bars: { label: "Runner trailing stop", format: candles },
  minimum_reward_risk: { label: "Minimum reward to risk", format: ratio },
  minimum_rr: { label: "Minimum reward to risk", format: ratio },
  risk_fraction: { label: "Risk per trade", format: pct },
  max_attempts_per_line: { label: "Attempts per line", format: count("attempt", "attempts") },
  attempt_cap: { label: "Attempts per line", format: count("attempt", "attempts") },
};

/** Two keys read better as one range line. */
const RANGES: Array<{ min: string; max: string; label: string; suffix: string; format: Format; hint?: string }> = [
  { min: "retracement_depth", max: "maximum_retracement", label: "Retracement", suffix: " of the impulse", format: pct, hint: "How far the pullback may go" },
  { min: "minimum_sweep_depth", max: "maximum_sweep_depth", label: "Sweep depth", suffix: " beyond the level", format: pct, hint: "How far price pokes past the level" },
  { min: "slope_min_atr", max: "slope_max_atr", label: "Line slope", suffix: " per candle", format: atr },
];

export function humanise(key: string): string {
  const text = key.replaceAll("_", " ").replace(/\s+/g, " ").trim().toLowerCase();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function generic(value: Value): string | null {
  if (value == null || value === "") return null;
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return trim(value);
  if (typeof value === "string") return UUID.test(value) ? null : humanise(value);
  if (Array.isArray(value) && value.every((v) => typeof v !== "object")) return value.map(String).join(", ") || null;
  return null;
}

export function ruleLines(spec: object): RuleLine[] {
  const { parameters, ...top } = spec as Record<string, Value> & { parameters?: Record<string, Value> };
  const timeframe = typeof top.trigger_timeframe === "string" ? top.trigger_timeframe : undefined;
  const values: Record<string, Value> = { ...top, ...(parameters ?? {}) };
  const lines: RuleLine[] = [];
  const used = new Set<string>();
  for (const [key, value] of Object.entries(values)) {
    if (used.has(key) || HIDDEN.has(key) || key.endsWith("_id")) continue;
    const range = RANGES.find((r) => r.min === key || r.max === key);
    if (range) {
      used.add(range.min).add(range.max);
      const low = range.format(values[range.min], timeframe);
      const high = range.format(values[range.max], timeframe);
      const text = low && high ? `${low}–${high}` : low ? `at least ${low}` : high ? `up to ${high}` : null;
      if (text) lines.push({ label: range.label, value: `${text}${range.suffix}`, hint: range.hint });
      continue;
    }
    const rule = RULES[key];
    const text = rule ? rule.format(value, timeframe) : generic(value);
    if (text) lines.push({ label: rule?.label ?? humanise(key), value: text, hint: rule?.hint });
  }
  return lines;
}

import type { ApplyResult, Idea, IdeaExample, IdeaFamily, IdeaTimeframe, SetupFamily } from "@/lib/api/research-ideas";
import type { ResearchLabData, ResearchRun } from "@/lib/research-lab";

/**
 * Research -> Ideas: the status shown on each card is derived. The API stores draft /
 * confirmed / withdrawn; tested results come from the lab export (research-lab.json), matched
 * by idea id (runs carry `ideaId`; `ideaOutcomes` lists ideas the lab could not express).
 * Mirrors `app/services/research_ideas.lab_results` in the backend.
 */
export type IdeaStatus =
  | "draft"
  | "withdrawn"
  | "waiting"
  | "passed_dev"
  | "failed_dev"
  | "passed_holdout"
  | "failed_holdout"
  | "not_expressible";

export type IdeaResult = { status: Exclude<IdeaStatus, "draft" | "withdrawn" | "waiting">; run: ResearchRun | null; note: string | null; date: string | null };

export const STATUS_LABEL: Record<IdeaStatus, string> = {
  draft: "Draft",
  withdrawn: "Withdrawn",
  waiting: "Confirmed, waiting for tonight's run",
  passed_dev: "Tested: passed dev",
  failed_dev: "Tested: failed dev",
  passed_holdout: "Tested: passed holdout",
  failed_holdout: "Tested: failed holdout",
  not_expressible: "Tested: could not be expressed",
};

export const FAMILY_LABEL: Record<IdeaFamily, string> = {
  nested: "Nested",
  dline: "D-line",
  sfp: "SFP",
  all: "All strategies",
};

export const TIMEFRAMES: readonly IdeaTimeframe[] = ["15m", "30m", "1h", "4h"];

/** Index the lab export by idea id. A holdout run outranks a dev run; the newest wins. */
export function labResults(lab: Pick<ResearchLabData, "runs" | "ideaOutcomes">): Map<string, IdeaResult> {
  const out = new Map<string, IdeaResult>();
  for (const o of lab.ideaOutcomes ?? []) {
    out.set(o.ideaId, { status: "not_expressible", run: null, note: o.note || null, date: o.date });
  }
  const rank = (r: ResearchRun) => `${r.set === "holdout" ? 1 : 0}|${r.timestamp}|${r.key}`;
  const runs = lab.runs.filter((r) => r.ideaIds?.length).sort((a, b) => (rank(a) < rank(b) ? -1 : rank(a) > rank(b) ? 1 : 0));
  for (const run of runs) {
    const stage = run.set === "holdout" ? "holdout" : "dev";
    // Several ideas can share one candidate (an idea that duplicated a candidate already tested).
    for (const ideaId of run.ideaIds) {
      out.set(ideaId, {
        status: `${run.passed ? "passed" : "failed"}_${stage}` as IdeaResult["status"],
        run,
        note: null,
        date: run.timestamp.slice(0, 10),
      });
    }
  }
  return out;
}

export function ideaStatus(idea: Pick<Idea, "id" | "status">, results: Map<string, IdeaResult>): IdeaStatus {
  if (idea.status !== "confirmed") return idea.status;
  return results.get(idea.id)?.status ?? "waiting";
}

export function isTested(status: IdeaStatus): boolean {
  return status !== "draft" && status !== "withdrawn" && status !== "waiting";
}

/**
 * Place in the nightly queue of each confirmed idea still waiting (1-based), in confirmation
 * order. Positions above the nightly limit wait for a later night.
 */
export function queuePositions(ideas: readonly Idea[], results: Map<string, IdeaResult>): Map<string, number> {
  const waiting = ideas
    .filter((i) => ideaStatus(i, results) === "waiting")
    .sort((a, b) => confirmedTime(a) - confirmedTime(b) || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  return new Map(waiting.map((idea, index) => [idea.id, index + 1]));
}

/** Confirmation time in milliseconds. Offsets and fractions differ between rows ("+00:00" vs
 * "Z", with or without microseconds), so strings do not sort in time order. */
function confirmedTime(idea: Pick<Idea, "confirmed_at">): number {
  const ms = idea.confirmed_at ? Date.parse(idea.confirmed_at) : Number.NaN;
  return Number.isNaN(ms) ? Number.MAX_SAFE_INTEGER : ms;
}

/** The passing lab row an apply request is based on, in the API's shape. */
export function applyResultFrom(result: IdeaResult): ApplyResult | null {
  const run = result.run;
  if (!run || (result.status !== "passed_dev" && result.status !== "passed_holdout")) return null;
  return {
    run_key: run.key,
    status: result.status,
    timestamp: run.timestamp,
    fingerprint: run.fingerprint ?? "",
    diff: run.diff,
    ci_low: run.ciLow,
    ci_high: run.ciHigh,
    losers_fixed: run.losersFixed,
    winners_broken: run.winnersBroken,
    periods_better: run.periodsBetter,
    periods_total: run.periodsTotal,
  };
}

export function queueText(position: number, limit: number): string {
  if (position <= limit) return `Waiting for tonight's run (${position} of ${limit} tonight).`;
  const night = Math.ceil(position / limit);
  return `Waiting for a later night: tonight's ${limit} places are taken; this idea runs on night ${night}, in order.`;
}

export function resultsHref(run: ResearchRun): string {
  return `/research?tab=results&run=${encodeURIComponent(run.key)}`;
}

// --------------------------------------------------------------------------- //
// Prefill from Day review ("Turn into an idea")
// --------------------------------------------------------------------------- //

export type IdeaPrefill = {
  family: IdeaFamily;
  coins: string[];
  timeframe: IdeaTimeframe | null;
  example: IdeaExample | null;
  /** Words for the "What should change?" box (from a Week review note). */
  text?: string;
};

const DAY_REVIEW_FAMILY: Record<string, SetupFamily> = { nested: "nested", d_line: "dline", dline: "dline", sfp: "sfp" };
const SYMBOL = /^[A-Z0-9]{2,30}$/;
const KEY = /^[0-9a-f]{32}$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;

/** The Ideas tab URL that opens the form prefilled with one Day review setup. */
export function ideaFromSetupHref(setup: {
  key: string;
  symbol: string;
  timeframe: string;
  family: string;
  direction: string;
  day: string;
  description: string;
}): string {
  const q = new URLSearchParams({
    tab: "ideas",
    new: "1",
    symbol: setup.symbol,
    timeframe: setup.timeframe,
    family: setup.family,
    day: setup.day,
    setup: setup.key,
    note: setup.description.slice(0, 200),
  });
  return `/research?${q.toString()}`;
}

/** Read the prefill back from the query string; anything malformed is dropped. */
export function prefillFromParams(params: URLSearchParams): IdeaPrefill | null {
  if (params.get("new") !== "1") return null;
  const family = DAY_REVIEW_FAMILY[params.get("family") ?? ""] ?? null;
  const symbol = params.get("symbol") ?? "";
  const tf = params.get("timeframe") ?? "";
  const timeframe = (TIMEFRAMES as readonly string[]).includes(tf) ? (tf as IdeaTimeframe) : null;
  const day = params.get("day") ?? "";
  const key = params.get("setup") ?? "";
  const coins = SYMBOL.test(symbol) ? [symbol] : [];
  const example =
    family && coins.length && KEY.test(key) && DAY.test(day) && /^[0-9]{1,3}[mhd]$/.test(tf)
      ? {
          day,
          setup_key: key,
          symbol,
          timeframe: tf,
          family,
          description: (params.get("note") ?? "").trim().slice(0, 200) || `${symbol} ${tf} setup on ${day}`,
        }
      : null;
  const text = (params.get("text") ?? "").trim().slice(0, 1000);
  return { family: family ?? "all", coins, timeframe, example, ...(text ? { text } : {}) };
}

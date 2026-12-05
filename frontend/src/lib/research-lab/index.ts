import data from "./research-lab.json";

/**
 * Static export of research/lab/leaderboard.csv and config.json, written by
 * research/lab/export_web.py. No API call: the page reads the committed file.
 * backend/tests/test_research_lab_web_export.py fails when it is stale.
 */
export type ResearchSet = "dev" | "holdout";

export type ResearchRun = {
  key: string;
  timestamp: string;
  title: string;
  hypothesis: string | null;
  set: ResearchSet;
  /**
   * Which trade set and which baseline exit rules the run was scored on (research/lab/trade_sets.json,
   * looked up by the row's config). The same idea re-tested after either changed is a separate run.
   */
  setVersion?: number;
  baselineVersion?: number;
  slippageBps: number;
  trades: number;
  tradesTaken: number;
  rPerTradeBase: number;
  rPerTradeCandidate: number;
  diff: number;
  ciLow: number;
  ciHigh: number;
  losersFixed: number;
  winnersBroken: number;
  periodsBetter: number;
  periodsTotal: number;
  passed: boolean;
  fingerprint: string;
  /** The owner ideas linked to this run's candidate (research/lab/idea_links.json); usually none. */
  ideaIds: string[];
  /**
   * The per-run file under /research-lab/runs/ (breakdowns; trade lists when `trades`), fetched
   * when the run is opened. Null for locked-data runs and runs with no stored result.
   */
  detail?: { file: string; trades: boolean } | null;
};

export type ResearchPassRuleSet = {
  set: ResearchSet;
  label: string;
  span: string;
  locked: boolean;
  minDiffRPerTrade: number;
  ciLowMustExceedZero: boolean;
  minPeriodsBetter: number;
  periodsScored: number;
  text: string;
};

export type ResearchFinding = { title: string; text: string; source: string };

/** An owner idea the lab could not express (research/lab/idea_outcomes.json, append-only). */
export type ResearchIdeaOutcome = { ideaId: string; date: string; outcome: "not_expressible"; note: string };

export type ResearchLabData = {
  source: string;
  updated: string | null;
  passRule: { primarySlippageBps: number; slippageBps: number[]; sets: ResearchPassRuleSet[] };
  /** What a run logged today is scored on. */
  current?: { setVersion: number; baselineVersion: number };
  runs: ResearchRun[];
  findings: ResearchFinding[];
  ideaOutcomes: ResearchIdeaOutcome[];
};

export const RESEARCH_LAB: ResearchLabData = data as ResearchLabData;

/** "+0.023R" / "-0.008R"; three decimals is the precision the lab reports. */
export function formatR(value: number): string {
  const sign = value > 0 ? "+" : value < 0 ? "-" : "±";
  return `${sign}${Math.abs(value).toFixed(3)}R`;
}

export function formatInterval(low: number, high: number): string {
  return `${formatR(low)} to ${formatR(high)}`;
}

/** "Set v2 · baseline v2", or null for a run exported without versions. */
export function versionLabel(run: Pick<ResearchRun, "setVersion" | "baselineVersion">): string | null {
  if (run.setVersion == null || run.baselineVersion == null) return null;
  return `Set v${run.setVersion} · baseline v${run.baselineVersion}`;
}

export function setLabel(set: ResearchSet): string {
  return set === "holdout" ? "Unseen 2020-2023" : "Two years";
}

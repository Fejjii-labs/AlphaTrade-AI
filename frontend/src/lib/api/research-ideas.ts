import { apiFetch } from "./client";

/** Research -> Ideas (backend `app/schemas/research_ideas.py`). */
export type IdeaFamily = "nested" | "dline" | "sfp" | "all";
export type SetupFamily = "nested" | "dline" | "sfp";
export type IdeaTimeframe = "15m" | "30m" | "1h" | "4h";
export type IdeaStoredStatus = "draft" | "confirmed" | "withdrawn";
export type LabFit = "expressible" | "needs_extension";
export type DraftError = "unavailable" | "daily_limit" | "interrupted" | "discarded";
export type ApplyStatus = "open" | "done" | "declined";

/** The lab result an apply request is based on (a passing row of research-lab.json). */
export type ApplyResult = {
  run_key: string;
  status: "passed_dev" | "passed_holdout";
  timestamp: string;
  fingerprint: string;
  diff: number;
  ci_low: number;
  ci_high: number;
  losers_fixed: number;
  winners_broken: number;
  periods_better: number;
  periods_total: number;
};

/** "Ask to apply to the bot": a record only. Nothing goes live until the owner confirms the change. */
export type ApplyRequest = {
  id: string;
  idea_id: string;
  status: ApplyStatus;
  confirmed_sha256: string;
  result: ApplyResult;
  note: string | null;
  created_at: string;
  resolved_at: string | null;
};

export type IdeaExample = {
  day: string;
  setup_key: string;
  symbol: string;
  timeframe: string;
  family: SetupFamily;
  description: string;
};

export type IdeaRule = {
  title: string;
  change: string;
  applies_to: string;
  compared_with: string;
  lab_fit: LabFit;
  lab_note: string;
};

export type IdeaComment = { text: string; created_at: string };

export type Idea = {
  id: string;
  text: string;
  family: IdeaFamily;
  coins: string[];
  timeframe: IdeaTimeframe | null;
  examples: IdeaExample[];
  status: IdeaStoredStatus;
  rule: IdeaRule | null;
  rule_source: "model" | "owner" | null;
  needs_writing: boolean;
  /** A model draft is being written; the page refreshes until it lands. */
  drafting: boolean;
  draft_error: DraftError | null;
  draft_prompt_id: string | null;
  draft_prompt_version: number | null;
  draft_model: string | null;
  drafted_at: string | null;
  created_at: string;
  updated_at: string;
  confirmed_at: string | null;
  confirmed_sha256: string | null;
  withdrawn_at: string | null;
  comments: IdeaComment[];
  /** Bumped by every change; confirm sends the one the owner saw (409 if it moved on). */
  revision: number;
  /** When the nightly export first handed it to the lab; it can no longer be withdrawn. */
  exported_at: string | null;
  /** Requests to apply it to the bot, newest first. */
  apply_requests: ApplyRequest[];
};

export type IdeasResponse = { sample: boolean; nightly_limit: number; watchlist: string[]; ideas: Idea[] };

export type IdeaCreate = {
  text: string;
  family: IdeaFamily;
  coins: string[];
  timeframe: IdeaTimeframe | null;
  examples: IdeaExample[];
};

export type IdeaUpdate = Partial<IdeaCreate> & { rule?: IdeaRule };

const path = (id: string, tail = "") => `/research/ideas/${encodeURIComponent(id)}${tail}`;
const post = <T>(url: string, body?: unknown) =>
  apiFetch<T>(url, { auth: true, method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

export const researchIdeasApi = {
  list: () => apiFetch<IdeasResponse>("/research/ideas", { auth: true }),
  create: (body: IdeaCreate) => post<Idea>("/research/ideas", body),
  update: (id: string, body: IdeaUpdate) =>
    apiFetch<Idea>(path(id), { auth: true, method: "PATCH", body: JSON.stringify(body) }),
  redraft: (id: string) => post<Idea>(path(id, "/draft")),
  confirm: (id: string, revision: number) => post<Idea>(path(id, "/confirm"), { revision }),
  withdraw: (id: string) => post<Idea>(path(id, "/withdraw")),
  comment: (id: string, text: string) => post<Idea>(path(id, "/comments"), { text }),
  askToApply: (id: string, body: { confirmed_sha256: string; result: ApplyResult; note: string | null }) =>
    post<Idea>(path(id, "/apply-requests"), body),
  resolveApply: (id: string, requestId: string, status: "done" | "declined") =>
    post<Idea>(path(id, `/apply-requests/${encodeURIComponent(requestId)}/resolve`), { status }),
};

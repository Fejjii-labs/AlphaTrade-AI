import { describe, expect, it } from "vitest";

import type { Idea } from "@/lib/api/research-ideas";
import type { ResearchRun } from "@/lib/research-lab";
import {
  ideaFromSetupHref,
  ideaStatus,
  labResults,
  prefillFromParams,
  queuePositions,
  queueText,
  resultsHref,
} from "@/lib/research-ideas";

const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;

function run(key: string, ideaId: string | null, set: "dev" | "holdout", passed: boolean, timestamp: string): ResearchRun {
  return {
    key,
    timestamp,
    title: key,
    hypothesis: null,
    set,
    slippageBps: 3,
    trades: 10,
    tradesTaken: 10,
    rPerTradeBase: 0,
    rPerTradeCandidate: 0,
    diff: 0,
    ciLow: 0,
    ciHigh: 0,
    losersFixed: 0,
    winnersBroken: 0,
    periodsBetter: 0,
    periodsTotal: 2,
    passed,
    fingerprint: "abcd1234",
    ideaIds: ideaId ? [ideaId] : [],
  };
}

function idea(n: number, status: Idea["status"], confirmedAt: string | null = null): Idea {
  return {
    id: id(n),
    text: `Idea ${n}`,
    family: "nested",
    coins: [],
    timeframe: null,
    examples: [],
    status,
    rule: null,
    rule_source: null,
    needs_writing: false,
    drafting: false,
    draft_error: null,
    draft_prompt_id: null,
    draft_prompt_version: null,
    draft_model: null,
    drafted_at: null,
    created_at: "2026-12-01T10:00:00Z",
    updated_at: "2026-12-01T10:00:00Z",
    confirmed_at: confirmedAt,
    confirmed_sha256: null,
    withdrawn_at: null,
    comments: [],
    revision: 1,
    exported_at: null,
    apply_requests: [],
  };
}

describe("derived idea status", () => {
  const lab = {
    runs: [
      run("1:a:holdout", id(1), "holdout", true, "2026-12-02T01:05:00Z"),
      run("0:a:dev", id(1), "dev", true, "2026-12-02T01:00:00Z"),
      run("3:b:holdout", id(2), "holdout", false, "2026-12-02T01:06:00Z"),
      run("2:b:dev", id(2), "dev", true, "2026-12-02T01:00:00Z"),
      run("4:c:dev", id(3), "dev", false, "2026-12-02T01:00:00Z"),
      run("5:d:dev", id(4), "dev", true, "2026-12-02T01:00:00Z"),
      run("6:x:dev", null, "dev", true, "2026-12-02T01:00:00Z"),
    ],
    ideaOutcomes: [{ ideaId: id(5), date: "2026-12-02", outcome: "not_expressible" as const, note: "needs a new filter" }],
  };
  const results = labResults(lab);

  it("matches results by idea id; holdout outranks dev", () => {
    const statuses = [1, 2, 3, 4, 5, 6].map((n) => ideaStatus(idea(n, "confirmed"), results));
    expect(statuses).toEqual(["passed_holdout", "failed_holdout", "failed_dev", "passed_dev", "not_expressible", "waiting"]);
    expect(results.get(id(1))?.run?.key).toBe("1:a:holdout");
    expect(results.get(id(5))?.note).toBe("needs a new filter");
    expect(ideaStatus(idea(1, "draft"), results)).toBe("draft");
    expect(ideaStatus(idea(1, "withdrawn"), results)).toBe("withdrawn");
    expect(resultsHref(results.get(id(1))!.run!)).toBe("/research?tab=results&run=1%3Aa%3Aholdout");
  });

  it("gives every idea linked to one candidate that candidate's result", () => {
    const shared = labResults({ runs: [{ ...run("7:e:dev", id(20), "dev", true, "2026-12-02T01:00:00Z"), ideaIds: [id(20), id(21)] }], ideaOutcomes: [] });
    expect(ideaStatus(idea(21, "confirmed"), shared)).toBe("passed_dev");
    expect(ideaStatus(idea(20, "confirmed"), shared)).toBe("passed_dev");
  });

  it("queues waiting ideas in confirmation order, five a night", () => {
    const ideas = [7, 8, 9, 10, 11, 12, 13].map((n) => idea(n, "confirmed", `2026-12-03T10:${String(20 - n).padStart(2, "0")}:00Z`));
    ideas.push(idea(1, "confirmed", "2026-12-01T00:00:00Z"), idea(14, "draft"));
    const queue = queuePositions(ideas, results);
    expect(queue.has(id(1))).toBe(false); // already tested
    expect(queue.has(id(14))).toBe(false);
    expect([13, 12, 11, 10, 9, 8, 7].map((n) => queue.get(id(n)))).toEqual([1, 2, 3, 4, 5, 6, 7]);
    expect(queueText(5, 5)).toMatch(/tonight's run \(5 of 5 tonight\)/);
    expect(queueText(6, 5)).toMatch(/later night.*night 2/);
  });

  it("orders the queue by time, not by the text of the timestamp", () => {
    // As text, ".123Z" sorts before "Z" and "+02:00" hides an earlier instant.
    const later = idea(30, "confirmed", "2026-12-04T10:00:00.123Z");
    const earlier = idea(31, "confirmed", "2026-12-04T10:00:00Z");
    const earliest = idea(32, "confirmed", "2026-12-04T11:00:00+02:00"); // 09:00 UTC
    const queue = queuePositions([later, earlier, earliest], results);
    expect([32, 31, 30].map((n) => queue.get(id(n)))).toEqual([1, 2, 3]);
  });
});

describe("prefill from Day review", () => {
  it("round-trips a setup through the URL", () => {
    const href = ideaFromSetupHref({
      key: "c".repeat(32),
      symbol: "BTCUSDT",
      timeframe: "1h",
      family: "d_line",
      direction: "short",
      day: "2026-11-30",
      description: "10:00 UTC · D-line short 1h, turned down",
    });
    const prefill = prefillFromParams(new URL(href, "http://x").searchParams);
    expect(prefill).toEqual({
      family: "dline",
      coins: ["BTCUSDT"],
      timeframe: "1h",
      example: {
        day: "2026-11-30",
        setup_key: "c".repeat(32),
        symbol: "BTCUSDT",
        timeframe: "1h",
        family: "dline",
        description: "10:00 UTC · D-line short 1h, turned down",
      },
    });
  });

  it("drops malformed values and needs new=1", () => {
    expect(prefillFromParams(new URLSearchParams("tab=ideas"))).toBeNull();
    const bad = prefillFromParams(new URLSearchParams("new=1&symbol=btc&timeframe=2h&family=x&day=today&setup=1"));
    expect(bad).toEqual({ family: "all", coins: [], timeframe: null, example: null });
  });
});

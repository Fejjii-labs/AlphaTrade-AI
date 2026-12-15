"use client";

import { useSearchParams } from "next/navigation";
import { useMemo } from "react";

import { DayReview } from "@/components/research/day-review/DayReview";
import { WeekReview } from "@/components/research/week-review/WeekReview";
import { Ideas } from "@/components/research/ideas/Ideas";
import { ResearchLab } from "@/components/research/ResearchLab";
import { LinkTabs } from "@/components/ui/link-tabs";
import { PageHeader } from "@/components/ui/page-header";
import { prefillFromParams } from "@/lib/research-ideas";
import { RESEARCH_LAB } from "@/lib/research-lab";

export type ResearchTab = "day" | "week" | "ideas" | "results";
export const RESEARCH_TABS = [
  { id: "day", label: "Day review", href: "/research?tab=day" },
  { id: "week", label: "Week review", href: "/research?tab=week" },
  { id: "ideas", label: "Ideas", href: "/research?tab=ideas" },
  { id: "results", label: "Results", href: "/research?tab=results" },
] as const;

export const DAY_REVIEW_INTRO =
  "Every setup the bot saw on one UTC day, what it decided, and what each setup would have done with the live exit ladder.";
export const WEEK_REVIEW_INTRO =
  "Every demo trade of one week, each on a chart with its entry, stop and take-profits, where a better stop or entry would have been, and your conclusions, which are kept.";
export const IDEAS_INTRO =
  "Describe a rule change in plain words. It is drafted into one precise, testable change, you check it and confirm it, and it is tested overnight on the bot's own history against the current live rules.";

const DAY = /^\d{4}-\d{2}-\d{2}$/;

export function researchTab(value: string | null): ResearchTab {
  return value === "ideas" || value === "results" || value === "week" ? value : "day";
}

/** Research: Day review | Ideas | Results. Each tab has its own URL (``?tab=``). */
export function ResearchSection() {
  const params = useSearchParams();
  const tab = researchTab(params.get("tab"));
  const query = params.toString();
  const prefill = useMemo(() => prefillFromParams(new URLSearchParams(query)), [query]);
  const day = params.get("day");
  return (
    <div className="space-y-5">
      <LinkTabs items={RESEARCH_TABS} activeId={tab} aria-label="Research" className="max-w-md" />
      {tab === "day" ? (
        <>
          <PageHeader title="Day review" description={DAY_REVIEW_INTRO} />
          <DayReview key={day ?? "today"} initialDay={day && DAY.test(day) ? day : undefined} />
        </>
      ) : null}
      {tab === "week" ? (
        <>
          <PageHeader title="Week review" description={WEEK_REVIEW_INTRO} />
          <WeekReview key={day ?? "this"} initialWeek={day && DAY.test(day) ? day : undefined} />
        </>
      ) : null}
      {tab === "ideas" ? (
        <>
          <PageHeader title="Ideas" description={IDEAS_INTRO} />
          <Ideas lab={RESEARCH_LAB} prefill={prefill} />
        </>
      ) : null}
      {tab === "results" ? <ResearchLab data={RESEARCH_LAB} focusKey={params.get("run")} /> : null}
    </div>
  );
}

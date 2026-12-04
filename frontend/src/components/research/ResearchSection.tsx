"use client";

import { useSearchParams } from "next/navigation";

import { DayReview } from "@/components/research/day-review/DayReview";
import { ResearchLab } from "@/components/research/ResearchLab";
import { Card, CardContent } from "@/components/ui/card";
import { LinkTabs } from "@/components/ui/link-tabs";
import { PageHeader } from "@/components/ui/page-header";
import { RESEARCH_LAB } from "@/lib/research-lab";

export type ResearchTab = "day" | "ideas" | "results";
export const RESEARCH_TABS = [
  { id: "day", label: "Day review", href: "/research?tab=day" },
  { id: "ideas", label: "Ideas", href: "/research?tab=ideas" },
  { id: "results", label: "Results", href: "/research?tab=results" },
] as const;

export const DAY_REVIEW_INTRO =
  "Every setup the bot saw on one UTC day, what it decided, and what each setup would have done with the live exit ladder.";
export const IDEAS_COMING_SOON =
  "Coming soon. Describe a rule change in plain words; it is pre-registered and tested overnight on the bot's own history, and the result appears under Results.";

export function researchTab(value: string | null): ResearchTab {
  return value === "ideas" || value === "results" ? value : "day";
}

/** Research: Day review | Ideas | Results. Each tab has its own URL (``?tab=``). */
export function ResearchSection() {
  const params = useSearchParams();
  const tab = researchTab(params.get("tab"));
  return (
    <div className="space-y-5">
      <LinkTabs items={RESEARCH_TABS} activeId={tab} aria-label="Research" className="max-w-md" />
      {tab === "day" ? (
        <>
          <PageHeader title="Day review" description={DAY_REVIEW_INTRO} />
          <DayReview />
        </>
      ) : null}
      {tab === "ideas" ? (
        <>
          <PageHeader title="Ideas" />
          <Card>
            <CardContent className="pt-4 text-[length:var(--text-body)] text-text-secondary" data-testid="ideas-coming-soon">
              {IDEAS_COMING_SOON}
            </CardContent>
          </Card>
        </>
      ) : null}
      {tab === "results" ? <ResearchLab data={RESEARCH_LAB} /> : null}
    </div>
  );
}

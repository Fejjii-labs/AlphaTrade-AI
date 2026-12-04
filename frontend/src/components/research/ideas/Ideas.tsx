"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { useAsyncData } from "@/hooks/useAsyncData";
import { useGuestSandbox } from "@/hooks/useGuestSandbox";
import { type Idea, researchIdeasApi } from "@/lib/api/research-ideas";
import type { ResearchLabData } from "@/lib/research-lab";
import { ideaStatus, type IdeaPrefill, labResults, queuePositions } from "@/lib/research-ideas";

import { IdeaCard } from "./IdeaCard";
import { IdeaForm } from "./IdeaForm";

export const DRAFT_POLL_MS = 4000;

/** Research -> Ideas: propose an idea, check its precise draft, confirm it for tonight, and
 * follow it through the nightly lab run. Results are matched from the lab export by idea id. */
export function Ideas({
  lab,
  prefill = null,
  pollMs = DRAFT_POLL_MS,
}: {
  lab: ResearchLabData;
  prefill?: IdeaPrefill | null;
  pollMs?: number;
}) {
  const { isGuest } = useGuestSandbox();
  const loader = useCallback(() => researchIdeasApi.list(), []);
  const { data, loading, error, reload } = useAsyncData(loader, [loader]);
  const [ideas, setIdeas] = useState<Idea[] | null>(null);
  useEffect(() => setIdeas(data?.ideas ?? null), [data]);
  const anyDrafting = Boolean(ideas?.some((i) => i.drafting));
  // A model draft lands after the request has answered: refresh until none is in progress.
  useEffect(() => {
    if (!anyDrafting) return;
    const timer = window.setTimeout(() => void reload(), pollMs);
    return () => window.clearTimeout(timer);
  }, [anyDrafting, ideas, pollMs, reload]);
  const upsert = (idea: Idea) =>
    setIdeas((prev) => {
      const list = prev ?? [];
      return list.some((i) => i.id === idea.id) ? list.map((i) => (i.id === idea.id ? idea : i)) : [idea, ...list];
    });
  const created = (idea: Idea) => {
    upsert(idea);
    // The Day review prefill has been used: drop it from the URL so a reload starts clean.
    if (prefill && typeof window !== "undefined") window.history.replaceState(null, "", "/research?tab=ideas");
  };

  const results = useMemo(() => labResults(lab), [lab]);
  const queue = useMemo(() => queuePositions(ideas ?? [], results), [ideas, results]);
  const readOnly = isGuest || Boolean(data?.sample);
  const limit = data?.nightly_limit ?? 5;

  return (
    <div className="space-y-4" data-testid="research-ideas">
      {loading && !data ? <LoadingState label="Loading ideas…" /> : null}
      {error ? <ErrorState message={error} onRetry={() => void reload()} /> : null}
      {data ? (
        readOnly ? (
          <Card>
            <CardContent className="flex flex-wrap items-center gap-2 pt-4 text-body text-text-secondary">
              <Badge variant="demo">Sample ideas with made-up data</Badge>
              Proposing, confirming and commenting are off in the demo.
            </CardContent>
          </Card>
        ) : (
          <IdeaForm key={JSON.stringify(prefill)} watchlist={data.watchlist} prefill={prefill} onCreated={created} />
        )
      ) : null}
      {data ? (
        <p className="text-caption text-text-muted" data-testid="ideas-summary">
          {queue.size} confirmed {queue.size === 1 ? "idea is" : "ideas are"} waiting. At most {limit} ideas are tested a
          night, in the order you confirmed them; the rest wait for the next night. Each one is scored on two years of the
          bot&apos;s trades against the current live rules, then once on locked unseen data if it passes.
        </p>
      ) : null}
      {ideas && ideas.length === 0 ? (
        <EmptyState title="No ideas yet" description="Describe a rule change above; it is drafted, then tested overnight once you confirm it." />
      ) : null}
      {ideas && ideas.length ? (
        <ul className="space-y-3" aria-label="Your ideas, newest first">
          {ideas.map((idea) => (
            <IdeaCard
              key={idea.id}
              idea={idea}
              status={ideaStatus(idea, results)}
              result={results.get(idea.id) ?? null}
              queuePosition={queue.get(idea.id) ?? null}
              nightlyLimit={limit}
              readOnly={readOnly}
              onChange={upsert}
            />
          ))}
        </ul>
      ) : null}
    </div>
  );
}

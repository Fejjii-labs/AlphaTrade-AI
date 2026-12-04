import { Suspense } from "react";

import { ResearchSection } from "@/components/research/ResearchSection";

/**
 * Research: Day review (the bot's own setups and simulated results, read from the API),
 * Ideas (phase 2) and Results (the static trade lab log). No model call; nothing here trades.
 */
export default function ResearchPage() {
  return (
    <Suspense fallback={null}>
      <ResearchSection />
    </Suspense>
  );
}

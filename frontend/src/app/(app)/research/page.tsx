import { ResearchLab } from "@/components/research/ResearchLab";
import { RESEARCH_LAB } from "@/lib/research-lab";

/** Read-only: a static export of the trade lab log. No API, model or exchange call. */
export default function ResearchPage() {
  return <ResearchLab data={RESEARCH_LAB} />;
}

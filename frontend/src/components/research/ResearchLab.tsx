"use client";

import { ClipboardCheck, FileLock, GitCompareArrows, Lock, Receipt } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import Link from "next/link";

import { RunDetail } from "@/components/research/results/RunDetail";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { DataTable, type DataTableColumn } from "@/components/ui/data-table";
import { PageHeader } from "@/components/ui/page-header";
import { SectionHeader } from "@/components/ui/section-header";
import { useGuestSandbox } from "@/hooks/useGuestSandbox";
import {
  formatInterval,
  formatR,
  type ResearchLabData,
  type ResearchRun,
  setLabel,
  versionLabel,
} from "@/lib/research-lab";
import { SAMPLE_RUN_TITLE } from "@/lib/research-lab/run-detail";

export const RESEARCH_LAB_INTRO =
  "Every strategy idea is pre-registered, tested on two years of trades, and confirmed once on locked, unseen 2020-2023 data. Pass or fail, every run is logged here.";

const METHOD: readonly { title: string; text: string; icon: LucideIcon }[] = [
  { title: "Pre-registration", text: "The idea and the pass rule are written down before any test runs.", icon: ClipboardCheck },
  { title: "Locked unseen data", text: "2020-2023 stays locked until an idea passes, then is used once.", icon: Lock },
  {
    title: "Paired comparison with 95% interval",
    text: "The same trades are replayed with and without the change.",
    icon: GitCompareArrows,
  },
  { title: "Cost stress test (0/3/5 bps)", text: "Fees, funding and three slippage levels on every run.", icon: Receipt },
  { title: "Tamper-evident log", text: "Each run is appended with fingerprints of the idea, data and rules.", icon: FileLock },
];

function formatDay(iso: string | null): string | null {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
}

function ResultBadge({ passed }: { passed: boolean }) {
  return (
    <Badge variant={passed ? "success" : "danger"} className="whitespace-nowrap" data-testid="research-result">
      {passed ? "Passed" : "Failed"}
    </Badge>
  );
}

function SetBadge({ run }: { run: ResearchRun }) {
  const version = versionLabel(run);
  return (
    <span className="inline-flex flex-col items-start gap-1">
      <Badge variant={run.set === "holdout" ? "info" : "muted"} className="whitespace-nowrap">
        {setLabel(run.set)}
      </Badge>
      {version ? (
        <span className="text-caption whitespace-nowrap text-text-muted" data-testid="research-run-version">
          {version}
        </span>
      ) : null}
    </span>
  );
}

function Change({ run }: { run: ResearchRun }) {
  return (
    <div className="flex flex-col items-end gap-0.5">
      <span className={run.diff > 0 ? "text-success" : run.diff < 0 ? "text-badge-danger" : undefined}>
        {formatR(run.diff)}
      </span>
      <span className="text-caption whitespace-nowrap text-text-muted">95%: {formatInterval(run.ciLow, run.ciHigh)}</span>
    </div>
  );
}

function Idea({ run }: { run: ResearchRun }) {
  return (
    <div className="min-w-0 space-y-0.5">
      <p className="font-medium text-text-primary">{run.title}</p>
      {run.hypothesis ? <p className="text-caption max-w-xl text-text-muted">{run.hypothesis}</p> : null}
    </div>
  );
}

export const SAMPLE_RUN_INTRO =
  `Sample data. An example of what each test shows: "${SAMPLE_RUN_TITLE}", replayed on made-up trades and prices. ` +
  "Open a trade to see it under the current rules and under the idea, side by side. The real runs are listed below.";

/**
 * The demo's sample run, as a run row for RunDetail's sample mode, which reads only `title`.
 * The other fields are placeholders: never render this row as a real run (RunCard, tables).
 */
const SAMPLE_RUN: ResearchRun = {
  key: "sample",
  timestamp: "",
  title: SAMPLE_RUN_TITLE,
  hypothesis: null,
  set: "dev",
  slippageBps: 0,
  trades: 0,
  tradesTaken: 0,
  rPerTradeBase: 0,
  rPerTradeCandidate: 0,
  diff: 0,
  ciLow: 0,
  ciHigh: 0,
  losersFixed: 0,
  winnersBroken: 0,
  periodsBetter: 0,
  periodsTotal: 0,
  passed: false,
  fingerprint: "sample",
  ideaIds: [],
  detail: null,
};

export const RUN_DETAIL_ID = "research-run-detail";

export function runHref(run: ResearchRun): string {
  return `/research?tab=results&run=${encodeURIComponent(run.key)}#${RUN_DETAIL_ID}`;
}

/** Opens the run's comparison charts (same page, own URL). */
function OpenRun({ run }: { run: ResearchRun }) {
  return (
    <Link
      href={runHref(run)}
      className="whitespace-nowrap text-accent underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus"
      aria-label={`Open ${run.title}: charts and trades`}
      data-testid="research-open-run"
    >
      Open
    </Link>
  );
}

const COLUMNS: DataTableColumn<ResearchRun>[] = [
  { id: "idea", header: "Idea", cell: (run) => <Idea run={run} /> },
  { id: "set", header: "Tested on", cell: (run) => <SetBadge run={run} /> },
  { id: "change", header: "Change in R per trade", numeric: true, cell: (run) => <Change run={run} /> },
  {
    id: "trades",
    header: "Losers saved / winners broken",
    numeric: true,
    cell: (run) => `${run.losersFixed} / ${run.winnersBroken}`,
  },
  { id: "result", header: "Result", cell: (run) => <ResultBadge passed={run.passed} /> },
  {
    id: "fingerprint",
    header: "Fingerprint",
    cell: (run) => <span className="font-data text-caption text-text-muted">{run.fingerprint}</span>,
  },
  { id: "open", header: "Charts", cell: (run) => <OpenRun run={run} /> },
];

function RunCard({ run, link = true }: { run: ResearchRun; link?: boolean }) {
  return (
    <li>
      <Card className="space-y-3 p-4" data-testid="research-run-card">
        <div className="flex items-start justify-between gap-3">
          <Idea run={run} />
          <ResultBadge passed={run.passed} />
        </div>
        <dl className="grid grid-cols-2 gap-x-3 gap-y-2 text-caption">
          <div className="col-span-2">
            <dt className="text-text-muted">Change in R per trade</dt>
            <dd className="font-data text-text-primary">
              {formatR(run.diff)}{" "}
              <span className="whitespace-nowrap text-text-muted">
                (95%: {formatInterval(run.ciLow, run.ciHigh)})
              </span>
            </dd>
          </div>
          <div>
            <dt className="text-text-muted">Losers saved / winners broken</dt>
            <dd className="font-data text-text-primary">
              {run.losersFixed} / {run.winnersBroken}
            </dd>
          </div>
          <div className="col-span-2 flex items-center justify-between gap-3">
            <SetBadge run={run} />
            <span className="flex items-center gap-3">
              <span className="font-data text-text-muted">{run.fingerprint}</span>
              {link ? <OpenRun run={run} /> : null}
            </span>
          </div>
        </dl>
      </Card>
    </li>
  );
}

/** Read-only view of the trade lab: method, pass rule, every run, key findings. */
export function ResearchLab({ data, focusKey = null }: { data: ResearchLabData; focusKey?: string | null }) {
  const { isGuest } = useGuestSandbox();
  const passed = data.runs.filter((run) => run.passed).length;
  const focused = focusKey ? data.runs.find((run) => run.key === focusKey) ?? null : null;
  const updated = formatDay(data.updated);
  const empty = "No runs logged yet.";
  return (
    <div className="page-sections" data-testid="research-lab">
      <PageHeader title="Research lab" description={RESEARCH_LAB_INTRO} />

      <section aria-labelledby="research-method">
        <h2 id="research-method" className="sr-only">
          Method
        </h2>
        <ol className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5" data-testid="research-method">
          {METHOD.map(({ title, text, icon: Icon }) => (
            <li key={title}>
              <Card variant="inset" className="flex h-full gap-3 p-3 lg:flex-col">
                <Icon className="h-4 w-4 shrink-0 text-accent" aria-hidden="true" />
                <div className="space-y-1">
                  <p className="text-sm font-medium text-text-primary">{title}</p>
                  <p className="text-caption text-text-muted">{text}</p>
                </div>
              </Card>
            </li>
          ))}
        </ol>
      </section>

      <section className="space-y-3" aria-labelledby="research-pass-rule">
        <SectionHeader title="Pass rule" headingId="research-pass-rule" />
        <div className="grid gap-3 md:grid-cols-2">
          {data.passRule.sets.map((rule) => (
            <Card key={rule.set} data-testid={`research-rule-${rule.set}`}>
              <CardHeader>
                <CardTitle>
                  {rule.label} <span className="text-text-muted">({rule.span})</span>
                </CardTitle>
                <CardDescription>
                  {rule.locked ? "Locked until an idea passes the first stage; then used once." : "First stage."}
                </CardDescription>
              </CardHeader>
              <CardContent className="text-body">{rule.text}</CardContent>
            </Card>
          ))}
        </div>
      </section>

      {focused ? (
        <section
          id={RUN_DETAIL_ID}
          className="scroll-mt-4 space-y-3"
          aria-labelledby="research-focused-run"
          data-testid="research-focused-run"
        >
          <SectionHeader
            title="The run you opened"
            headingId="research-focused-run"
            actions={
              <Link href="/research?tab=results" className="text-caption text-accent underline-offset-2 hover:underline">
                Close
              </Link>
            }
          />
          <ul className="max-w-xl">
            <RunCard run={focused} link={false} />
          </ul>
          <RunDetail key={focused.key} run={focused} />
        </section>
      ) : null}

      {isGuest ? (
        <section className="space-y-3" aria-labelledby="research-sample-run" data-testid="research-sample-run">
          <SectionHeader title="Sample run (demo)" headingId="research-sample-run" />
          <p className="text-caption text-text-muted">{SAMPLE_RUN_INTRO}</p>
          <RunDetail run={SAMPLE_RUN} sample />
        </section>
      ) : null}

      <section className="space-y-3" aria-labelledby="research-runs">
        <SectionHeader
          title="Every run"
          headingId="research-runs"
          actions={
            <span className="text-caption text-text-muted" data-testid="research-run-summary">
              {data.runs.length} runs · {passed} passed · {data.runs.length - passed} failed
            </span>
          }
        />
        <DataTable
          className="hidden md:block"
          caption="Every lab run, newest first"
          columns={COLUMNS}
          rows={data.runs}
          getRowId={(run) => run.key}
          empty={empty}
        />
        <div className="md:hidden">
          {data.runs.length === 0 ? (
            <p className="py-8 text-center text-text-muted">{empty}</p>
          ) : (
            <ul className="space-y-3" aria-label="Every lab run, newest first">
              {data.runs.map((run) => (
                <RunCard key={run.key} run={run} />
              ))}
            </ul>
          )}
        </div>
        <p className="text-caption text-text-muted">
          Change in R per trade is the idea minus the current rules on the same trades, after costs at{" "}
          {data.passRule.primarySlippageBps} bps slippage. Fingerprint: the first characters of the idea&apos;s
          SHA-256.{updated ? ` Last run ${updated}.` : ""}
        </p>
        <p className="text-caption text-text-muted" data-testid="research-version-note">
          Set and baseline: the version of the trade set and of the current-rules exits a run was scored on. An idea
          re-tested after either changed is listed once per version
          {data.current
            ? `; runs logged now use set v${data.current.setVersion} and baseline v${data.current.baselineVersion}`
            : ""}
          . Set v2 holds only the trades the live entry rules would take; baseline v2 exits as the live bot does.
        </p>
      </section>

      <section className="space-y-3" aria-labelledby="research-findings">
        <SectionHeader title="Key findings" headingId="research-findings" />
        <ul className="grid gap-3 md:grid-cols-3">
          {data.findings.map((finding) => (
            <li key={finding.title}>
              <Card className="h-full p-4">
                <p className="text-sm font-medium text-text-primary">{finding.title}</p>
                <p className="text-caption mt-1 text-text-muted">{finding.text}</p>
              </Card>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

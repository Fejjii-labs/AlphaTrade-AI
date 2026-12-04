"use client";

import Link from "next/link";
import { useState } from "react";

import { Badge, type BadgeProps } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { FieldError, Input, Label, Select, Textarea } from "@/components/ui/input";
import { ApiError, friendlyError } from "@/lib/api/client";
import { type DraftError, type Idea, type IdeaRule, researchIdeasApi } from "@/lib/api/research-ideas";
import { formatInterval, formatR, setLabel } from "@/lib/research-lab";
import {
  applyResultFrom,
  FAMILY_LABEL,
  type IdeaResult,
  type IdeaStatus,
  isTested,
  queueText,
  resultsHref,
  STATUS_LABEL,
} from "@/lib/research-ideas";

const STATUS_VARIANT: Record<IdeaStatus, BadgeProps["variant"]> = {
  draft: "default",
  withdrawn: "muted",
  waiting: "info",
  passed_dev: "success",
  passed_holdout: "success",
  failed_dev: "danger",
  failed_holdout: "danger",
  not_expressible: "warning",
};

export const DRAFT_ERROR_TEXT: Record<DraftError, string> = {
  unavailable: "the precise rule could not be drafted automatically. Write it yourself, or try drafting again.",
  daily_limit:
    "today's limit of 30 automatic drafts is reached. Write the precise rule yourself, or try drafting again tomorrow (UTC).",
  interrupted: "the automatic draft did not finish. Write the precise rule yourself, or try drafting again.",
  discarded: "The automatic draft that was running was dropped because you changed the idea meanwhile.",
};

/** Why "Try drafting again" did not land on an idea that already has a rule (kept as it was). */
export const REDRAFT_ERROR_TEXT: Record<DraftError, string> = {
  unavailable:
    "Drafting again did not work: the model could not draft it. The precise rule below is unchanged; edit it yourself or try again.",
  daily_limit:
    "Drafting again did not work: today's limit of 30 automatic drafts is reached. The precise rule below is unchanged; edit it yourself or try again tomorrow (UTC).",
  interrupted:
    "Drafting again did not finish. The precise rule below is unchanged; edit it yourself or try again.",
  discarded: DRAFT_ERROR_TEXT.discarded,
};

const EMPTY_RULE: IdeaRule = {
  title: "",
  change: "",
  applies_to: "",
  compared_with: "The current live rules on the same trades.",
  lab_fit: "expressible",
  lab_note: "",
};

export function formatWhen(iso: string | null): string | null {
  if (!iso) return null;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? null : `${date.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

function scopeText(idea: Idea): string {
  const coins = idea.coins.length ? idea.coins.join(", ") : "all coins";
  return `${FAMILY_LABEL[idea.family]} · ${coins} · ${idea.timeframe ?? "any timeframe"}`;
}

/** One idea: status, the owner's words, the precise rule, dates, result and comments. */
export function IdeaCard({
  idea,
  status,
  result,
  queuePosition,
  nightlyLimit,
  readOnly,
  onChange,
  onReload,
}: {
  idea: Idea;
  status: IdeaStatus;
  result: IdeaResult | null;
  queuePosition: number | null;
  nightlyLimit: number;
  readOnly: boolean;
  onChange: (idea: Idea) => void;
  /** Reload the list (the idea changed on the server since the owner read it). */
  onReload: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [withdrawing, setWithdrawing] = useState(false);
  const title = idea.rule?.title ?? (idea.text.length > 80 ? `${idea.text.slice(0, 79)}…` : idea.text);
  // Only a draft can be drafting: a withdrawn idea never shows it.
  const drafting = idea.drafting && idea.status === "draft";
  const handedToLab = Boolean(idea.exported_at);
  const canWithdraw = !readOnly && (status === "draft" || status === "waiting") && !handedToLab;
  const passed = status === "passed_dev" || status === "passed_holdout";

  const act = async (call: () => Promise<Idea>) => {
    setBusy(true);
    setError(null);
    try {
      onChange(await call());
      return true;
    } catch (err) {
      setError(friendlyError(err, "That did not work."));
      return false;
    } finally {
      setBusy(false);
    }
  };

  // Confirm carries the revision the owner read; if the idea changed since (a draft landed from
  // another tab), the server refuses with 409 and the card reloads to show what changed.
  const confirm = async () => {
    setBusy(true);
    setError(null);
    try {
      onChange(await researchIdeasApi.confirm(idea.id, idea.revision));
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setError(`${friendlyError(err, "This idea changed since you opened it.")} The card has been reloaded.`);
        onReload();
      } else {
        setError(friendlyError(err, "That did not work."));
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <li>
      <Card className="space-y-4 p-4" data-testid="idea-card" data-status={status}>
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0 space-y-1">
            <h3 className="text-section break-words">{title}</h3>
            <p className="text-caption text-text-muted">{scopeText(idea)}</p>
          </div>
          <Badge variant={STATUS_VARIANT[status]} data-testid="idea-status">
            {STATUS_LABEL[status]}
          </Badge>
        </div>

        <section aria-label="Your words" className="space-y-1">
          <h4 className="text-label text-text-muted">Your words</h4>
          <p className="whitespace-pre-wrap break-words text-body">{idea.text}</p>
        </section>

        {drafting ? (
          <p className="rounded-control border border-info-border bg-info-muted px-3 py-2 text-body" role="status" data-testid="idea-drafting">
            Drafting the precise rule… This can take a minute or two; the card updates by itself.
          </p>
        ) : null}
        {idea.needs_writing ? (
          <p className="rounded-control border border-warning-border bg-warning-muted px-3 py-2 text-body" data-testid="idea-needs-writing">
            Draft needs writing: {DRAFT_ERROR_TEXT[idea.draft_error ?? "unavailable"]}
          </p>
        ) : null}
        {!idea.needs_writing && !drafting && idea.status === "draft" && idea.draft_error ? (
          <p
            className={
              idea.draft_error === "discarded"
                ? "text-caption text-text-muted"
                : "rounded-control border border-warning-border bg-warning-muted px-3 py-2 text-body"
            }
            role="status"
            data-testid="idea-draft-error"
          >
            {REDRAFT_ERROR_TEXT[idea.draft_error]}
          </p>
        ) : null}

        {editing ? (
          <RuleEditor
            initial={idea.rule ?? EMPTY_RULE}
            busy={busy}
            onCancel={() => setEditing(false)}
            onSave={async (rule) => {
              if (await act(() => researchIdeasApi.update(idea.id, { rule }))) setEditing(false);
            }}
          />
        ) : idea.rule ? (
          <RuleView rule={idea.rule} confirmed={idea.status === "confirmed"} />
        ) : null}

        {idea.examples.length ? (
          <section aria-label="Examples" className="space-y-1">
            <h4 className="text-label text-text-muted">Examples from Day review</h4>
            <ul className="space-y-1 text-caption">
              {idea.examples.map((ex) => (
                <li key={ex.setup_key}>
                  <Link className="font-data text-accent underline-offset-2 hover:underline" href={`/research?tab=day&day=${encodeURIComponent(ex.day)}`}>
                    {ex.day} {ex.symbol} {ex.timeframe}
                  </Link>{" "}
                  · {ex.description}
                </li>
              ))}
            </ul>
          </section>
        ) : null}

        {status === "waiting" && queuePosition ? (
          <p className="text-body text-text-secondary" data-testid="idea-queue">{queueText(queuePosition, nightlyLimit)}</p>
        ) : null}
        {result && isTested(status) ? <ResultView result={result} /> : null}
        {result && passed && idea.status === "confirmed" ? (
          <ApplyToBot idea={idea} result={result} readOnly={readOnly} onChange={onChange} />
        ) : null}

        <Dates idea={idea} testedOn={result?.date ?? null} />

        {status === "draft" && !readOnly && !editing ? (
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              disabled={busy || drafting || idea.needs_writing || !idea.rule}
              onClick={() => void confirm()}
            >
              Confirm for tonight
            </Button>
            <Button type="button" variant="secondary" disabled={busy || drafting} onClick={() => setEditing(true)}>
              {idea.rule ? "Edit the precise rule" : "Write the precise rule"}
            </Button>
            <Button
              type="button"
              variant="ghost"
              disabled={busy || drafting || idea.draft_error === "daily_limit"}
              onClick={() => void act(() => researchIdeasApi.redraft(idea.id))}
            >
              Try drafting again
            </Button>
          </div>
        ) : null}
        {status === "draft" && !readOnly ? (
          <p className="text-caption text-text-muted">
            Nothing is queued until you confirm. Once confirmed, the idea is tested exactly as written and can no longer be
            edited.
          </p>
        ) : null}

        {status === "waiting" && handedToLab && !readOnly ? (
          <p className="text-caption text-text-muted" data-testid="idea-handed-to-lab">
            Handed to the nightly lab run on {formatWhen(idea.exported_at)}, so it can no longer be withdrawn. Its result
            shows here once the run is merged.
          </p>
        ) : null}
        {canWithdraw ? (
          withdrawing ? (
            <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Withdraw this idea?">
              <span className="text-body">Withdraw this idea? It will not be tested.</span>
              <Button type="button" size="sm" variant="destructive" disabled={busy} onClick={() => void act(() => researchIdeasApi.withdraw(idea.id))}>
                Yes, withdraw
              </Button>
              <Button type="button" size="sm" variant="ghost" onClick={() => setWithdrawing(false)}>
                Keep it
              </Button>
            </div>
          ) : (
            <Button type="button" size="sm" variant="ghost" onClick={() => setWithdrawing(true)}>
              Withdraw
            </Button>
          )
        ) : null}

        <FieldError message={error} />
        <Comments idea={idea} readOnly={readOnly} onSaved={onChange} />
      </Card>
    </li>
  );
}

function RuleView({ rule, confirmed }: { rule: IdeaRule; confirmed: boolean }) {
  return (
    <section aria-label="Precise rule" className="space-y-2 rounded-control border border-border-subtle bg-surface-1 p-3" data-testid="idea-rule">
      <h4 className="text-label text-text-muted">{confirmed ? "Confirmed precise rule" : "Precise rule (draft)"}</h4>
      <dl className="grid gap-2 text-body">
        <div>
          <dt className="text-caption text-text-muted">Change</dt>
          <dd className="break-words">{rule.change}</dd>
        </div>
        <div>
          <dt className="text-caption text-text-muted">Applies to</dt>
          <dd className="break-words">{rule.applies_to}</dd>
        </div>
        <div>
          <dt className="text-caption text-text-muted">Compared with</dt>
          <dd className="break-words">{rule.compared_with}</dd>
        </div>
        <div>
          <dt className="text-caption text-text-muted">Can the lab test it?</dt>
          <dd className="break-words">
            {rule.lab_fit === "expressible" ? "Yes, as written. " : "Needs a small lab extension first. "}
            <span className="text-text-secondary">{rule.lab_note}</span>
          </dd>
        </div>
      </dl>
    </section>
  );
}

function RuleEditor({
  initial,
  busy,
  onSave,
  onCancel,
}: {
  initial: IdeaRule;
  busy: boolean;
  onSave: (rule: IdeaRule) => void;
  onCancel: () => void;
}) {
  const [rule, setRule] = useState<IdeaRule>(initial);
  const [error, setError] = useState<string | null>(null);
  const set = (key: keyof IdeaRule) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) =>
    setRule((prev) => ({ ...prev, [key]: e.target.value }));
  const field = (key: "change" | "applies_to" | "compared_with" | "lab_note", label: string, max: number) => (
    <div>
      <Label htmlFor={`rule-${key}`}>{label}</Label>
      <Textarea id={`rule-${key}`} className="mt-1 min-h-[64px]" maxLength={max} value={rule[key]} onChange={set(key)} />
    </div>
  );
  return (
    <form
      className="space-y-3 rounded-control border border-border-subtle p-3"
      aria-label="Edit the precise rule"
      onSubmit={(e) => {
        e.preventDefault();
        if (rule.title.trim().length < 3 || rule.change.trim().length < 10 || rule.applies_to.trim().length < 3 || rule.compared_with.trim().length < 3 || rule.lab_note.trim().length < 3) {
          setError("Fill in every field: one change with fixed numbers, which trades, compared with what, and how the lab tests it.");
          return;
        }
        setError(null);
        onSave(rule);
      }}
    >
      <div>
        <Label htmlFor="rule-title">Short name</Label>
        <Input id="rule-title" className="mt-1" maxLength={80} value={rule.title} onChange={set("title")} />
      </div>
      {field("change", "Change (one change, fixed numbers)", 600)}
      {field("applies_to", "Applies to (which trades)", 300)}
      {field("compared_with", "Compared with", 300)}
      <div>
        <Label htmlFor="rule-lab_fit">Can the lab test it?</Label>
        <Select id="rule-lab_fit" className="mt-1" value={rule.lab_fit} onChange={set("lab_fit")}>
          <option value="expressible">Yes, as written</option>
          <option value="needs_extension">Needs a small lab extension</option>
        </Select>
      </div>
      {field("lab_note", "How the lab tests it, or what it needs", 400)}
      <FieldError message={error} />
      <div className="flex gap-2">
        <Button type="submit" disabled={busy}>Save the rule</Button>
        <Button type="button" variant="ghost" onClick={onCancel}>Cancel</Button>
      </div>
    </form>
  );
}

function ResultView({ result }: { result: IdeaResult }) {
  if (!result.run) {
    return (
      <p className="rounded-control border border-warning-border bg-warning-muted px-3 py-2 text-body" data-testid="idea-result">
        The lab could not express this idea exactly as confirmed{result.note ? `: ${result.note}` : "."}
      </p>
    );
  }
  const run = result.run;
  return (
    <section aria-label="Result" className="space-y-2" data-testid="idea-result">
      <dl className="grid grid-cols-2 gap-x-3 gap-y-2 text-caption sm:grid-cols-4">
        <div className="col-span-2">
          <dt className="text-text-muted">Change in R per trade</dt>
          <dd className="font-data text-text-primary">
            {formatR(run.diff)} <span className="whitespace-nowrap text-text-muted">(95%: {formatInterval(run.ciLow, run.ciHigh)})</span>
          </dd>
        </div>
        <div>
          <dt className="text-text-muted">Losers saved / winners broken</dt>
          <dd className="font-data text-text-primary">{run.losersFixed} / {run.winnersBroken}</dd>
        </div>
        <div>
          <dt className="text-text-muted">Periods better</dt>
          <dd className="font-data text-text-primary">{run.periodsBetter} of {run.periodsTotal}</dd>
        </div>
      </dl>
      <p className="text-caption text-text-muted">
        {setLabel(run.set)}, {run.tradesTaken} of {run.trades} trades taken.{" "}
        <Link href={resultsHref(run)} className="text-accent underline-offset-2 hover:underline" data-testid="idea-results-link">
          See it in Results
        </Link>
      </p>
    </section>
  );
}

export const APPLY_SENT_TEXT = "Request sent: Claude will prepare the change; nothing goes live until you confirm it.";

/**
 * "Ask to apply to the bot" on a passed idea. It only records a request (at most one open per
 * idea); it changes no bot setting, env value, strategy or order. The owner marks it done or
 * declined here.
 */
function ApplyToBot({
  idea,
  result,
  readOnly,
  onChange,
}: {
  idea: Idea;
  result: IdeaResult;
  readOnly: boolean;
  onChange: (idea: Idea) => void;
}) {
  const [asking, setAsking] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const basis = applyResultFrom(result);
  const open = idea.apply_requests.find((r) => r.status === "open") ?? null;
  const last = open ? null : (idea.apply_requests[0] ?? null);

  const run = async (call: () => Promise<Idea>) => {
    setBusy(true);
    setError(null);
    try {
      onChange(await call());
      return true;
    } catch (err) {
      setError(friendlyError(err, "That did not work."));
      return false;
    } finally {
      setBusy(false);
    }
  };
  const send = async () => {
    if (!basis || !idea.confirmed_sha256) return;
    const sha = idea.confirmed_sha256;
    const ok = await run(() => researchIdeasApi.askToApply(idea.id, { confirmed_sha256: sha, result: basis, note: note.trim() || null }));
    if (ok) {
      setAsking(false);
      setNote("");
    }
  };

  return (
    <section aria-label="Apply to the bot" className="space-y-2 rounded-control border border-border-subtle p-3" data-testid="idea-apply">
      {open ? (
        <>
          <p className="text-body" role="status" data-testid="apply-request-sent">
            {APPLY_SENT_TEXT}
          </p>
          <p className="text-caption text-text-muted">
            Sent {formatWhen(open.created_at)}
            {open.note ? ` · Your note: ${open.note}` : ""}
          </p>
          {!readOnly ? (
            <div className="flex flex-wrap gap-2">
              <Button type="button" size="sm" variant="secondary" disabled={busy} onClick={() => void run(() => researchIdeasApi.resolveApply(idea.id, open.id, "done"))}>
                Mark done
              </Button>
              <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => void run(() => researchIdeasApi.resolveApply(idea.id, open.id, "declined"))}>
                Decline
              </Button>
            </div>
          ) : null}
        </>
      ) : asking && !readOnly ? (
        <form
          className="space-y-2"
          aria-label="Ask to apply to the bot"
          onSubmit={(e) => {
            e.preventDefault();
            void send();
          }}
        >
          <Label htmlFor={`apply-note-${idea.id}`}>Note for Claude (optional)</Label>
          <Textarea id={`apply-note-${idea.id}`} className="min-h-[56px]" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} />
          <p className="text-caption text-text-muted">
            This only sends a request. Claude prepares the change as a pull request; nothing changes on the bot until you
            confirm it.
          </p>
          <div className="flex gap-2">
            <Button type="submit" size="sm" disabled={busy}>
              Send request
            </Button>
            <Button type="button" size="sm" variant="ghost" onClick={() => setAsking(false)}>
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            size="sm"
            variant="secondary"
            disabled={readOnly || busy || !basis || !idea.confirmed_sha256}
            onClick={() => setAsking(true)}
          >
            Ask to apply to the bot
          </Button>
          <span className="text-caption text-text-muted">
            {readOnly ? "Off in the demo. " : ""}A pass is a lead to try on the demo, not proof.
          </span>
        </div>
      )}
      {last ? (
        <p className="text-caption text-text-muted" data-testid="apply-request-last">
          Last request {last.status === "done" ? "marked done" : "declined"} {formatWhen(last.resolved_at)}.
        </p>
      ) : null}
      <FieldError message={error} />
    </section>
  );
}

function Dates({ idea, testedOn }: { idea: Idea; testedOn: string | null }) {
  const rows: Array<[string, string | null]> = [
    ["Proposed", formatWhen(idea.created_at)],
    ["Confirmed", formatWhen(idea.confirmed_at)],
    ["Withdrawn", formatWhen(idea.withdrawn_at)],
    ["Tested", testedOn],
  ];
  return (
    <dl className="flex flex-wrap gap-x-4 gap-y-1 text-caption text-text-muted" data-testid="idea-dates">
      {rows
        .filter(([, value]) => value)
        .map(([label, value]) => (
          <div key={label} className="flex gap-1">
            <dt>{label}</dt>
            <dd className="font-data">{value}</dd>
          </div>
        ))}
    </dl>
  );
}

function Comments({ idea, readOnly, onSaved }: { idea: Idea; readOnly: boolean; onSaved: (idea: Idea) => void }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = async () => {
    if (!text.trim()) return;
    setBusy(true);
    setError(null);
    try {
      onSaved(await researchIdeasApi.comment(idea.id, text.trim()));
      setText("");
    } catch (err) {
      setError(friendlyError(err, "Could not save the comment."));
    } finally {
      setBusy(false);
    }
  };
  if (readOnly && !idea.comments.length) return null;
  return (
    <section aria-label="Comments" className="space-y-2 border-t border-border-subtle pt-3">
      <h4 className="text-label text-text-muted">Comments</h4>
      {idea.comments.length ? (
        <ul className="space-y-1 text-body">
          {idea.comments.map((c, i) => (
            <li key={`${c.created_at}-${i}`} className="break-words">
              {c.text} <span className="font-data text-caption text-text-muted">{formatWhen(c.created_at)}</span>
            </li>
          ))}
        </ul>
      ) : null}
      {!readOnly ? (
        <div className="flex flex-col gap-2 sm:flex-row">
          <Input aria-label="Add a comment" maxLength={500} placeholder="Add a comment" value={text} onChange={(e) => setText(e.target.value)} />
          <Button type="button" variant="secondary" disabled={busy || !text.trim()} onClick={() => void save()}>
            Add comment
          </Button>
        </div>
      ) : null}
      <FieldError message={error} />
    </section>
  );
}

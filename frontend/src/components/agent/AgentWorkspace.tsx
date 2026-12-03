"use client";

import Link from "next/link";
import { onSessionCleared, sessionGeneration } from "@/lib/auth/session-events";
import { useFocusTrap } from "@/hooks/useFocusTrap";
import { Paperclip, Send } from "lucide-react";
import { MemorySuggestions } from "@/components/agent/MemorySuggestions";
import { SavedReceipt } from "@/components/agent/SavedReceipt";
import { GuestAgentOffNotice } from "@/components/guest/GuestGate";
import { useSearchParams } from "next/navigation";
import { useAuth } from "@/contexts/AuthContext";
import { AGENT_TURN_TIMEOUT_MS, waitForAgent } from "@/lib/agent-turn-budget";
import type { VoiceTurn, VoiceTurnResult } from "@/lib/voice/conversation-types";
import { createAgentVoiceTransport } from "./agent-voice-transport";
import { ApiError } from "@/lib/api/client";
import { useGuestSandbox } from "@/hooks/useGuestSandbox";
import { isDemoLimitError } from "@/lib/guest-sandbox";
import { agentTurnRequest, agentTurnResponse } from "@/lib/api/generated/validators";
import { clearPendingTurns, pendingFor, persistPending, persistPendingDurably, pendingTurn, persistTypedDraft, typedDraftFor, recordTerminal, subscribeRecovery, recoveryDetails, removePending, type PendingTurn, type TurnBody } from "./turn-recovery";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { acknowledgedMessages, mergeProposals, proposalsFromMessages, reconcileMessages } from "./acknowledged-turn";
import { AgentMessageContent } from "./AgentMessageContent";
import {
  ATTACHMENT_ACCEPT, MAX_ATTACHMENTS, MessageAttachments, PendingAttachmentTray, attachmentProblem, uploadFailure,
  messageAttachments, type PendingAttachment,
} from "./AgentAttachments";
import { VoiceConversationControls } from "./VoiceConversationControls";
import { RealtimeVoiceControls } from "./RealtimeVoiceControls";
import { ProposalCard } from "./ProposalCard";
import { useConversationViewport } from "./useConversationViewport";
import { Button } from "@/components/ui/button";
import { PageHeader } from "@/components/ui/page-header";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/input";
import { formatDateTime, formatStrategyLabel } from "@/lib/format";
import { api } from "@/lib/api";
import type {
  AgentStructuredProposal,
  AgentTurnResult,
  ConversationMessageRecord,
  ConversationSummary,
} from "@/lib/api/types";
import { cn } from "@/lib/utils";

type LoadState<T> = {
  items: T[];
  error: string | null;
  loading: boolean;
};

const emptyLoad = { items: [], error: null, loading: true };
export { AGENT_TURN_TIMEOUT_MS } from "@/lib/agent-turn-budget";

function messageLabel(role: ConversationMessageRecord["role"]): string {
  if (role === "user") return "You";
  if (role === "assistant") return "Agent";
  return "System";
}

function visibleReply(reply: string | null): string | null {
  return (
    reply?.split("\n\nRecorded facts (not a confirmation):\n", 1)[0] ?? null
  );
}

function sourceDocumentFor(messages: ConversationMessageRecord[], messageId?: string | null): string | undefined {
  const message = messages.find(item => item.id === messageId && item.role === "user");
  const payload = message?.payload?.interactive_agent as Record<string, unknown> | undefined;
  return typeof payload?.source_document_id === "string" ? payload.source_document_id : undefined;
}

/** `tabs` renders under the page title (Chat / Documents). */
export function AgentWorkspace({ tabs }: { tabs?: ReactNode } = {}) {
  const { user, organization } = useAuth();
  const [sessionLive, setSessionLive] = useState(true);
  const recoveryScope = user && organization ? `${organization.id}:${user.id}` : null;
  const currentScope = useRef(recoveryScope);
  currentScope.current = recoveryScope;
  const params = useSearchParams();
  const strategyId = params.get("strategy_id");
  // `/strategy-lab/new` (and old Telegram links) redirect to `?intent=strategy`.
  const strategyIntent = params.get("intent") === "strategy";
  const [strategyContext, setStrategyContext] = useState<{ id: string; name: string } | null>(null);
  const [strategyError, setStrategyError] = useState<string | null>(null);
  const historyRef = useRef<HTMLDivElement>(null);
  const [mobile, setMobile] = useState(false);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const media = window.matchMedia("(max-width: 1023px)");
    const update = () => setMobile(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  const [historyOpen, setHistoryOpen] = useState(false);
  const historyOpenRef = useRef(historyOpen);
  historyOpenRef.current = historyOpen;
  const closeHistory = useCallback(() => setHistoryOpen(false), []);
  useFocusTrap(historyRef, historyOpen && mobile, closeHistory);
  const [pendingFiles, setPendingFiles] = useState<PendingAttachment[]>([]);
  const pendingKeys = useRef(new Set<string>());
  pendingKeys.current = new Set(pendingFiles.map((item) => item.key));
  const pendingFilesRef = useRef(pendingFiles);
  pendingFilesRef.current = pendingFiles;
  /** Empty the tray without sending: stored uploads are deleted so they stop counting against the allowance. */
  const discardPendingFiles = useCallback(() => {
    for (const item of pendingFilesRef.current) {
      if (item.attachment) void api.agent.deleteAttachment(item.attachment.attachment_id).catch(() => undefined);
    }
    setPendingFiles([]);
  }, []);
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const uploading = pendingFiles.some((item) => item.status === "uploading");
  const readyAttachments = pendingFiles.flatMap((item) => item.status === "ready" && item.attachment ? [item.attachment] : []);
  const attached = pendingFiles.length > 0;
  const failedUploads = pendingFiles.filter((item) => item.status === "error").length;
  // Opened from a Journal trade: the first message may read that trade's screenshots.
  const journalTradeId = params.get("journal_trade");
  const sendInFlight = useRef(false);
  const turnAbort = useRef<AbortController | null>(null);
  const turnConversation = useRef<string | null>(null);
  const contextGeneration = useRef(0);
  const activeConversation = useRef<string | null>(params.get("conversation"));
  const retainedMessages = useRef(new Map<string, ConversationMessageRecord[]>());
  const historyAbort = useRef<AbortController | null>(null);
  const decisionAbort = useRef<AbortController | null>(null);
  const strategyAbort = useRef<AbortController | null>(null);
  const historyGeneration = useRef(0);
  const historyScope = useRef(recoveryScope);
  const mounted = useRef(true);
  const conversationListGeneration = useRef(0);
  const [voiceContextKey, setVoiceContextKey] = useState(0);
  const [liveVoice, setLiveVoice] = useState<boolean | null>(null);
  const [historyLoading, setHistoryLoading] = useState<{ generation: number; kind: "tail" | "earlier" } | null>(null);
  const messagesLoading = historyLoading?.kind === "tail";
  const earlierLoading = historyLoading?.kind === "earlier";
  const [messagesRetry, setMessagesRetry] = useState(0);
  const [conversations, setConversations] =
    useState<LoadState<ConversationSummary>>(emptyLoad);
  const [conversationId, setConversationId] = useState<string | null>(
    params.get("conversation"),
  );
  const [messages, setMessages] = useState<ConversationMessageRecord[]>([]);
  const historyCursors = useRef(new Map<string, number>());
  const historyAnchor = useRef<{ element: HTMLElement; top: number; generation: number; conversation: string } | null>(null);
  const [earlierOffset, setEarlierOffset] = useState(0);
  const viewport = useConversationViewport(
    `${recoveryScope}:${conversationId}`,
    messages.at(-1)?.id ?? "",
  );
  useLayoutEffect(() => {
    const anchor = historyAnchor.current;
    if (!anchor) return;
    historyAnchor.current = null;
    if (mounted.current && anchor.element.isConnected &&
        anchor.generation === historyGeneration.current && anchor.conversation === activeConversation.current)
      window.scrollBy(0, anchor.element.getBoundingClientRect().top - anchor.top);
  }, [messages]);
  const [messagesError, setMessagesError] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const draftRef = useRef(draft);
  draftRef.current = draft;
  const typedDrafts = useRef(new Map<string | null, string>());
  const draftScope = useRef<string | null>(null);
  const [sending, setSending] = useState(false);
  const [sendOrigin, setSendOrigin] = useState<"text" | "voice" | null>(null);
  const [realtimeActive, setRealtimeActive] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  // Message of the last 429 "Demo limit reached" / quota answer, so it can be shown as a limit notice.
  const [limitMessage, setLimitMessage] = useState<string | null>(null);
  const { isGuest } = useGuestSandbox();
  const [latest, setLatest] = useState<AgentTurnResult | null>(null);
  const [proposals, setProposals] = useState<AgentStructuredProposal[]>([]);
  const [decidingId, setDecidingId] = useState<string | null>(null);
  // Decision failures belong to the proposal card, not the message composer.
  const [decisionErrors, setDecisionErrors] = useState<Record<string, string>>({});
  const [pending, setPending] = useState<PendingTurn | null>(null);
  const pendingRef = useRef<PendingTurn | null>(null);

  const rememberPending = useCallback((value: PendingTurn | null) => {
    if (recoveryScope) {
      if (value) persistPending(recoveryScope, value);
      else if (pendingRef.current) removePending(recoveryScope, pendingRef.current.key);
    }
    pendingRef.current = value;
    setPending(value);
  }, [recoveryScope]);

  useEffect(() => {
    if (!sessionLive || !recoveryScope) { draftScope.current = null; return; }
    if (draftScope.current !== recoveryScope) {
      draftScope.current = recoveryScope;
      setDraft(typedDraftFor(recoveryScope, conversationId));
      return;
    }
    persistTypedDraft(recoveryScope, conversationId, draft);
  }, [draft, conversationId, recoveryScope, sessionLive]);

  useEffect(() => {
    const value = recoveryScope ? pendingFor(recoveryScope, conversationId) : null;
    pendingRef.current = value;
    setPending(value);
  }, [recoveryScope, conversationId]);

  useEffect(() => {
    setSessionLive(Boolean(recoveryScope));
    if (!recoveryScope) return;
    return subscribeRecovery(recoveryScope, () => {
      const value = pendingFor(recoveryScope, activeConversation.current);
      pendingRef.current = value;
      if (mounted.current) setPending(value);
    });
  }, [recoveryScope]);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      turnAbort.current?.abort();
      historyAbort.current?.abort();
      decisionAbort.current?.abort();
      strategyAbort.current?.abort();
    };
  }, []);

  const changeConversation = useCallback((id: string | null, preserveDraft = true) => {
    if (preserveDraft) {
      typedDrafts.current.set(activeConversation.current, draftRef.current);
      if (recoveryScope && sessionLive) persistTypedDraft(recoveryScope, activeConversation.current, draftRef.current);
    }
    setVoiceContextKey(value => value + 1);
    contextGeneration.current++;
    activeConversation.current = id;
    const address = new URL(window.location.href);
    if (id) address.searchParams.set("conversation", id);
    else address.searchParams.delete("conversation");
    window.history.replaceState(null, "", address.pathname + address.search);
    turnAbort.current?.abort();
    historyAbort.current?.abort();
    historyGeneration.current++;
    decisionAbort.current?.abort();
    setConversationId(id);
    setMessages(id ? retainedMessages.current.get(id) ?? [] : []);
    setEarlierOffset(id ? historyCursors.current.get(id) ?? 0 : 0);
    setHistoryLoading(null);
    historyAnchor.current = null;
    setLatest(null);
    setProposals(id ? proposalsFromMessages(retainedMessages.current.get(id) ?? []) : []);
    setDecidingId(null);
    setDecisionErrors({});
    setDraft(typedDrafts.current.get(id) ?? (recoveryScope ? typedDraftFor(recoveryScope, id) : ""));
    discardPendingFiles();
    setSendError(null);
    setStrategyContext(null);
    setStrategyError(null);
  }, [discardPendingFiles, recoveryScope, sessionLive]);

  useLayoutEffect(() => {
    if (historyScope.current === recoveryScope) return;
    historyScope.current = recoveryScope;
    retainedMessages.current.clear();
    historyCursors.current.clear();
    typedDrafts.current.clear();
    strategyAbort.current?.abort();
    conversationListGeneration.current++;
    setConversations({ items: [], error: null, loading: false });
    changeConversation(null, false);
  }, [recoveryScope, changeConversation]);

  useEffect(() => {
    const controller = new AbortController();
    strategyAbort.current = controller;
    setStrategyContext(null);
    setStrategyError(null);
    async function loadBinding() {
      try {
        // Persisted conversation binding takes precedence over the entry URL.
        const binding = conversationId
          ? (await api.conversations.get(conversationId)).strategy_id
          : strategyId;
        if (controller.signal.aborted || !binding) return;
        const strategy = await api.strategies.get(binding, { signal: controller.signal });
        if (!controller.signal.aborted && strategy.id === binding)
          setStrategyContext({ id: strategy.id, name: strategy.name });
      } catch (error) {
        if (!controller.signal.aborted)
          setStrategyError(error instanceof Error ? error.message : "Strategy binding unavailable");
      }
    }
    void loadBinding();
    return () => controller.abort();
  }, [strategyId, conversationId, recoveryScope]);

  const urlConversation = params.get("conversation");
  useEffect(() => {
    if (urlConversation !== activeConversation.current) changeConversation(urlConversation);
  }, [urlConversation, changeConversation]);

  const beginHistory = useCallback((id: string, kind: "tail" | "earlier") => {
    historyAbort.current?.abort();
    const controller = new AbortController();
    historyAbort.current = controller;
    const generation = ++historyGeneration.current;
    const scope = currentScope.current;
    const session = sessionGeneration();
    const isCurrent = () => mounted.current && activeConversation.current === id &&
      scope !== null && scope === currentScope.current && session === sessionGeneration() &&
      generation === historyGeneration.current && !controller.signal.aborted;
    // Every replacement owns the loading indicator, including cancellations.
    // A superseded request may finish, but cannot release its successor's state.
    setHistoryLoading({ generation, kind });
    const finish = () => {
      if (mounted.current)
        setHistoryLoading(current => current?.generation === generation ? null : current);
    };
    return { controller, generation, isCurrent, finish };
  }, []);

  const reconcileHistory = useCallback(async (id: string) => {
    if (!currentScope.current) return;
    const { controller, isCurrent, finish } = beginHistory(id, "tail");
    setMessagesError(null);
    try {
      const page = await api.conversations.listMessages(
        id, { limit: 100, tail: true }, { signal: controller.signal },
      );
      if (!isCurrent()) return;
      const tailOffset = page.offset;
      const cursor = Math.min(historyCursors.current.get(id) ?? tailOffset, tailOffset);
      historyCursors.current.set(id, cursor);
      setEarlierOffset(cursor);
      const merged = reconcileMessages(page.items, retainedMessages.current.get(id) ?? []);
      retainedMessages.current.set(id, merged);
      setMessages(merged);
      setProposals(current => mergeProposals(current, proposalsFromMessages(merged)));
    } catch (error) {
      if (isCurrent()) setMessagesError(error instanceof Error ? error.message : "Messages unavailable");
    } finally {
      finish();
    }
  }, [beginHistory]);

  async function loadEarlier() {
    const id = conversationId;
    if (!id || historyLoading || !earlierOffset || !currentScope.current) return;
    const { controller, generation, isCurrent, finish } = beginHistory(id, "earlier");
    const anchor = viewport.thread.current?.querySelector<HTMLElement>('[data-testid="agent-message"]');
    setMessagesError(null);
    try {
      const offset = Math.max(0, earlierOffset - 100);
      const page = await api.conversations.listMessages(id, { limit: 100, offset }, { signal: controller.signal });
      if (!isCurrent()) return;
      const merged = reconcileMessages(page.items, retainedMessages.current.get(id) ?? []);
      retainedMessages.current.set(id, merged);
      historyCursors.current.set(id, offset);
      // Restore after React commits the prepended nodes. A scheduled frame can
      // precede a large mobile render and inspect the previous DOM instead.
      if (anchor) historyAnchor.current = {
        element: anchor, top: anchor.getBoundingClientRect().top, generation, conversation: id,
      };
      setEarlierOffset(offset);
      setMessages(merged);
      setProposals(current => mergeProposals(current, proposalsFromMessages(merged)));
    } catch (error) {
      if (isCurrent()) setMessagesError(error instanceof Error ? error.message : "Earlier messages unavailable");
    } finally {
      finish();
    }
  }

  useEffect(() => onSessionCleared(() => {
    setSessionLive(false);
    clearPendingTurns();
    typedDrafts.current.clear();
    pendingRef.current = null;
    setPending(null);
    retainedMessages.current.clear();
    historyCursors.current.clear();
    strategyAbort.current?.abort();
    setStrategyContext(null);
    changeConversation(null, false);
    typedDrafts.current.clear();
    setDraft("");
    setConversations({ items: [], error: null, loading: false });
  }), [changeConversation]);

  const refreshConversations = useCallback(async () => {
    if (!historyOpenRef.current) return;
    const generation = ++conversationListGeneration.current;
    const session = sessionGeneration();
    const scope = currentScope.current;
    if (!scope) return;
    const isCurrent = () => mounted.current && scope === currentScope.current &&
      generation === conversationListGeneration.current && session === sessionGeneration();
    setConversations((current) => ({ ...current, loading: true, error: null }));
    try {
      const page = await api.conversations.list({ limit: 30 });
      if (!isCurrent()) return;
      setConversations({ items: page.items, error: null, loading: false });
    } catch (error) {
      if (!isCurrent()) return;
      setConversations({
        items: [],
        error:
          error instanceof Error ? error.message : "Conversations unavailable",
        loading: false,
      });
    }
  }, []);

  useEffect(() => {
    void refreshConversations();
  }, [historyOpen, refreshConversations, recoveryScope]);

  useEffect(() => {
    if (!conversationId) {
      setMessages([]);
      setMessagesError(null);
      setHistoryLoading(null);
      return;
    }
    // The turn loads its own messages; avoid a competing history read on creation.
    if (turnConversation.current === conversationId) {
      turnConversation.current = null;
      return;
    }
    setMessages(retainedMessages.current.get(conversationId) ?? []);
    void reconcileHistory(conversationId);
  }, [conversationId, messagesRetry, reconcileHistory, recoveryScope]);

  async function runTurn(
    message = draft,
    source: "text" | "voice" = "text",
    recovery?: PendingTurn,
    voice?: VoiceTurn & { signal: AbortSignal },
  ): Promise<VoiceTurnResult> {
    const text = recovery?.body.message ?? (message.trim() || (readyAttachments.length ? "Please review the attached files." : ""));
    if (!text || !sessionLive || !recoveryScope || sendInFlight.current ||
        (!recovery && pendingRef.current) || (!recovery && !conversationId && strategyId && !strategyContext) ||
        (messagesLoading && messages.length === 0) || (voice && voice.conversationId !== activeConversation.current))
      return { outcome: "rejected" };
    const generation = contextGeneration.current;
    const session = sessionGeneration();
    const scope = recoveryScope;
    const isSameSession = () => session === sessionGeneration() && currentScope.current === scope;
    const isCurrent = () => mounted.current && isSameSession() && generation === contextGeneration.current;
    source = recovery?.origin ?? source;
    sendInFlight.current = true;
    const controller = new AbortController();
    const abort = () => controller.abort();
    voice?.signal.addEventListener("abort", abort, { once: true });
    if (voice?.signal.aborted) controller.abort();
    turnAbort.current = controller;
    const timeout = setTimeout(abort, AGENT_TURN_TIMEOUT_MS);
    setSending(true);
    setSendOrigin(source);
    setSendError(null);
    let request: PendingTurn | null = null;
    try {
      const sentAttachments = recovery ? [] : readyAttachments;
      const body: TurnBody = recovery?.body ?? {
        message: text, strategy_id: strategyContext?.id,
        conversation_id: voice?.conversationId ?? conversationId ?? undefined,
        ...(sentAttachments.length ? { attachment_ids: sentAttachments.map((item) => item.attachment_id) } : {}),
        ...(journalTradeId && !voice && !conversationId ? { journal_trade_id: journalTradeId } : {}),
      };
      // A locally rejected complete body never becomes an ambiguous saved request.
      if (!agentTurnRequest(body)) throw new ApiError("Invalid API request. Check the supplied fields.", 0, null);
      controller.signal.throwIfAborted();
      request = recovery ?? { key: voice?.turnKey ?? crypto.randomUUID(), body,
        conversationId: voice?.conversationId ?? conversationId, state: "uncertain", createdAt: new Date().toISOString(), origin: source,
        ...(voice ? { voice: { turnKey: voice.turnKey, transcript: voice.transcript,
          conversationId: voice.conversationId, origin: "voice" as const } } : {}) };
      rememberPending(request);
      const original = request;
      const publish = (result: AgentTurnResult): VoiceTurnResult => {
        if (typeof result?.reply !== "string" || typeof result.conversation_id !== "string" ||
            (original.body.conversation_id && result.conversation_id !== original.body.conversation_id))
          throw new ApiError("API returned an invalid response.", 200, null);
        if (!isSameSession()) return { outcome: "uncertain" };
        const retained = reconcileMessages(retainedMessages.current.get(result.conversation_id) ?? [],
          acknowledgedMessages(text, result, original.body.source_document_id ?? undefined, sentAttachments));
        retainedMessages.current.set(result.conversation_id, retained);
        const capturePending = result.capture_status === "unavailable" && Boolean(result.capture_error?.includes("pending"));
        if (capturePending) persistPending(scope, { ...original, conversationId: result.conversation_id, state: "turn_capture" });
        else recordTerminal(scope, { turnKey: original.key, conversationId: result.conversation_id,
          outcome: "acknowledged", origin: original.origin });
        // Keep replies in their own conversation; a late A response cannot mutate B.
        if (mounted.current && (isCurrent() || activeConversation.current === result.conversation_id)) {
          if (isCurrent()) {
            if (sentAttachments.length) {
              const sentIds = new Set(sentAttachments.map((item) => item.attachment_id));
              // Keep failed files and files added while the reply was running.
              setPendingFiles((current) => current.filter((item) => !(item.attachment && sentIds.has(item.attachment.attachment_id))));
            }
            if (source === "text") setDraft(current => current.trim() === text ? "" : current);
          }
          setLatest(result);
          setProposals(current => mergeProposals(current, result.proposals ?? []));
          if (activeConversation.current !== result.conversation_id) {
            if (activeConversation.current === null) {
              typedDrafts.current.delete(null);
              persistTypedDraft(scope, null, "");
            }
            turnConversation.current = result.conversation_id;
            activeConversation.current = result.conversation_id;
            const address = new URL(window.location.href);
            address.searchParams.set("conversation", result.conversation_id);
            window.history.replaceState(null, "", address.pathname + address.search);
            setConversationId(result.conversation_id);
          }
          setMessages(retained); setMessagesError(null);
          // Publish the acknowledgment before awaiting or fetching history.
          void reconcileHistory(result.conversation_id);
          void refreshConversations();
        }
        return capturePending ? { outcome: "uncertain" }
          : { outcome: "acknowledged", reply: visibleReply(result.reply) ?? result.reply };
      };
      // Observe proven late acknowledgments even when the caller stopped waiting.
      const response = api.agent.turn(original.body,
        { signal: controller.signal, headers: { "Idempotency-Key": original.key } }).then(publish);
      return await waitForAgent(response, controller.signal);
    } catch (error) {
      if (!isSameSession()) return { outcome: "uncertain" };
      const conflict = error instanceof ApiError && error.status === 409 ? recoveryDetails(error.body) : null;
      if (conflict && request) persistPending(scope, { ...request, state: conflict.reason, conversationId: conflict.conversation_id });
      if (isCurrent()) {
        if (isDemoLimitError(error) && error instanceof Error) setLimitMessage(error.message);
        setSendError(controller.signal.aborted
          ? "Agent response timed out or was interrupted. Keep this request and recover its saved result."
          : error instanceof Error ? error.message : "Message failed");
      }
      return { outcome: request ? "uncertain" : "rejected" };
    } finally {
      clearTimeout(timeout);
      voice?.signal.removeEventListener("abort", abort);
      if (turnAbort.current === controller) {
        turnAbort.current = null;
        sendInFlight.current = false;
        if (mounted.current) { setSending(false); setSendOrigin(null); }
      }
    }
  }

  function discardUpload(attachmentId: string) {
    void api.agent.deleteAttachment(attachmentId).catch(() => undefined);
  }

  function removeAttachment(key: string) {
    const item = pendingFiles.find((entry) => entry.key === key);
    if (item?.attachment) discardUpload(item.attachment.attachment_id);
    setPendingFiles((current) => current.filter((entry) => entry.key !== key));
  }

  function addFiles(list: FileList) {
    const room = MAX_ATTACHMENTS - pendingFiles.length;
    const files = Array.from(list).slice(0, Math.max(room, 0));
    if (list.length > files.length) setSendError(`Attach at most ${MAX_ATTACHMENTS} files to one message.`);
    const scope = recoveryScope;
    for (const file of files) {
      const key = crypto.randomUUID();
      const problem = attachmentProblem(file);
      setPendingFiles((current) => [...current, { key, file, status: problem ? "error" : "uploading", error: problem ?? undefined }]);
      if (problem) continue;
      startUpload(key, file, scope);
    }
  }

  function startUpload(key: string, file: File, scope: typeof recoveryScope) {
    void api.agent.uploadAttachment(file).then(
      (attachment) => {
        if (!mounted.current || currentScope.current !== scope || !pendingKeys.current.has(key)) {
          // Removed (or left) while uploading: release the stored upload.
          discardUpload(attachment.attachment_id);
          return;
        }
        setPendingFiles((current) => current.map((item) => item.key === key ? { ...item, status: "ready", attachment } : item));
      },
      (problem) => {
        if (!mounted.current || currentScope.current !== scope) return;
        const failure = uploadFailure(problem);
        setPendingFiles((current) => current.map((item) => item.key === key
          ? { ...item, status: "error", error: failure.message, retryable: failure.retryable } : item));
      },
    );
  }

  function retryUpload(key: string) {
    const item = pendingFiles.find((entry) => entry.key === key);
    if (!item || item.status !== "error" || !item.retryable) return;
    setPendingFiles((current) => current.map((entry) => entry.key === key
      ? { ...entry, status: "uploading", error: undefined, retryable: false } : entry));
    startUpload(key, item.file, recoveryScope);
  }

  async function sendMessage(message = draft, source: "text" | "voice" = "text", recovery?: PendingTurn): Promise<boolean> {
    return (await runTurn(message, source, recovery)).outcome === "acknowledged";
  }

  const voiceRun = useRef(runTurn);
  voiceRun.current = runTurn;
  const voiceTransport = useMemo(() => createAgentVoiceTransport(recoveryScope ?? "", (request, recovery) =>
    voiceRun.current(request.transcript, "voice", recovery, request)), [recoveryScope]);

  function retainRealtimeTurn(key: string, body: TurnBody): boolean {
    if (!sessionLive || !recoveryScope || currentScope.current !== recoveryScope ||
        !agentTurnRequest(body) || body.conversation_id !== activeConversation.current ||
        !body.conversation_id || sendInFlight.current || pendingRef.current) return false;
    const original: PendingTurn = {
      key, body, conversationId: body.conversation_id, state: "uncertain",
      createdAt: new Date().toISOString(), origin: "voice",
      voice: { turnKey: key, transcript: body.message, conversationId: body.conversation_id, origin: "voice" },
    };
    if (!persistPendingDurably(recoveryScope, original)) {
      removePending(recoveryScope, key);
      return false;
    }
    pendingRef.current = original; setPending(original);
    return true;
  }

  function acknowledgeRealtimeTurn(key: string, result: AgentTurnResult): boolean {
    if (!sessionLive || !recoveryScope || currentScope.current !== recoveryScope || !agentTurnResponse(result)) return false;
    const original = pendingTurn(recoveryScope, key);
    if (!original || original.body.conversation_id !== result.conversation_id ||
        result.conversation_id !== activeConversation.current) return false;
    const retained = reconcileMessages(retainedMessages.current.get(result.conversation_id) ?? [],
      acknowledgedMessages(original.body.message, result, original.body.source_document_id ?? undefined));
    retainedMessages.current.set(result.conversation_id, retained);
    const capturePending = result.capture_status === "unavailable" && Boolean(result.capture_error?.includes("pending"));
    if (capturePending) persistPending(recoveryScope, { ...original, state: "turn_capture" });
    else recordTerminal(recoveryScope, { turnKey: key, conversationId: result.conversation_id, outcome: "acknowledged", origin: "voice" });
    setLatest(result); setMessages(retained); setMessagesError(null);
    setProposals(current => mergeProposals(current, result.proposals ?? []));
    void reconcileHistory(result.conversation_id);
    void refreshConversations();
    return true;
  }

  async function ensureConversation(signal: AbortSignal): Promise<string | null> {
    if (activeConversation.current) return activeConversation.current;
    if (!sessionLive || !recoveryScope || sendInFlight.current || pendingRef.current || (strategyId && !strategyContext)) return null;
    const generation = contextGeneration.current;
    const session = sessionGeneration();
    const controller = new AbortController();
    const abort = () => controller.abort();
    signal.addEventListener("abort", abort, { once: true });
    if (signal.aborted) controller.abort();
    sendInFlight.current = true;
    turnAbort.current = controller;
    setSending(true); setSendOrigin("voice");
    const timer = setTimeout(abort, AGENT_TURN_TIMEOUT_MS);
    try {
      const conversation = await waitForAgent(api.conversations.create(strategyContext ? { strategy_id: strategyContext.id } : {}), controller.signal);
      if (!mounted.current || generation !== contextGeneration.current || session !== sessionGeneration()) return null;
      typedDrafts.current.delete(null);
      persistTypedDraft(recoveryScope, null, "");
      activeConversation.current = conversation.id;
      turnConversation.current = conversation.id;
      setConversationId(conversation.id);
      const address = new URL(window.location.href);
      address.searchParams.set("conversation", conversation.id);
      window.history.replaceState(null, "", address.pathname + address.search);
      void refreshConversations();
      return conversation.id;
    } finally {
      clearTimeout(timer); signal.removeEventListener("abort", abort);
      if (turnAbort.current === controller) {
        turnAbort.current = null; sendInFlight.current = false;
        if (mounted.current) { setSending(false); setSendOrigin(null); }
      }
    }
  }

  async function decideProposal(
    proposal: AgentStructuredProposal,
    statement: "I confirm" | "I reject",
  ) {
    if (decidingId) return;
    const generation = contextGeneration.current;
    const controller = new AbortController();
    decisionAbort.current = controller;
    const isCurrent = () => mounted.current && generation === contextGeneration.current && !controller.signal.aborted;
    setDecidingId(proposal.proposal_id);
    setDecisionErrors((current) => {
      const next = { ...current };
      delete next[proposal.proposal_id];
      return next;
    });
    try {
      const request = {
        conversation_id: proposal.conversation_id,
        expected_content_hash: proposal.content_hash,
        statement,
      };
      const updated =
        statement === "I confirm"
          ? await api.agent.confirmProposal(proposal.proposal_id, request, { signal: controller.signal })
          : await api.agent.rejectProposal(proposal.proposal_id, request, { signal: controller.signal });
      if (!isCurrent()) return;
      const retained = retainedMessages.current.get(updated.conversation_id) ?? [];
      const next = retained.map(message => {
        const values = proposalsFromMessages([message]);
        if (!values.some(item => item.proposal_id === updated.proposal_id)) return message;
        return { ...message, payload: { ...message.payload, interactive_agent: {
          ...(message.payload?.interactive_agent as Record<string, unknown>),
          proposals: values.map(item => item.proposal_id === updated.proposal_id ? updated : item),
        } } };
      });
      retainedMessages.current.set(updated.conversation_id, next);
      setProposals((current) =>
        current.map((item) =>
          item.proposal_id === updated.proposal_id ? updated : item,
        ),
      );
    } catch (error) {
      if (!isCurrent()) return;
      const message = error instanceof Error ? error.message : "Proposal decision failed.";
      setDecisionErrors((current) => ({ ...current, [proposal.proposal_id]: message }));
    } finally {
      if (isCurrent()) setDecidingId(null);
    }
  }

  return (
    <div
      className="page-sections [&_input]:text-base [&_select]:text-base [&_textarea]:text-base lg:[&_input]:text-sm lg:[&_select]:text-sm lg:[&_textarea]:text-sm"
      data-testid="agent-workspace"
    >
      <PageHeader className="hidden lg:flex" title="Agent" />
      <PageHeader className="lg:hidden" compact title="Agent" />
      {tabs}
      {strategyContext || strategyError || (strategyId && !conversationId) ? <div className="flex flex-wrap gap-3 text-sm" data-testid="agent-strategy-context">
        {strategyContext ? <><span>Strategy: {formatStrategyLabel(strategyContext.name)}</span>
          <Link href={`/strategy-lab/${encodeURIComponent(strategyContext.id)}`} className="underline">Back to strategy</Link></> :
          strategyError ? <p role="alert">Strategy unavailable: {strategyError}</p> : <p role="status">Loading strategy context…</p>}
      </div> : null}
      <div className="flex flex-wrap gap-2" aria-label="Conversation controls">
        <Button
          type="button"
          variant="secondary"
          className="min-h-11"
          onClick={() => {
            changeConversation(null);
            setMessages([]);
            setLatest(null);
            setProposals([]);
            setSendError(null);
            discardPendingFiles();
          }}
        >
          New conversation
        </Button>
        <Button
          variant="outline"
          aria-expanded={historyOpen}
          onClick={() => setHistoryOpen((v) => !v)}
        >
          History
        </Button>
      </div>
      {/* Suggesting notes calls a model: off with the rest of the agent in the demo. */}
      {isGuest ? null : <MemorySuggestions conversationId={conversationId} />}

      <div
        className={
          historyOpen
            ? "grid gap-4 lg:grid-cols-[16rem_minmax(0,1fr)]"
            : "grid gap-4"
        }
      >
        {historyOpen && (
          <>
            <button
              className="fixed inset-0 z-50 bg-black/60 lg:hidden"
              aria-label="Close history"
              onClick={() => setHistoryOpen(false)}
            />
            <div
              ref={historyRef}
              role={mobile ? "dialog" : "complementary"}
              aria-modal={mobile ? true : undefined}
              aria-label="Conversation history"
              data-testid="agent-history"
              className="fixed inset-y-0 left-0 z-[60] w-[min(20rem,calc(100vw-2rem))] overflow-y-auto rounded-none border border-border-subtle bg-surface-0 lg:relative lg:inset-auto lg:z-auto lg:w-auto lg:self-start lg:overflow-visible lg:rounded-card"
            >
              <CardHeader className="border-b border-border-subtle pb-2">
                <CardTitle className="text-section">History</CardTitle>
                <Button variant="ghost" onClick={() => setHistoryOpen(false)}>
                  Close history
                </Button>
              </CardHeader>
              <CardContent className="card-inner max-h-[min(70vh,32rem)] overflow-y-auto p-2 lg:max-h-none">
                {conversations.loading ? (
                  <p className="text-caption text-text-muted">Loading…</p>
                ) : null}
                {conversations.error ? (
                  <p
                    className="text-sm text-danger"
                    data-testid="agent-history-error"
                  >
                    {conversations.error}
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="mt-2"
                      onClick={() => void refreshConversations()}
                    >
                      Retry history
                    </Button>
                  </p>
                ) : null}
                {!conversations.loading &&
                conversations.items.length === 0 &&
                !conversations.error ? (
                  <p className="text-sm text-text-muted">
                    No conversations yet.
                  </p>
                ) : null}
                <ul className="space-y-1">
                  {conversations.items.map((item) => (
                    <li key={item.id}>
                      <button
                        type="button"
                        className={cn(
                          "min-h-11 w-full break-words rounded-control border border-transparent px-3 py-3 text-left text-sm",
                          item.id === conversationId
                            ? "border-accent-border bg-accent-muted text-text-primary"
                            : "text-text-secondary hover:bg-surface-1",
                        )}
                        aria-current={
                          item.id === conversationId ? "true" : undefined
                        }
                        onClick={() => {
                          if (item.id === conversationId) return;
                          setLatest(null);
                          setProposals([]);
                          setSendError(null);
                          changeConversation(item.id);
                          setHistoryOpen(false);
                        }}
                      >
                        {item.title?.trim() || "Untitled"}
                      </button>
                    </li>
                  ))}
                </ul>
              </CardContent>
            </div>
          </>
        )}

        <div className="order-1 flex min-w-0 flex-col gap-4 lg:order-2">
          <Card className="order-1 border-border-subtle">
            <CardContent className="card-inner pt-3 lg:pt-4">
              {messagesError ? (
                <div
                  role="alert"
                  className="rounded-control border border-danger-border bg-danger-muted p-3 text-sm text-danger"
                >
                  <p>Conversation unavailable: {messagesError}</p>
                  <Button
                    variant="outline"
                    size="sm"
                    className="mt-2"
                    onClick={() => setMessagesRetry((value) => value + 1)}
                  >
                    Retry conversation
                  </Button>
                </div>
              ) : null}
              <div
                ref={viewport.thread}
                aria-label="Conversation messages"
                aria-busy={messagesLoading}
                className="flex min-h-48 flex-col gap-4 lg:min-h-64"
                data-testid="agent-thread"
              >
                {earlierOffset > 0 ? <Button type="button" variant="outline" size="sm"
                  className="self-start" disabled={earlierLoading || messagesLoading}
                  onClick={() => void loadEarlier()}>
                  {earlierLoading ? "Loading earlier messages…" : "Earlier messages"}
                </Button> : null}
                {messagesLoading && messages.length === 0 ? (
                  <p role="status" className="py-6 text-sm text-text-secondary">
                    Loading conversation…
                  </p>
                ) : messages.length === 0 ? (
                  <p className="py-4 text-sm text-text-muted">
                    Start a conversation.
                  </p>
                ) : (
                  messages.map((message) => {
                    const capture = (message.payload?.interactive_agent as
                      Record<string, unknown> | undefined)?.capture as
                      Parameters<typeof SavedReceipt>[0]["capture"] | undefined;
                    return (
                      <div
                      key={message.id}
                      data-testid="agent-message"
                      data-message-id={message.id}
                      data-role={message.role}
                      className={cn(
                        "min-w-0 max-w-[95%] rounded-card border px-4 py-3 text-base leading-relaxed sm:max-w-[85%]",
                        message.role === "user"
                          ? "ml-auto border-border bg-surface-2 text-text-primary"
                          : "mr-auto border-border-subtle bg-surface-0 text-text-secondary",
                      )}
                    >
                      <p className="mb-2 text-xs font-medium text-text-secondary">
                        {messageLabel(message.role)} ·{" "}
                        {formatDateTime(message.created_at)}
                      </p>
                      <AgentMessageContent message={message} />
                      {message.role === "user" ? <MessageAttachments items={messageAttachments(message.payload)} /> : null}
                      {message.role === "assistant" && capture ? (
                        <SavedReceipt
                          capture={capture}
                          conversationId={conversationId!}
                          sourceDocumentId={sourceDocumentFor(messages, capture.source_message_id)}
                        />
                      ) : null}
                      </div>
                    );
                  })
                )}
              </div>

              {sending ? (
                <p
                  role="status"
                  className="rounded-control border border-border-subtle bg-surface-0/40 p-3 text-sm text-text-secondary"
                >
                  Agent is reviewing your message…
                </p>
              ) : null}
              {pending ? <div role="status" data-testid="agent-turn-recovery" className="space-y-2 rounded-control border border-warning-border p-3 text-sm">
                <p>{pending.state === "turn_running" || pending.state === "turn_capture" || pending.state === "conversation_turn_in_progress"
                  ? "The request is still processing. Recovery uses its original message and key."
                  : pending.state === "uncertain" ? "The response is uncertain. Recover the original request before starting another."
                    : `Request state: ${pending.state}. Review history before deliberately starting a new turn.`}</p>
                {pending.origin !== "voice" ? <Button disabled={sending} onClick={() => void sendMessage(pending.body.message, "text", pending)}>Recover original request</Button> : null}
                {pending.origin === "voice" && !realtimeActive ? <Button disabled={sending} onClick={() => void sendMessage(pending.body.message, "voice", pending)}>Recover voice request</Button> : null}
                {pending.conversationId ? <Button variant="outline" onClick={() => {
                  changeConversation(pending.conversationId);
                  void reconcileHistory(pending.conversationId!);
                }}>Check saved history</Button> : null}
                {!['uncertain', 'turn_running', 'turn_capture', 'conversation_turn_in_progress'].includes(pending.state)
                  ? <Button variant="outline" onClick={() => rememberPending(null)}>Start a new turn</Button> : null}
              </div> : null}
              {proposals.length > 0 ? (
                <ul className="space-y-2" data-testid="agent-proposals">
                  {proposals.map((proposal) => (
                    <ProposalCard
                      key={proposal.proposal_id}
                      proposal={proposal}
                      deciding={decidingId !== null}
                      onDecide={(statement) => void decideProposal(proposal, statement)}
                      error={decisionErrors[proposal.proposal_id] ?? null}
                    />
                  ))}
                </ul>
              ) : null}
              {latest &&
                !messages.some(
                  (m) =>
                    m.id === latest.assistant_message_id &&
                    (
                      m.payload?.interactive_agent as
                        Record<string, unknown> | undefined
                    )?.capture,
                ) && (
                  <SavedReceipt
                    conversationId={latest.conversation_id}
                    sourceDocumentId={sourceDocumentFor(messages, latest.capture_source_message_id)}
                    capture={{
                      saved_entries: latest.saved_entries ?? [],
                      status: latest.capture_status ?? "not_needed",
                      error: latest.capture_error,
                      clarification: latest.capture_clarification,
                      source_message_id: latest.capture_source_message_id,
                    }}
                  />
                )}
              {/* The demo agent is off (no model calls for guests): a notice replaces the message box. */}
              {isGuest ? <GuestAgentOffNotice /> : <form
                ref={viewport.composer}
                data-testid="agent-composer"
                className="scroll-mb-[calc(5rem+env(safe-area-inset-bottom,0px))] space-y-3 border-t border-border-subtle pt-4 lg:scroll-mb-4"
                onSubmit={(event) => {
                  event.preventDefault();
                  void sendMessage();
                }}
                onDragOver={(event) => {
                  if (!Array.from(event.dataTransfer?.types ?? []).includes("Files")) return;
                  event.preventDefault();
                  setDragging(true);
                }}
                onDragLeave={(event) => {
                  if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false);
                }}
                onDrop={(event) => {
                  if (!event.dataTransfer?.files?.length) return;
                  event.preventDefault();
                  setDragging(false);
                  addFiles(event.dataTransfer.files);
                }}
              >
                {dragging ? (
                  <p className="rounded-control border border-dashed border-border p-3 text-center text-sm text-text-secondary">
                    Drop images or documents to attach them
                  </p>
                ) : null}
                <Textarea
                  aria-label="Message"
                  className="min-h-20 resize-y"
                  value={draft}
                  onChange={(event) => setDraft(event.target.value)}
                  placeholder="Ask about a paper trade, a rule, or a journal note."
                  onPaste={(event) => {
                    const files = event.clipboardData?.files;
                    if (files?.length) {
                      event.preventDefault();
                      addFiles(files);
                    }
                  }}
                />
                {journalTradeId && !conversationId ? (
                  <p className="text-caption text-text-muted" data-testid="agent-journal-trade-hint">
                    Your first message includes the screenshots attached to this Journal trade (up to 3). Name the trade
                    in your message for its recorded details.
                  </p>
                ) : null}
                <PendingAttachmentTray items={pendingFiles} disabled={sending}
                  onRemove={removeAttachment} onRetry={retryUpload} />
                {failedUploads > 0 ? (
                  <p className="text-caption text-danger" role="status" data-testid="agent-failed-upload-hint">
                    {failedUploads === 1 ? "One file didn't upload." : `${failedUploads} files didn't upload.`} Retry or remove
                    {failedUploads === 1 ? " it" : " them"} before sending.
                  </p>
                ) : null}
                {pendingFiles.length > 0 ? (
                  <p className="text-caption text-text-muted">
                    Files are read with the message you send them with. Attach them again to discuss them later.
                  </p>
                ) : null}
                <div className="flex flex-wrap items-center gap-2 [&_button]:h-11">
                  <Button
                    type="submit"
                    disabled={
                      !sessionLive || sending || Boolean(pending) ||
                      Boolean(!conversationId && strategyId && !strategyContext) ||
                      (messagesLoading && messages.length === 0) ||
                      (!draft.trim() && readyAttachments.length === 0) || uploading || failedUploads > 0
                    }
                  >
                    <Send className="h-4 w-4" aria-hidden="true" />
                    {sending ? "Sending…" : "Send"}
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    disabled={!sessionLive || sending || pendingFiles.length >= MAX_ATTACHMENTS}
                    onClick={() => fileInput.current?.click()}
                  >
                    <Paperclip className="h-4 w-4" aria-hidden="true" />
                    Attach
                  </Button>
                  <input
                    ref={fileInput}
                    type="file"
                    multiple
                    hidden
                    aria-label="Attach files"
                    accept={ATTACHMENT_ACCEPT}
                    onChange={(event) => {
                      if (event.target.files?.length) addFiles(event.target.files);
                      event.target.value = "";
                    }}
                  />
                  <RealtimeVoiceControls
                    conversationId={conversationId} sessionKey={recoveryScope} contextKey={voiceContextKey}
                    authenticated={Boolean(recoveryScope) && sessionLive}
                    disabled={sending || Boolean(pending) || Boolean(attached) || Boolean(!conversationId && strategyId && !strategyContext)}
                    strategyId={strategyContext?.id} symbol={params.get("symbol") ?? undefined}
                    ensureConversation={ensureConversation} onPending={retainRealtimeTurn}
                    onResult={acknowledgeRealtimeTurn} onActive={setRealtimeActive}
                    onAvailability={setLiveVoice}
                  />
                </div>

                {strategyIntent ? (
                  <p className="text-sm text-text-muted" data-testid="agent-strategy-intent-hint">
                    New strategy: describe the setup in your message. The agent will ask if anything is unclear.
                  </p>
                ) : null}
                {/* One mic: browser dictation only when live voice is not known to be available. */}
                {liveVoice !== true ? <VoiceConversationControls
                  conversationId={conversationId}
                  sessionKey={recoveryScope}
                  authenticated={Boolean(recoveryScope) && sessionLive}
                  contextKey={voiceContextKey}
                  disabled={realtimeActive || (sending && sendOrigin !== "voice") ||
                    Boolean(pending && pending.origin !== "voice") ||
                    Boolean(!conversationId && strategyId && !strategyContext) ||
                    (messagesLoading && messages.length === 0) || uploading}
                  typedDraft={draft}
                  onTypedDraftChange={setDraft}
                  transport={voiceTransport}
                  ensureConversation={ensureConversation}
                  showReply={false}
                /> : null}
                {sendError && sendError === limitMessage ? (
                  <p
                    role="alert"
                    data-testid="agent-limit-notice"
                    className="rounded-control border border-warning-border bg-warning-muted p-3 text-sm font-medium text-warning"
                  >
                    {sendError}
                  </p>
                ) : sendError ? (
                  <p
                    role="alert"
                    className="rounded-control border border-danger-border bg-danger-muted p-3 text-sm text-danger"
                  >
                    {sendError} Your message draft is kept until a successful
                    send.
                  </p>
                ) : null}
              </form>}
            </CardContent>
          </Card>
          {messages.length > 0 && viewport.away ? <Button type="button"
            className="fixed bottom-[calc(5rem+env(safe-area-inset-bottom,0px))] right-4 z-40 shadow-lg lg:bottom-4"
            onClick={viewport.returnToLatest}>Latest messages ↓</Button> : null}
        </div>
      </div>
    </div>
  );
}

"use client";

import { useSearchParams } from "next/navigation";

import { AgentWorkspace } from "@/components/agent/AgentWorkspace";
import { DocumentsPanel } from "@/components/agent/DocumentsPanel";
import { MemoryPanel } from "@/components/agent/MemoryPanel";
import { TradingProfilePanel } from "@/components/agent/TradingProfilePanel";
import { LinkTabs } from "@/components/ui/link-tabs";
import { PageHeader } from "@/components/ui/page-header";

function AgentTabs({ active }: { active: "chat" | "documents" | "memory" | "profile" }) {
  return (
    <LinkTabs
      aria-label="Agent views"
      activeId={active}
      items={[
        { id: "chat", label: "Chat", href: "/agent" },
        { id: "documents", label: "Documents", href: "/agent?tab=documents" },
        { id: "memory", label: "Memory", href: "/agent?tab=memory" },
        { id: "profile", label: "Trading profile", href: "/agent?tab=profile" },
      ]}
    />
  );
}

export default function AgentPage() {
  const params = useSearchParams();
  if (params.get("tab") === "documents")
    return (
      <div className="page-sections" data-testid="agent-documents">
        <PageHeader title="Agent" />
        <AgentTabs active="documents" />
        <DocumentsPanel documentId={params.get("document_id") ?? params.get("document")} savedId={params.get("saved")} />
      </div>
    );
  if (params.get("tab") === "memory")
    return (
      <div className="page-sections" data-testid="agent-memory-tab">
        <PageHeader title="Agent" />
        <AgentTabs active="memory" />
        <MemoryPanel />
      </div>
    );
  if (params.get("tab") === "profile")
    return (
      <div className="page-sections" data-testid="agent-profile">
        <PageHeader title="Agent" />
        <AgentTabs active="profile" />
        <TradingProfilePanel />
      </div>
    );
  return <AgentWorkspace tabs={<AgentTabs active="chat" />} />;
}

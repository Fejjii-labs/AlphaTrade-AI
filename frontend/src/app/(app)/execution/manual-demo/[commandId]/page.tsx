"use client";

import { UnavailableForGuest } from "@/components/guest/GuestGate";
import { useAuth } from "@/contexts/AuthContext";
import { useParams } from "next/navigation";
import { ManualDemoDetail } from "@/components/settings/ManualDemoDetail";

export default function ManualDemoCommandPage() {
  const { user, organization } = useAuth();
  const { commandId } = useParams<{ commandId: string }>();
  return (
    <UnavailableForGuest title="Demo order">
      <ManualDemoDetail
        key={`${organization?.id}:${user?.id}:${commandId}`}
        commandId={commandId}
      />
    </UnavailableForGuest>
  );
}

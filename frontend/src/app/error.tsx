"use client";

import { RouteErrorFallback } from "@/components/RouteErrorFallback";

export default function RouteError(props: { error: Error & { digest?: string }; reset: () => void }) {
  return <RouteErrorFallback {...props} />;
}

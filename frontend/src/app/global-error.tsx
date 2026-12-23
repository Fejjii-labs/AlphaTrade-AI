"use client";

import "./globals.css";

import { RouteErrorFallback } from "@/components/RouteErrorFallback";

/** Catches errors in the root layout itself; must render its own <html>/<body>. */
export default function GlobalError(props: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <html lang="en" className="dark" data-theme="dark">
      <body className="min-h-screen bg-background font-sans antialiased">
        <RouteErrorFallback {...props} fullPage />
      </body>
    </html>
  );
}

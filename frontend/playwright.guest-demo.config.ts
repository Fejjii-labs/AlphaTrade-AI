import { defineConfig } from "@playwright/test";

import base from "./playwright.config";

const apiURL = process.env.PLAYWRIGHT_API_URL ?? "http://localhost:8000";

/**
 * "Try the demo" smoke test against the real API (SQLite fixture, mock providers) with the
 * guest sandbox switched on. Run: `npx playwright test -c playwright.guest-demo.config.ts`
 * (set PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH to use an installed Chrome).
 */
const [backend, ...rest] = Array.isArray(base.webServer) ? base.webServer : [];

export default defineConfig({
  ...base,
  testMatch: "e2e/guest-demo.spec.ts",
  projects: base.projects?.filter((project) => project.name === "chromium"),
  outputDir: "/tmp/alphatrade-guest-demo-test-results",
  webServer: backend
    ? [
        {
          ...backend,
          env: {
            ...(backend.env ?? {}),
            GUEST_DEMO_ENABLED: "true",
            // Several sandboxes are started per run (desktop and phone tests).
            GUEST_DEMO_CREATIONS_PER_IP_PER_HOUR: "100",
          },
          url: `${apiURL}/health`,
          // A reused server may have the demo switched off; always start the fixture here.
          reuseExistingServer: false,
        },
        ...rest,
      ]
    : base.webServer,
});

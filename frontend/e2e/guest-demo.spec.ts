import { expect, test, type Page } from "@playwright/test";

/**
 * "Try the demo": the login page offers a sandbox, the guest lands on a populated dashboard,
 * and the main pages load with the demo banner and no forbidden/error states.
 *
 * Needs the API running with GUEST_DEMO_ENABLED=true (see playwright.guest-demo.config.ts).
 */

const FORBIDDEN = /forbidden|no access|not available in the demo sandbox/i;

function trackBlockedCalls(page: Page): string[] {
  const blocked: string[] = [];
  page.on("response", (response) => {
    if (response.status() === 403) blocked.push(`${response.request().method()} ${response.url()}`);
  });
  return blocked;
}

async function startDemo(page: Page) {
  await page.goto("/login");
  await page.getByRole("button", { name: "Try the demo" }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByTestId("guest-demo-banner")).toContainText("Demo mode: sample data");
}

async function expectCalmPage(page: Page, blocked: string[]) {
  await expect(page.getByTestId("guest-demo-banner")).toBeVisible();
  await expect(page.getByTestId("error-state")).toHaveCount(0);
  await expect(page.getByText(FORBIDDEN)).toHaveCount(0);
  expect(blocked, "a guest page called a route the sandbox blocks").toEqual([]);
}

test("guest demo: login, populated dashboard, main pages", async ({ page }) => {
  const blocked = trackBlockedCalls(page);
  await page.goto("/login");
  await expect(page.getByText("Sample data only. Nothing is real.")).toBeVisible();
  await page.getByRole("button", { name: "Try the demo" }).click();

  await expect(page).toHaveURL(/\/$/);
  const banner = page.getByTestId("guest-demo-banner");
  await expect(banner).toContainText(/Demo mode: sample data, resets in \d+ (h|min)/);
  await expect(banner.getByRole("button", { name: "Leave demo" })).toBeVisible();

  // Populated dashboard: KPI cards with data, not the empty state.
  await expect(page.getByTestId("trader-dashboard")).toBeVisible();
  await expect(page.getByTestId("performance-kpis")).toBeVisible();
  await expect(page.getByTestId("performance-empty")).toHaveCount(0);
  await expectCalmPage(page, blocked);

  // Today's status strip: percent of equity, sample figures, labelled as sample data.
  await expect(page.getByTestId("dashboard-strip-pnl")).toContainText(/Today [−+]?\d+\.\d% · /);
  await expect(page.getByTestId("dashboard-strip-budget")).toContainText(/Daily budget used [\d.]+% of 5%/);
  await expect(page.getByTestId("dashboard-strip-source")).toHaveText("Sample data");

  // Nothing that reaches outside the sandbox is offered.
  await expect(page.getByText("Real money")).toHaveCount(0);
  await expect(page.getByRole("button", { name: /kill switch|pause/i })).toHaveCount(0);

  await page.goto("/journal");
  await expect(page.getByTestId("trades-screen")).toBeVisible();
  await expect(page.getByTestId("journal-trades-table")).toBeVisible();
  await expect(page.getByRole("button", { name: "Sync" })).toHaveCount(0);
  await expectCalmPage(page, blocked);

  await page.goto("/journal?tab=stats");
  await expect(page.getByTestId("trade-stats")).toBeVisible();
  await expectCalmPage(page, blocked);

  await page.goto("/agent");
  // The AI agent is off in the demo: a notice replaces the message box and upload.
  await expect(page.getByTestId("agent-guest-off-notice")).toContainText("AI agent: off in the demo");
  await expect(page.getByRole("button", { name: "Send" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /attach/i })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /voice|microphone/i })).toHaveCount(0);
  await expectCalmPage(page, blocked);

  await page.goto("/strategies");
  await expect(page.getByTestId("trader-strategies")).toBeVisible();
  await expect(page.getByTestId("strategy-family").first()).toBeVisible();
  await expectCalmPage(page, blocked);

  await page.goto("/autonomous");
  await expect(page.getByTestId("bot-readonly-note")).toBeVisible();
  // Trading limits: the same percent rows as the owner's page, with sample data.
  await expect(page.getByTestId("demo-limits-equity")).toContainText("Sample data");
  await expect(page.getByTestId("demo-limit-budget")).toContainText("5%");
  await expect(page.getByTestId("demo-limit-kill-progress")).toContainText(/% of \d+%/);
  // Price source: a labelled sample, on Binance after a sample switch to Bybit and back.
  await expect(page.getByTestId("price-source-simulation")).toBeVisible();
  await expect(page.getByTestId("price-source-now")).toHaveText("Binance");
  await expect(page.getByTestId("price-source-switches").locator("li")).toHaveCount(2);
  await expectCalmPage(page, blocked);

  await page.goto("/settings");
  await expect(page.getByTestId("settings-workspace")).toBeVisible();
  await expect(page.getByText(/two-step|two-factor/i)).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Exchange" })).toHaveCount(0);
  await expectCalmPage(page, blocked);

  // Leaving the demo signs out.
  await banner.getByRole("button", { name: "Leave demo" }).click();
  await expect(page).toHaveURL(/\/login/);
});

test("guest demo banner fits a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const blocked = trackBlockedCalls(page);
  await startDemo(page);
  await expect(page.getByRole("button", { name: "Leave demo" })).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  await expectCalmPage(page, blocked);
});

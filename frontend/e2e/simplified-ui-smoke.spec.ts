/** Browser coverage for five destinations, retained routes and durable source import. */
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";
import {
  installSharedE2ESession,
  paperModeActive,
} from "./helpers/shared-e2e-auth";
const SHOTS =
  process.env.SIMPLIFIED_UI_SHOTS ?? "/opt/cursor/artifacts/screenshots";
const API_URL = process.env.PLAYWRIGHT_API_URL ?? "http://localhost:8000";
const DESTINATIONS = [
  { route: "/", heading: "Dashboard", file: "dashboard", more: false, gear: false },
  { route: "/journal", heading: "Trades", file: "journal", more: false, gear: false },
  { route: "/strategies", heading: "Strategies", file: "strategies", more: false, gear: false },
  { route: "/autonomous", heading: "Autonomous Trading", link: "Bot", file: "autonomous", more: false, gear: false },
  { route: "/agent", heading: "Agent", file: "agent", more: true, gear: false },
  { route: "/settings", heading: "Account", link: "Settings", file: "settings", more: true, gear: true },
] as const;
const RETAINED = ["/knowledge", "/settings/exchange", "/settings/alerts", "/settings/watcher"];
async function noOverflow(page: Page) {
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth + 1,
    ),
  ).toBe(true);
}
test("desktop/mobile five destinations and preview→Send retains a source without execution", async ({
  page,
  request,
}) => {
  test.setTimeout(180_000);
  await page.addInitScript(() =>
    Object.defineProperty(window, "SpeechRecognition", {
      configurable: true,
      value: class {},
    }),
  );
  const accessToken = await installSharedE2ESession(page, request);
  for (const viewport of [
    { width: 1280, height: 900, label: "desktop" },
    { width: 390, height: 844, label: "mobile" },
  ]) {
    await page.setViewportSize(viewport);
    for (const destination of DESTINATIONS) {
      await page.goto(destination.route);
      await expect(
        page.getByRole("heading", {
          level: 1,
          name: destination.heading,
          exact: true,
        }),
      ).toBeVisible();
      await expect(paperModeActive(page)).toBeVisible();
      await expect(
        page.getByRole("button", { name: /place real order|execute live/i }),
      ).toHaveCount(0);
      await noOverflow(page);
      const nav =
        viewport.width >= 1024
          ? page.getByRole("navigation", { name: "Primary destinations" })
          : page.getByTestId("mobile-bottom-navigation");
      // Five sidebar pages (Settings is a gear below them); four phone tabs plus More.
      await expect(nav.getByRole("link")).toHaveCount(viewport.width >= 1024 ? 5 : 4);
      await page.screenshot({
        path: path.join(SHOTS, `${viewport.label}-${destination.file}.png`),
        fullPage: true,
        animations: "disabled",
      });
    }
    const nav =
      viewport.width >= 1024
        ? page.getByRole("navigation", { name: "Primary destinations" })
        : page.getByTestId("mobile-bottom-navigation");
    await page.evaluate(() => {
      const portal = document.querySelector("nextjs-portal");
      if (portal instanceof HTMLElement) portal.style.pointerEvents = "none";
    });
    for (const destination of DESTINATIONS) {
      const phoneMore = viewport.width < 1024 && destination.more;
      if (phoneMore) await nav.getByRole("button", { name: "More" }).click();
      const desktopGear = viewport.width >= 1024 && destination.gear;
      await (phoneMore
        ? page.getByRole("dialog", { name: "More" })
        : desktopGear
          ? page.getByTestId("desktop-sidebar")
          : nav)
        .getByRole("link", { name: "link" in destination ? destination.link : destination.heading, exact: true })
        .click();
      await expect(
        page.getByRole("heading", {
          level: 1,
          name: destination.heading,
          exact: true,
        }),
      ).toBeVisible();
    }
  }
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/agent");
  await expect(page.getByTestId("agent-workspace")).toBeVisible();
  const voice = page.getByRole("region", { name: "Voice conversation" });
  await expect(voice).toBeVisible();
  await expect(voice.getByRole("button", { name: "Record", exact: true })).toBeEnabled();
  const title = `Agent import smoke ${Date.now()}`;
  const text =
    "Reference guidance: wait for a confirmed setup. This is proposed guidance.";
  const imports: string[] = [];
  page.on("request", (r) => {
    if (
      r.method() === "POST" &&
      new URL(r.url()).pathname === "/knowledge/files/import"
    )
      imports.push(r.url());
  });
  const uploaded = page.waitForResponse(
    (r) =>
      new URL(r.url()).pathname === "/agent/attachments" &&
      r.request().method() === "POST",
  );
  await page.getByLabel("Attach files", { exact: true }).setInputFiles({
    name: `${title}.txt`,
    mimeType: "text/plain",
    buffer: Buffer.from(text),
  });
  expect((await uploaded).ok()).toBe(true);
  await expect(page.getByTestId("agent-pending-attachments")).toContainText(`${title}.txt`);
  const listDocuments = async () => {
    const response = await request.get(
      `${API_URL}/knowledge/documents?limit=100`,
      { headers: { Authorization: `Bearer ${accessToken}` } },
    );
    expect(response.ok()).toBe(true);
    return (await response.json()) as {
      items: { id: string; title: string }[];
    };
  };
  const turn = page.waitForResponse(
    (r) =>
      new URL(r.url()).pathname === "/agent/turns" &&
      r.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Send", exact: true }).click();
  const response = await turn;
  expect(response.ok()).toBe(true);
  expect(await response.json()).toMatchObject({
    authority_mutated: false,
    execution_attempted: false,
  });
  // Chat files are read in the conversation; nothing is saved to Knowledge on send.
  expect(imports).toHaveLength(0);
  expect((await listDocuments()).items.some((d) => d.title === title)).toBe(false);
  const attachments = page.getByTestId("agent-message-attachments").last();
  await expect(attachments).toContainText(`${title}.txt`);
  await attachments.getByRole("button", { name: "Save to Knowledge" }).click();
  await page.getByLabel("Knowledge title").fill(title);
  await page.getByRole("button", { name: "Preview", exact: true }).click();
  await expect(page.getByLabel("Extracted text", { exact: true })).toHaveValue(text);
  expect(imports).toHaveLength(0);
  await page.getByRole("button", { name: "Confirm and save" }).click();
  await expect(page.getByText("Saved to Knowledge.")).toBeVisible();
  expect(imports).toHaveLength(1);
  expect((await listDocuments()).items.some((d) => d.title === title)).toBe(true);
  for (const route of RETAINED) {
    await page.goto(route);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(paperModeActive(page)).toBeVisible();
    await noOverflow(page);
  }
});

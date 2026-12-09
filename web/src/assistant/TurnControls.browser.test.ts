import { expect as browserExpect } from "@playwright/test";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { createTestScreenshots } from "../../scripts/assistant-test-screenshots.mjs";
import type { TestScreenshots } from "../../scripts/assistant-test-screenshots.mjs";
import { buildControlsHarness, openControls } from "./turnControlsBrowser.testSupport";
import { controlRun, rejectedCitation } from "./turnControlsFixtures";

let screenshots: TestScreenshots;
beforeAll(async () => {
  screenshots = await createTestScreenshots("ontograph-turn-controls-");
  await buildControlsHarness();
}, 60000);
afterAll(async () => {
  await screenshots?.close();
}, 60000);
describe("turn controls", () => {
  it("requires explicit confirmation before stopping a personal investigation", async () => {
    const fixture = await openControls();
    try {
      const { page } = fixture;
      await page.getByRole("button", { name: "Cancel investigation", exact: true }).click({ timeout: 2000 });
      await browserExpect(page.getByText("Stop this investigation? Work so far is discarded.", { exact: true })).toBeVisible();
      await browserExpect(page.locator("#cancels")).toHaveText("0");
      await page.getByRole("button", { name: "Stop investigation", exact: true }).click();
      await browserExpect(page.locator("#cancels")).toHaveText("1");
    } finally { await fixture.close(); }
  }, 15000);
  it.each(["failed", "cancelled"] as const)("runs a %s turn again only through the explicit parent callback", async status => {
    const run = { ...controlRun, status, analytical_context: { runs: [{ summary_id: "summary-old", run_id: "published-old" }] } };
    const fixture = await openControls({ run });
    try {
      const { page, requests } = fixture;
      await browserExpect(page.locator("#resends")).toHaveText("[]");
      await page.getByRole("button", { name: "Run again", exact: true }).click({ timeout: 2000 });
      expect(JSON.parse(await page.locator("#resends").innerText())).toEqual([run]);
      await browserExpect(page.locator("#cancels")).toHaveText("0");
      expect(requests.every(path => ["/", "/test.js", "/test-styles"].includes(path))).toBe(true);
    } finally { await fixture.close(); }
  }, 15000);
  it("cancels evidence search immediately without an AI confirmation", async () => {
    const fixture = await openControls({ run: { ...controlRun, mode: "evidence_search" }, aiReady: false });
    try {
      await fixture.page.getByRole("button", { name: "Cancel investigation", exact: true }).click();
      await browserExpect(fixture.page.locator("#cancels")).toHaveText("1");
      await browserExpect(fixture.page.getByRole("group", { name: "Stop investigation confirmation" })).toHaveCount(0);
    } finally { await fixture.close(); }
  }, 15000);
  it("dismisses confirmation with Escape, restores focus, and never cancels from a shortcut", async () => {
    const fixture = await openControls();
    try {
      const { page } = fixture;
      const trigger = page.getByRole("button", { name: "Cancel investigation", exact: true });
      await trigger.click();
      await browserExpect(page.getByRole("button", { name: "Keep investigating" })).toBeFocused();
      await page.keyboard.press("Escape");
      await browserExpect(page.getByRole("group", { name: "Stop investigation confirmation" })).toHaveCount(0);
      await browserExpect(trigger).toBeFocused();
      await browserExpect(page.locator("#closed")).toHaveText("0");
      await page.keyboard.press("Escape"); await page.keyboard.press("Escape");
      await browserExpect(page.locator("#closed")).toHaveText("2");
      await browserExpect(page.locator("#cancels")).toHaveText("0");
    } finally { await fixture.close(); }
  }, 15000);
  it("prevents duplicate cancel requests and preserves exact callback error text", async () => {
    const fixture = await openControls({ hold: true, cancelError: rejectedCitation });
    try {
      const { page } = fixture;
      await page.getByRole("button", { name: "Cancel investigation", exact: true }).click();
      await page.getByRole("button", { name: "Stop investigation", exact: true }).click();
      const pending = page.getByRole("button", { name: "Cancelling…", exact: true });
      await browserExpect(pending).toBeDisabled(); await pending.dispatchEvent("click");
      await browserExpect(page.locator("#cancels")).toHaveText("1");
      await page.getByRole("button", { name: "Release callback" }).click();
      await browserExpect(page.getByRole("alert")).toHaveText(rejectedCitation);
      await browserExpect(page.getByRole("button", { name: "Cancel investigation", exact: true })).toBeEnabled();
    } finally { await fixture.close(); }
  }, 15000);
  it("locks Run again while pending and preserves its callback error without automatic retry", async () => {
    const fixture = await openControls({ run: { ...controlRun, status: "failed" }, hold: true, resendError: rejectedCitation });
    try {
      const { page } = fixture;
      await page.getByRole("button", { name: "Run again", exact: true }).click();
      const pending = page.getByRole("button", { name: "Running again…", exact: true });
      await browserExpect(pending).toBeDisabled(); await pending.dispatchEvent("click");
      expect(JSON.parse(await page.locator("#resends").innerText())).toHaveLength(1);
      await page.getByRole("button", { name: "Release callback" }).click();
      await browserExpect(page.getByRole("alert")).toHaveText(rejectedCitation);
      expect(JSON.parse(await page.locator("#resends").innerText())).toHaveLength(1);
    } finally { await fixture.close(); }
  }, 15000);
  it("discards old callback failures when switching runs or unmounting", async () => {
    const fixture = await openControls({ run: { ...controlRun, mode: "evidence_search" }, hold: true, cancelError: "Old run failed" });
    try {
      const { page } = fixture;
      await page.getByRole("button", { name: "Cancel investigation", exact: true }).click();
      await page.getByRole("button", { name: "Switch run" }).click();
      await page.getByRole("button", { name: "Release callback" }).click();
      await browserExpect(page.getByRole("alert")).toHaveCount(0);
      await page.getByRole("button", { name: "Cancel investigation", exact: true }).click();
      await page.getByRole("button", { name: "Toggle controls" }).click();
      await page.getByRole("button", { name: "Release callback" }).click();
      await page.getByRole("button", { name: "Toggle controls" }).click();
      await browserExpect(page.getByRole("alert")).toHaveCount(0);
      await browserExpect(page.locator("#cancels")).toHaveText("2");
    } finally { await fixture.close(); }
  }, 15000);
  it("ticks live elapsed time and replaces it with Not recorded on completion", async () => {
    const fixture = await openControls();
    try {
      const { page } = fixture;
      await browserExpect(page.getByRole("timer")).toHaveText("Elapsed: 1m 05s · Time budget: 5m 00s");
      await page.clock.runFor(2000);
      await browserExpect(page.getByRole("timer")).toHaveText("Elapsed: 1m 07s · Time budget: 5m 00s");
      await page.getByRole("button", { name: "Complete run" }).click();
      await page.clock.runFor(3000);
      await browserExpect(page.getByRole("timer")).toHaveText("Elapsed: Not recorded · Time budget: 5m 00s");
    } finally { await fixture.close(); }
  }, 15000);
  it("resets confirmation when access changes and never calls callbacks after revocation", async () => {
    const fixture = await openControls();
    try {
      const { page } = fixture;
      await page.getByRole("button", { name: "Cancel investigation", exact: true }).click();
      await page.getByRole("button", { name: "Toggle edit" }).click();
      await browserExpect(page.getByRole("group", { name: "Stop investigation confirmation" })).toHaveCount(0);
      await browserExpect(page.getByRole("button", { name: "Cancel investigation", exact: true })).toBeDisabled();
      await page.getByRole("button", { name: "Toggle edit" }).click();
      await browserExpect(page.getByRole("group", { name: "Stop investigation confirmation" })).toHaveCount(0);
      await browserExpect(page.locator("#cancels")).toHaveText("0");
    } finally { await fixture.close(); }
  }, 15000);
  it("renders bounded keyboard confirmation at the co-pilot pane's widths", async () => {
    // Given the confirmation open in a turn as wide as the pane's default and its 25% minimum at 1280 px (D2 desktop only).
    const fixture = await openControls();
    try {
      const { page } = fixture;
      await page.getByRole("button", { name: "Cancel investigation", exact: true }).click();
      // Then it fits each width without horizontal overflow.
      for (const width of [400, 320]) {
        await page.locator("#controls").evaluate((element, value) => { element.style.width = `${value}px`; }, width);
        expect(await page.locator("#controls").evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);
        await screenshots.capture(page.locator("#controls"), `confirm-${width}.png`);
      }
      await page.getByRole("button", { name: "Keep investigating", exact: true }).click();
      await browserExpect(page.locator("#cancels")).toHaveText("0");
    } finally { await fixture.close(); }
  }, 15000);
});

import {expect as browserExpect} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {dashboardState, insightsEntry, insightsLocation, insightsView, openInsights, publishedState, reopenInsights,
  runJson, viewProbe} from "./insightsTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(insightsEntry); }, 60000);

const reads = (gets: readonly string[], prefix: string) =>
  gets.filter(path => path === prefix || path.startsWith(`${prefix}/`) || path.startsWith(`${prefix}?`));

describe("the insights page", () => {
  it("shows Summaries by default and switches to Dashboards through the URL", async () => {
    // Given ana on /insights with a published summary and a dashboard.
    const {browser, page, errors, log} = await openInsights(code, "/insights", "ana", {state: dashboardState()});
    try {
      // Then the heading and the two tabs show, Summaries selected, and only summaries are read.
      await browserExpect(page.getByRole("heading", {level: 1, name: "Summaries & dashboards", exact: true})).toBeVisible();
      expect(await page.getByRole("tab").allTextContents()).toEqual(["Summaries", "Dashboards"]);
      await browserExpect(page.getByRole("tab", {name: "Summaries", exact: true})).toHaveAttribute("aria-selected", "true");
      expect(reads(log.gets, "/api/summaries").length).toBeGreaterThan(0);
      expect(reads(log.gets, "/api/dashboards")).toEqual([]);
      // When she opens Dashboards.
      await page.getByRole("tab", {name: "Dashboards", exact: true}).click();
      // Then the URL names the tab and the dashboards are read.
      await browserExpect.poll(() => insightsLocation(page)).toBe("/insights?tab=dashboards");
      await browserExpect(page.getByRole("tab", {name: "Dashboards", exact: true})).toHaveAttribute("aria-selected", "true");
      await browserExpect.poll(() => reads(log.gets, "/api/dashboards").length).toBeGreaterThan(0);
      // When the page is reloaded.
      const summariesBefore = reads(log.gets, "/api/summaries").length;
      await reopenInsights(page, "/insights?tab=dashboards", "ana", log);
      // Then Dashboards is still selected and the summaries list is not read again.
      await browserExpect(page.getByRole("tab", {name: "Dashboards", exact: true})).toHaveAttribute("aria-selected", "true");
      expect(reads(log.gets, "/api/summaries")).toHaveLength(summariesBefore);
      // When she goes back to Summaries.
      await page.getByRole("tab", {name: "Summaries", exact: true}).click();
      await browserExpect.poll(() => insightsLocation(page)).toBe("/insights");
      await browserExpect(page.getByRole("tab", {name: "Summaries", exact: true})).toHaveAttribute("aria-selected", "true");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("registers the insights view with the tab and the focused item", async () => {
    // Given ana on /insights with a published summary and a dashboard.
    const {browser, page, errors, log} = await openInsights(code, "/insights", "ana", {state: dashboardState()});
    try {
      // Then the plain page registers the Summaries view without a focus.
      await browserExpect.poll(() => viewProbe(page), {timeout: 3000})
        .toEqual(insightsView("/insights", "Summaries & dashboards · Summaries", null));
      const linked: readonly (readonly [string, string, string | null])[] = [
        ["/insights?tab=summaries&summary=balances", "Summaries & dashboards · Summaries", "balances"],
        ["/insights?tab=summaries&summary=balances&run=run-1", "Summaries & dashboards · Summaries", "run-1"],
        ["/insights?tab=dashboards", "Summaries & dashboards · Dashboards", null],
        ["/insights?tab=dashboards&dashboard=dashboard-1", "Summaries & dashboards · Dashboards", "dashboard-1"],
      ];
      for (const [route, title, focus] of linked) {
        // When each deep link is opened.
        await reopenInsights(page, route, "ana", log);
        // Then the view names the tab and the focused item, and no objects.
        await browserExpect.poll(() => viewProbe(page), {timeout: 3000}).toEqual(insightsView(route, title, focus));
      }
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("focuses a deep-linked run after its summary loads", async () => {
    // Given a summary with a newer and an older published run.
    const state = {...publishedState(), runs: {balances: [runJson("published", {id: "run-2", request_id:
      "00000000-0000-4000-8000-000000000021", created_at: "2026-11-25T08:00:00+00:00"}), runJson("published")]}};
    // When ana opens a link to the older run.
    const {browser, page, errors} = await openInsights(code, "/insights?summary=balances&run=run-1", "ana", {state});
    try {
      // Then the older run's article has the focus once the summary has loaded.
      await browserExpect(page.getByRole("article", {name: "Summary run run-1", exact: true})).toBeVisible();
      await browserExpect.poll(() => page.evaluate(() => document.activeElement?.id ?? "")).toBe("summary-run-run-1");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

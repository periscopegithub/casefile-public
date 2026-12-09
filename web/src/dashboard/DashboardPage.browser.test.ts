import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it, vi} from "vitest";
import {bundle, openPage} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";
import {screenLocation, screenPath, screensApi, screensEntry, screenView} from "./screensTestSupport";
import type {ScreenWho} from "./screensTestSupport";

const {readFileSync} = await vi.importActual<{readonly readFileSync: (path: string, encoding: "utf8") => string}>(
  "node:fs");

let code: Bundle;
beforeAll(async () => { code = await bundle(screensEntry); }, 60000);

async function openDashboard(api = screensApi(), who: ScreenWho = "ana") {
  const opened = await openPage(code, api.reply, {path: screenPath("/", who), width: 1280, height: 800,
    colorScheme: "dark"});
  return {...opened, log: api.log};
}

const h1 = (page: Page, name: string) => page.getByRole("heading", {level: 1, name, exact: true});
const card = (page: Page, kind: string) => page.locator(`[data-kpi="${kind}"]`);
const count = (paths: readonly string[], path: string) => paths.filter(item => item === path).length;

// The browser's own serialisation of a CSS colour, so the test does not guess how alpha is rounded.
async function cssColor(page: Page, color: string): Promise<string> {
  return page.evaluate(value => {
    const probe = document.createElement("span");
    probe.style.color = value;
    document.body.append(probe);
    const computed = getComputedStyle(probe).color;
    probe.remove();
    return computed;
  }, color);
}

describe("the dashboard", () => {
  it("shows a KPI card per type with its tinted icon, count and uppercase label, then the Links card", async () => {
    // Given ana on the dashboard.
    const {browser, page, errors} = await openDashboard();
    try {
      // Then one card per type comes in the server's order, then Links and Awaiting my approval.
      await browserExpect(page.locator("[data-kpi]")).toHaveCount(8);
      const kinds = await page.locator("[data-kpi]").evaluateAll(cards =>
        cards.map(item => item.getAttribute("data-kpi")));
      expect(kinds).toEqual(["person", "organization", "meeting", "phone", "text", "vessel", "links", "awaiting"]);
      // And the Person card links to the Person list with its count and uppercase label.
      const person = card(page, "person");
      await browserExpect(person).toHaveAttribute("aria-label", "12 Person");
      await browserExpect(person).toHaveAttribute("href", "/entities?type=person");
      await browserExpect(person.getByText("12", {exact: true})).toBeVisible();
      const label = person.getByText("Person", {exact: true});
      await browserExpect(label).toHaveCSS("text-transform", "uppercase");
      // And its icon square is tinted with the type colour, the icon drawn in it.
      const square = person.locator(".h-10.w-10");
      await browserExpect(square).toHaveCSS("background-color", await cssColor(page, "#3b82f61a"));
      await browserExpect(square.locator("svg")).toHaveCSS("color", await cssColor(page, "#3b82f6"));
      // And a type with no records still has its card.
      await browserExpect(card(page, "meeting")).toHaveAttribute("aria-label", "0 Meeting");
      // And a type the presentation does not list falls back to grey.
      await browserExpect(card(page, "vessel").locator(".h-10.w-10 svg")).toHaveCSS("color",
        await cssColor(page, "#6b7280"));
      // And the Links card counts the links and opens the graph.
      await browserExpect(card(page, "links")).toHaveAttribute("aria-label", "42 Links");
      await browserExpect(card(page, "links")).toHaveAttribute("href", "/graph");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("links the Awaiting my approval card to the awaiting tab with its count", async () => {
    // Given ana on the dashboard.
    const {browser, page, errors} = await openDashboard();
    try {
      const awaiting = card(page, "awaiting");
      // Then the card counts the proposals she may approve and links to the awaiting tab.
      await browserExpect(awaiting).toHaveAttribute("aria-label", "2 Awaiting my approval");
      await browserExpect(awaiting).toHaveAttribute("href", "/review?tab=awaiting");
      // When she clicks it.
      await awaiting.click();
      // Then Review opens on that tab.
      await browserExpect(h1(page, "Review")).toBeVisible();
      expect(await screenLocation(page)).toBe("/review?tab=awaiting");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("asks for the KPIs once and offers Retry after a failure", async () => {
    // Given a server that is busy for the first KPI request.
    let calls = 0;
    const api = screensApi({kpis: (): Reply => calls++ === 0 ? {status: 503, json: {detail: "Busy"}}
      : {json: {types: [{type_id: "person", label: "Person", count: 12}], links: 42, awaiting_my_approval: 2}}});
    const {browser, page, errors, log} = await openDashboard(api);
    try {
      // Then the dashboard says so.
      await browserExpect(page.getByRole("alert").filter({hasText: "Busy"})).toBeVisible();
      await browserExpect(page.locator("[data-kpi]")).toHaveCount(0);
      // When ana clicks Retry.
      await page.getByRole("button", {name: "Retry", exact: true}).click();
      // Then the KPIs are asked for again and the cards show.
      await browserExpect(card(page, "person")).toHaveAttribute("aria-label", "12 Person");
      expect(count(log.paths, "/api/dashboard/kpis")).toBe(2);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("downloads the brief as ontograph-brief.md", async () => {
    // Given a brief that downloads once and then fails.
    let calls = 0;
    const api = screensApi({brief: (): Reply => calls++ === 0
      ? {body: "# Ontograph brief\n\nSynthetic data only.\n", contentType: "text/markdown"}
      : {status: 500, json: {detail: "Brief failed"}}});
    const {browser, page, errors, log} = await openDashboard(api);
    try {
      const button = page.getByRole("button", {name: "Download brief", exact: true});
      // When ana clicks Download brief.
      const [download] = await Promise.all([page.waitForEvent("download"), button.click()]);
      // Then the brief is saved as Markdown.
      expect(download.suggestedFilename()).toBe("ontograph-brief.md");
      const file = await download.path();
      expect(readFileSync(file, "utf8").startsWith("# Ontograph brief")).toBe(true);
      expect(count(log.paths, "/api/brief")).toBe(1);
      // When the next download fails.
      await button.click();
      // Then the server's sentence shows.
      await browserExpect(page.getByRole("alert").filter({hasText: "Brief failed"})).toBeVisible();
      expect(count(log.paths, "/api/brief")).toBe(2);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("registers the dashboard view", async () => {
    // Given ana on the dashboard.
    const {browser, page, errors} = await openDashboard();
    try {
      // Then the co-pilot context names the dashboard.
      await browserExpect.poll(() => screenView(page), {timeout: 2000}).toEqual({view: "dashboard", title: "Dashboard",
        route: "/", type_id: null, query: "", sort: null, order: null, page: 1, object_ids: [], focus_id: null,
        selection_ids: [], graph: null});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, openPage} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";
import {appEntry, settle, shellApi, signIn, tokens} from "./shellTestSupport";
import type {Who} from "./shellTestSupport";

const pages = ["Dashboard", "Entities", "Graph", "Review", "Sources", "Data", "Summaries & dashboards", "Hypotheses",
  "Automation", "Schema"];
const adminPages = ["Org chart", "Users", "Organisation AI"];

let code: Bundle;
beforeAll(async () => { code = await bundle(appEntry); }, 60000);

async function open(who: Who, overrides?: (path: string) => Reply | undefined) {
  const searchedAt: number[] = [];
  const api = shellApi({overrides: path => {
    if (path === "/api/entities/search") searchedAt.push(Date.now());
    return overrides?.(path);
  }});
  const opened = await openPage(code, api.reply);
  await signIn(opened.page, tokens[who]);
  await browserExpect(opened.page.getByRole("navigation", {name: "Main navigation"})).toBeVisible();
  return {...opened, log: api.log, searchedAt};
}

const palette = (page: Page) => page.getByRole("dialog", {name: "Search Ontograph"});
const input = (page: Page) => palette(page).getByRole("combobox");
const pageOptions = (page: Page) => palette(page).locator('[cmdk-item][data-value^="page:"]');
const pageNames = (page: Page) => pageOptions(page).evaluateAll(items => items.map(item => item.textContent?.trim() ?? ""));
const entityDetailReply = (path: string): Reply | undefined => {
  if (path === "/api/objects/tan-wei-ming") return {json: {object: {id: "tan-wei-ming", type_id: "person",
    name: "Entity 360", version: 1, properties: {}}, definition: {id: "person", label: "Person", properties: []},
    assertions: [], source_labels: {}}};
  if (path === "/api/objects/tan-wei-ming/timeline") return {json: {items: [], truncated: false}};
  return undefined;
};

describe("the command palette", () => {
  it("opens with Control+K and Meta+K and from the search trigger", async () => {
    // Given cara signed in.
    const {browser, page, errors} = await open("cara");
    try {
      // When Control+K is pressed twice.
      await page.keyboard.press("Control+k");
      // Then the palette opens and closes.
      await browserExpect(palette(page)).toBeVisible();
      await browserExpect(input(page)).toHaveAttribute("placeholder", "Search entities and pages");
      await page.keyboard.press("Control+k");
      await browserExpect(palette(page)).toHaveCount(0);
      // When Meta+K is pressed, then Escape.
      await page.keyboard.press("Meta+k");
      await browserExpect(palette(page)).toBeVisible();
      await page.keyboard.press("Escape");
      await browserExpect(palette(page)).toHaveCount(0);
      // Then the header trigger shows the platform's shortcut and opens the palette too.
      const mac = await page.evaluate(() => /Mac|iPhone|iPad/.test(navigator.platform) || /Mac|iPhone|iPad/.test(navigator.userAgent));
      const trigger = page.getByRole("button", {name: "Search entities and pages"});
      await browserExpect(trigger).toContainText("Search…");
      await browserExpect(trigger.locator("kbd")).toHaveText(mac ? "⌘K" : "Ctrl K");
      await trigger.click();
      await browserExpect(palette(page)).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("waits 300 ms after the last keystroke, sends one trimmed query and lists results grouped by type", async () => {
    // Given cara signed in with the palette open.
    const {browser, page, errors, log, searchedAt} = await open("cara");
    try {
      await page.keyboard.press("Control+k");
      await browserExpect(input(page)).toBeFocused();
      // Then the blank query sends nothing.
      await settle(page, 500);
      expect(log.searches).toEqual([]);
      // When "t", "ta" and " tan " are typed in quick succession.
      await input(page).fill("t");
      await input(page).fill("ta");
      const lastKey = Date.now();
      await input(page).fill(" tan ");
      // Then one trimmed request goes out at least 300 ms after the last keystroke.
      await browserExpect(palette(page).getByRole("option", {name: /Tan Wei Ming/})).toBeVisible();
      await settle(page, 700);
      expect(log.searches).toEqual(["tan"]);
      expect((searchedAt[0] ?? 0) - lastKey).toBeGreaterThanOrEqual(300);
      // And the results are grouped by type in response order, People before Organizations.
      const text = await palette(page).evaluate(element => element.textContent ?? "");
      const order = ["People", "Tan Wei Ming", "Tan Mei Ling", "Organizations", "Tan Holdings"].map(word => text.indexOf(word));
      expect(order.every(index => index >= 0)).toBe(true);
      expect([...order].sort((a, b) => a - b)).toEqual(order);
      // When the query is cleared to blank.
      await input(page).fill("   ");
      await settle(page, 600);
      // Then no further request goes out and the results are gone.
      expect(log.searches).toEqual(["tan"]);
      await browserExpect(palette(page).getByRole("option", {name: /Tan Wei Ming/})).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("navigates to the selected entity on Enter and closes", async () => {
    // Given cara's palette listing the "tan" results.
    const {browser, page, errors} = await open("cara", entityDetailReply);
    try {
      await page.keyboard.press("Control+k");
      await input(page).fill("tan");
      await browserExpect(palette(page).getByRole("option", {name: /Tan Wei Ming/})).toBeVisible();
      await browserExpect(palette(page).getByRole("option", {name: /Tan Wei Ming/})).toHaveAttribute("aria-selected", "true");
      // When Enter is pressed.
      await page.keyboard.press("Enter");
      // Then the first entity's page opens and the palette closes.
      await browserExpect(page.getByRole("heading", {level: 1, name: "Entity 360"})).toBeVisible();
      expect(new URL(page.url()).pathname).toBe("/entities/person/tan-wei-ming");
      await browserExpect(palette(page)).toHaveCount(0);
      // When the palette opens again.
      await page.keyboard.press("Control+k");
      // Then its input is empty.
      await browserExpect(input(page)).toHaveValue("");
      await browserExpect(palette(page).getByRole("option", {name: /Tan Wei Ming/})).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("lists page links, filters them by the query and navigates on Enter", async () => {
    // Given cara's palette with an empty query.
    const cara = await open("cara");
    try {
      await cara.page.keyboard.press("Control+k");
      // Then it lists the Team pages and no admin page.
      await browserExpect(palette(cara.page).getByText("Pages", {exact: true})).toBeVisible();
      await browserExpect.poll(() => pageNames(cara.page)).toEqual(pages);
      // When "grap" is typed.
      await input(cara.page).fill("grap");
      await browserExpect.poll(() => cara.log.searches).toEqual(["grap"]);
      await browserExpect(palette(cara.page).getByRole("status")).toHaveCount(0);
      // Then Graph is the only page left, and Enter opens it.
      await browserExpect.poll(() => pageNames(cara.page)).toEqual(["Graph"]);
      await cara.page.keyboard.press("Enter");
      await browserExpect(cara.page.getByRole("heading", {level: 1, name: "Graph"})).toBeVisible();
      expect(new URL(cara.page.url()).pathname).toBe("/graph");
      await browserExpect(palette(cara.page)).toHaveCount(0);
      expect(cara.errors).toEqual([]);
    } finally { await cara.browser.close(); }
    // Given the local developer, a system admin and AI admin.
    const developer = await open("localDeveloper");
    try {
      await developer.page.keyboard.press("Control+k");
      // Then the admin and AI pages are listed after the Team pages.
      await browserExpect.poll(() => pageNames(developer.page)).toEqual([...pages, ...adminPages]);
      expect(developer.errors).toEqual([]);
    } finally { await developer.browser.close(); }
  }, 60000);

  it("never lists a result whose type the presentation does not list", async () => {
    // Given a search that also answers a hit of a type the presentation leaves out.
    const {browser, page, errors} = await open("cara", path => path === "/api/entities/search"
      ? {json: {items: [{id: "tan-wei-ming", type_id: "person", name: "Tan Wei Ming"},
        {id: "hidden-hit", type_id: "secret_type", name: "Hidden type hit"}]}} : undefined);
    try {
      await page.keyboard.press("Control+k");
      // When cara searches for "tan".
      await input(page).fill("tan");
      // Then only the listed type's hit appears.
      await browserExpect(palette(page).getByRole("option", {name: /Tan Wei Ming/})).toBeVisible();
      await browserExpect(palette(page).getByText(/Hidden type hit|secret_type/)).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows No results. and the error sentence", async () => {
    // Given cara's palette, where only "tan" has results.
    const {browser, page, errors} = await open("cara");
    try {
      await page.keyboard.press("Control+k");
      // When nothing matches "zzz".
      await input(page).fill("zzz");
      // Then the palette says so.
      await browserExpect(palette(page).getByText("No results.", {exact: true})).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
    // Given cara's palette, where every search times out on the server.
    const slow = await open("cara", path => path === "/api/entities/search"
      ? {status: 503, json: {detail: "Query took too long; narrow the search"}} : undefined);
    try {
      await slow.page.keyboard.press("Control+k");
      // When the search fails.
      await input(slow.page).fill("slow");
      // Then the server's sentence is shown as an alert.
      await browserExpect(palette(slow.page).getByRole("alert")).toHaveText("Query took too long; narrow the search");
      expect(slow.log.sessions).toHaveLength(1);
      expect(slow.errors).toEqual([]);
    } finally { await slow.browser.close(); }
  }, 60000);
});

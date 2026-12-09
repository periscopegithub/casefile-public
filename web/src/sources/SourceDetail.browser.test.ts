import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it, vi} from "vitest";
import {bundle, openPage, origin} from "../test/browserBuild";
import type {Bundle, Sent} from "../test/browserBuild";
import {screenPath, screensApi, screensEntry, screenView, SURVEILLANCE} from "../dashboard/screensTestSupport";

const {readFileSync} = await vi.importActual<{readonly readFileSync: (path: string, encoding: "utf8") => string}>(
  "node:fs");

let code: Bundle;
beforeAll(async () => { code = await bundle(screensEntry); }, 60000);

type Options = NonNullable<Parameters<typeof screensApi>[0]>;

async function openDocument(path: string, options: Options = {}) {
  const api = screensApi(options);
  const opened = await openPage(code, api.reply, {path: screenPath(path, "cara"), width: 1280, height: 800,
    colorScheme: "dark"});
  return {...opened, log: api.log};
}

const SEED_SENTENCE = "The whole export: readable only with every seed source.";
const h1 = (page: Page, name: string) => page.getByRole("heading", {level: 1, name, exact: true});
const details = (page: Page) => page.locator('dl[aria-label="Document details"]');
const term = (page: Page, name: string) => details(page).locator(`dt:text-is("${name}") + dd`);
const dialog = (page: Page) => page.getByRole("dialog", {name: "Propose a change"});
const propose = (page: Page) => page.getByRole("button", {name: "Propose new entity from this source", exact: true});
const proposalPosts = (sent: readonly Sent[]) =>
  sent.filter(item => item.method === "POST" && item.path === "/api/proposals");
const count = (paths: readonly string[], path: string) => paths.filter(item => item === path).length;

async function selectInText(page: Page, passage: string): Promise<void> {
  await page.evaluate(text => {
    const pre = document.querySelector('pre[aria-label="Document text"]');
    const node = pre?.firstChild;
    const start = node?.textContent?.indexOf(text) ?? -1;
    if (!node || start < 0) throw new Error("Passage not in the document text");
    const range = document.createRange();
    range.setStart(node, start);
    range.setEnd(node, start + text.length);
    const selection = window.getSelection();
    selection?.removeAllRanges();
    selection?.addRange(range);
  }, passage);
}

describe("the source document", () => {
  it("shows the content, metadata, source label and Download", async () => {
    // Given cara opening the surveillance log.
    const {browser, page, errors, log} = await openDocument("/sources/JD-TEXT-t1");
    try {
      // Then the breadcrumb leads back to Sources and the title heads the page.
      await browserExpect(h1(page, "Surveillance log 12")).toBeVisible();
      const crumbs = page.getByRole("navigation", {name: "Breadcrumb"});
      await browserExpect(crumbs.getByRole("link", {name: "Sources", exact: true})).toHaveAttribute("href", "/sources");
      await browserExpect(crumbs.locator('[aria-current="page"]')).toHaveText("Surveillance log 12");
      // And the details name the source, date, kind, locator, version and hash.
      await browserExpect(term(page, "Source")).toContainText("CNB Surveillance");
      await browserExpect(term(page, "Date")).not.toBeEmpty();
      await browserExpect(term(page, "Kind")).toHaveText("Text");
      await browserExpect(term(page, "Locator")).toHaveText("lines 1-1");
      await browserExpect(term(page, "Version")).toHaveText("1");
      await browserExpect(term(page, "SHA-256")).toHaveText("a".repeat(64));
      // And the text shows in full.
      await browserExpect(page.locator('pre[aria-label="Document text"]')).toHaveText(SURVEILLANCE);
      // When she downloads it.
      const [download] = await Promise.all([page.waitForEvent("download"),
        page.getByRole("button", {name: "Download", exact: true}).click()]);
      // Then the original is saved under its id.
      expect(download.suggestedFilename()).toBe("JD-TEXT-t1.txt");
      expect(readFileSync(await download.path(), "utf8")).toBe(SURVEILLANCE);
      expect(count(log.paths, "/api/evidence/JD-TEXT-t1/download")).toBe(1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("says that the Ontograph seed export is readable only with every seed source", async () => {
    // Given cara opening the seed export.
    const {browser, page, errors} = await openDocument("/sources/JD-SNAPSHOT");
    try {
      // Then its source says it is readable only with every seed source.
      await browserExpect(term(page, "Source")).toContainText("Ontograph seed");
      await browserExpect(details(page).getByText(SEED_SENTENCE, {exact: true})).toBeVisible();
      // When she opens another document.
      await page.goto(`${origin}${screenPath("/sources/JD-TEXT-t1", "cara")}`);
      // Then no such sentence shows.
      await browserExpect(h1(page, "Surveillance log 12")).toBeVisible();
      await browserExpect(page.getByText(SEED_SENTENCE)).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows Evidence not found from Download without a hint", async () => {
    // Given a document whose original the server can't find.
    const {browser, page, errors} = await openDocument("/sources/JD-TEXT-t1",
      {download: () => ({status: 404, json: {detail: "Evidence not found"}})});
    try {
      await browserExpect(h1(page, "Surveillance log 12")).toBeVisible();
      // When she downloads it.
      await page.getByRole("button", {name: "Download", exact: true}).click();
      // Then the server's sentence shows, and nothing more.
      await browserExpect(page.getByRole("alert")).toHaveText("Evidence not found");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows Not found for a hidden or unknown document", async () => {
    // Given an id the server does not show cara.
    const {browser, page, errors} = await openDocument("/sources/zz");
    try {
      // Then the page says Not found and offers no download.
      await browserExpect(h1(page, "Not found")).toBeVisible();
      await browserExpect(page.getByRole("link", {name: "Go to the dashboard"})).toHaveAttribute("href", "/");
      await browserExpect(page.getByRole("button", {name: "Download", exact: true})).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("proposes a new entity from this source with the document and the selected passage", async () => {
    // Given cara on the surveillance log with a passage selected.
    const {browser, page, errors, sent} = await openDocument("/sources/JD-TEXT-t1");
    try {
      await browserExpect(page.locator('pre[aria-label="Document text"]')).toHaveText(SURVEILLANCE);
      await selectInText(page, "seen using +65 8777 8888");
      // When she proposes a new entity from it.
      await propose(page).click();
      // Then the dialog proposes an object citing this document and quoting the passage.
      await browserExpect(dialog(page).getByLabel("Action", {exact: true})).toHaveValue("create_object");
      await browserExpect(dialog(page).getByText("Document: Surveillance log 12 (CNB Surveillance)")).toBeVisible();
      await browserExpect(dialog(page).getByLabel("Quote", {exact: true})).toHaveValue("seen using +65 8777 8888");
      // When she cancels, clears the selection and proposes again.
      await dialog(page).getByRole("button", {name: "Cancel", exact: true}).click();
      await browserExpect(dialog(page)).toHaveCount(0);
      await page.evaluate(() => window.getSelection()?.removeAllRanges());
      await propose(page).click();
      // Then the document is cited without a quote.
      await browserExpect(dialog(page).getByText("Document: Surveillance log 12 (CNB Surveillance)")).toBeVisible();
      await browserExpect(dialog(page).getByLabel("Quote", {exact: true})).toHaveValue("");
      // And nothing was proposed.
      expect(proposalPosts(sent)).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("registers the sources.detail view with the evidence id and its entities", async () => {
    // Given cara on the surveillance log.
    const {browser, page, errors} = await openDocument("/sources/JD-TEXT-t1");
    try {
      // Then the view names the document, focuses it and lists its entities.
      await browserExpect.poll(() => screenView(page), {timeout: 2000}).toEqual({view: "sources.detail",
        title: "Surveillance log 12", route: "/sources/JD-TEXT-t1", type_id: null, query: "", sort: null, order: null,
        page: 1, object_ids: ["p01", "ph1"], focus_id: "JD-TEXT-t1", selection_ids: [], graph: null});
      // When she opens a document she can't read.
      await page.goto(`${origin}${screenPath("/sources/zz", "cara")}`);
      // Then the view says Not found and focuses nothing.
      await browserExpect.poll(async () => {
        const view = await screenView(page) as {title: string; focus_id: string | null} | null;
        return view && [view.title, view.focus_id];
      }, {timeout: 2000}).toEqual(["Not found", null]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

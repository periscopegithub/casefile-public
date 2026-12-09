import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, openPage} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";
import {screenLocation, screenPath, screensApi, screensEntry, screenView,
  sourceItems} from "../dashboard/screensTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(screensEntry); }, 60000);

type Options = NonNullable<Parameters<typeof screensApi>[0]>;

async function openSources(path: string, options: Options = {}) {
  const api = screensApi(options);
  const opened = await openPage(code, api.reply, {path: screenPath(path, "cara"), width: 1280, height: 800,
    colorScheme: "dark"});
  return {...opened, log: api.log};
}

const table = (page: Page) => page.getByRole("table", {name: "Source documents"});
const bodyRows = (page: Page) => table(page).locator("tbody tr");
const params = (search: string | undefined) => Object.fromEntries(new URLSearchParams(search ?? ""));

function pagedSources(params: URLSearchParams): Reply {
  if (params.get("q") === "Geylang") return {json: {items: [], total: 0, page: 1, per_page: 25}};
  const page = Number(params.get("page") ?? "1"), perPage = Number(params.get("per_page") ?? "25");
  return {json: {items: sourceItems(30).slice((page - 1) * perPage, page * perPage), total: 30, page,
    per_page: perPage}};
}

describe("the sources list", () => {
  it("lists readable documents with title, kind, date and source, and pages them", async () => {
    // Given cara on Sources.
    const {browser, page, errors, log} = await openSources("/sources");
    try {
      // Then the first page of 25 is read without a query.
      await browserExpect(bodyRows(page)).toHaveCount(25);
      expect(params(log.sources[0])).toEqual({page: "1", per_page: "25"});
      // And the table shows title, kind, date and source.
      await browserExpect(table(page).getByRole("columnheader")).toHaveText(["Title", "Kind", "Date", "Source"]);
      const cells = bodyRows(page).first().getByRole("cell");
      await browserExpect(cells).toHaveText(["S01 field report", "Text", "2026-10-30", "SPF"]);
      await browserExpect(cells.first().getByRole("link", {name: "S01 field report", exact: true}))
        .toHaveAttribute("href", "/sources/S01");
      // And the footer counts the pages and the documents.
      await browserExpect(page.getByText("Page 1 of 2 · 30 documents", {exact: true})).toBeVisible();
      await browserExpect(page.getByRole("button", {name: "Previous page", exact: true})).toBeDisabled();
      // When she opens the next page.
      await page.getByRole("button", {name: "Next page", exact: true}).click();
      // Then the URL names page 2 and its five documents show.
      await browserExpect.poll(() => screenLocation(page)).toBe("/sources?page=2");
      await browserExpect(bodyRows(page)).toHaveCount(5);
      expect(params(log.sources.at(-1))).toEqual({page: "2", per_page: "25"});
      await browserExpect(page.getByRole("button", {name: "Next page", exact: true})).toBeDisabled();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("searches titles and text 300 ms after the last keystroke and starts again at page 1", async () => {
    // Given cara on page 2, and a server that records when each search arrives.
    const arrivals: {readonly at: number; readonly params: Record<string, string>}[] = [];
    const sources = (search: URLSearchParams): Reply => {
      arrivals.push({at: Date.now(), params: Object.fromEntries(search)});
      return pagedSources(search);
    };
    const {browser, page, errors} = await openSources("/sources?page=2", {sources});
    try {
      await browserExpect(bodyRows(page)).toHaveCount(5);
      const before = arrivals.length;
      // When she types Geylang.
      const box = page.getByLabel("Search documents", {exact: true});
      await box.pressSequentially("Geylan", {delay: 50});
      await box.press("g");
      const typed = Date.now();
      // Then one search is sent, at least 300 ms after the last key, from page 1.
      await browserExpect(page.getByText("No documents match “Geylang”.", {exact: true})).toBeVisible();
      await new Promise(resolve => setTimeout(resolve, 500));
      const searches = arrivals.slice(before);
      expect(searches.map(item => item.params)).toEqual([{q: "Geylang", page: "1", per_page: "25"}]);
      expect(searches[0]?.at ?? 0).toBeGreaterThanOrEqual(typed + 290);
      expect(await screenLocation(page)).toBe("/sources?q=Geylang");
      // When she clears the box.
      await box.fill("");
      // Then the list is read without a query.
      await browserExpect.poll(() => arrivals.at(-1)?.params).toEqual({page: "1", per_page: "25"});
      await browserExpect(bodyRows(page)).toHaveCount(25);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("registers the sources view with the query and page", async () => {
    // Given cara on page 2 of a geylang search.
    const {browser, page, errors} = await openSources("/sources?q=geylang&page=2", {sources: pagedSources});
    try {
      // Then the view carries the query and the page.
      await browserExpect.poll(() => screenView(page), {timeout: 2000}).toEqual({view: "sources", title: "Sources",
        route: "/sources?q=geylang&page=2", type_id: null, query: "geylang", sort: null, order: null, page: 2,
        object_ids: [], focus_id: null, selection_ids: [], graph: null});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, origin} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";
import {
  cellUnder, currentLocation, currentView, entitiesApi, entitiesEntry, firstDataCell, hold, openedWindows, openEntities,
  pageOf, params, personPage, rowIds, rows, stubWindowOpen,
} from "./entitiesTestSupport";
import type {QueryBody} from "./entitiesTestSupport";

const ACCEPTANCE = "/entities?type=person&q=tan&sort=nationality&order=desc&page=2";
const LOAD_FAILED = "Unable to load entities. Check your connection and reload the page.";

let code: Bundle;
beforeAll(async () => { code = await bundle(entitiesEntry); }, 60000);

const toolbar = (page: Page) => page.getByRole("toolbar", {name: /^Entity comparison actions/});
const checkbox = (page: Page, name: string) => page.getByRole("checkbox", {name: `Select ${name} for comparison`});
const pageUrl = (page: Page) => { const url = new URL(page.url()); return url.pathname + url.search; };
const lastBody = (log: {queries: {body: QueryBody}[]}) => log.queries.at(-1)?.body;
const nameOf = (n: number) => n === 1 ? "Tan Wei Ming" : `Person ${String(n).padStart(2, "0")}`;

async function tableReady(page: Page, count: number) {
  await browserExpect(rows(page)).toHaveCount(count);
}

describe("the entities explorer", () => {
  it("round-trips ?type=person&q=tan&sort=nationality&order=desc&page=2", async () => {
    // Given the acceptance URL.
    const {browser, page, errors, log} = await openEntities(code, ACCEPTANCE);
    try {
      // Then the table shows page 2 of the descending nationality sort.
      await tableReady(page, 15);
      expect(log.queries[0]?.body).toEqual({type_id: "person", q: "tan", sort: "nationality", order: "desc", page: 2,
        per_page: 25});
      expect(log.queries.every(query => JSON.stringify(query.body) === JSON.stringify(log.queries[0]?.body))).toBe(true);
      expect((await rowIds(page))[0]).toBe("p15");
      // And the URL is unchanged and every control shows the state.
      expect(await currentLocation(page)).toBe(ACCEPTANCE);
      expect(pageUrl(page)).toBe(ACCEPTANCE);
      await browserExpect(page.getByRole("searchbox", {name: "Search People"})).toHaveValue("tan");
      const nationality = page.getByRole("columnheader", {name: "Nationality"});
      await browserExpect(nationality).toHaveAttribute("aria-sort", "descending");
      await browserExpect(nationality.locator('[data-testid="sort-icon-desc"]')).toHaveCount(1);
      await browserExpect(page.getByText("Showing 26-40 of 40")).toBeVisible();
      await browserExpect(page.getByText("Page 2 of 2")).toBeVisible();
      // And an absent cell is empty while a present one shows its value.
      await browserExpect(await cellUnder(page, "p15", "Date of Birth")).toHaveText("");
      await browserExpect(await cellUnder(page, "p01", "Date of Birth")).toHaveText("1980-04-12");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("toggles the sort on a header click and resets the page", async () => {
    // Given page 2 of the ascending nationality sort.
    const {browser, page, errors, log} = await openEntities(code, "/entities?type=person&sort=nationality&order=asc&page=2");
    try {
      await tableReady(page, 15);
      // When the Nationality header is clicked.
      await page.getByRole("button", {name: "Nationality", exact: true}).click();
      // Then the order flips to descending and the page resets to 1.
      await browserExpect.poll(async () => params(await currentLocation(page)))
        .toEqual({type: "person", sort: "nationality", order: "desc"});
      await browserExpect.poll(() => lastBody(log)).toMatchObject({sort: "nationality", order: "desc", page: 1});
      // And the router location, the address bar and the view route agree.
      await browserExpect.poll(async () => await currentLocation(page), {timeout: 2000}).toBe(pageUrl(page));
      await browserExpect.poll(async () => (await currentView(page) as {route?: string} | null)?.route, {timeout: 2000})
        .toBe(pageUrl(page));
      // When it is clicked again.
      await page.getByRole("button", {name: "Nationality", exact: true}).click();
      // Then the order is back to ascending, which leaves the URL.
      await browserExpect.poll(async () => params(await currentLocation(page))).toEqual({type: "person", sort: "nationality"});
      // When the Name header is clicked.
      await page.getByRole("button", {name: "Name", exact: true}).click();
      // Then the new key sorts ascending.
      await browserExpect.poll(async () => params(await currentLocation(page))).toEqual({type: "person", sort: "name"});
      await browserExpect.poll(() => lastBody(log)).toMatchObject({sort: "name", order: "asc", page: 1});
      // And a non-sortable column has no button.
      await browserExpect(page.getByRole("columnheader", {name: "Date of Birth"})).toHaveCount(1);
      await browserExpect(page.getByRole("button", {name: "Date of Birth"})).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("waits 300 ms after the last keystroke before searching, then resets the page", async () => {
    // Given page 2 of people.
    const {browser, page, errors, log} = await openEntities(code, "/entities?type=person&page=2");
    try {
      await tableReady(page, 15);
      const before = log.queries.length;
      const search = page.getByRole("searchbox", {name: "Search People"});
      await search.focus();
      // When "wei" is typed with 50 ms between keys.
      await page.keyboard.press("w");
      await page.waitForTimeout(50);
      await page.keyboard.press("e");
      await page.waitForTimeout(50);
      const lastKey = Date.now();
      await page.keyboard.press("i");
      // Then exactly one query is sent, for "wei" on page 1, at least 300 ms after the last keystroke.
      await browserExpect.poll(() => log.queries.length).toBe(before + 1);
      await page.waitForTimeout(600);
      const sent = log.queries.slice(before);
      expect(sent.map(query => query.body.q)).toEqual(["wei"]);
      expect(sent[0]?.body.page).toBe(1);
      expect((sent[0]?.at ?? 0) - lastKey).toBeGreaterThanOrEqual(290);
      expect(params(await currentLocation(page))).toEqual({type: "person", q: "wei"});
      // When the search is cleared.
      const cleared = Date.now();
      await page.getByRole("button", {name: "Clear search"}).click();
      // Then an empty search is sent at once and q leaves the URL.
      await browserExpect.poll(() => lastBody(log)?.q, {timeout: 2000}).toBe("");
      const clearQuery = log.queries.at(-1);
      expect((clearQuery?.at ?? 0) - cleared).toBeLessThan(200);
      await browserExpect.poll(async () => params(await currentLocation(page))).toEqual({type: "person"});
      await browserExpect(search).toHaveValue("");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("groups the type tabs by category in presentation order and resets the list on a tab change", async () => {
    // Given the list without a type.
    const {browser, page, errors, log} = await openEntities(code, "/entities");
    try {
      const tablist = page.getByRole("tablist", {name: "Entity types"});
      // Then the groups and tabs follow the categories, each in presentation order.
      await browserExpect(tablist).toHaveText(/OBJECTS\s*Person\s*Organization\s*Phone\s*EVENTS\s*Meeting\s*DOCUMENTS\s*Text/);
      await browserExpect(tablist.getByRole("tab")).toHaveText(["Person", "Organization", "Phone", "Meeting", "Text"]);
      // And Person is selected and queried while the URL stays bare.
      await browserExpect(page.getByRole("tab", {name: "Person"})).toHaveAttribute("aria-selected", "true");
      await tableReady(page, 25);
      expect(log.queries[0]?.body.type_id).toBe("person");
      expect(await currentLocation(page)).toBe("/entities");
      // When an unknown type is opened.
      await page.goto(`${origin}/entities?type=nope`);
      // Then Person is shown and the URL is left alone.
      await browserExpect(page.getByRole("tab", {name: "Person"})).toHaveAttribute("aria-selected", "true");
      await tableReady(page, 25);
      expect(lastBody(log)?.type_id).toBe("person");
      expect(await currentLocation(page)).toBe("/entities?type=nope");
      // Given the acceptance URL with two rows checked.
      await page.goto(`${origin}${ACCEPTANCE}`);
      await tableReady(page, 15);
      await checkbox(page, "Person 15").click();
      await checkbox(page, "Person 14").click();
      await browserExpect(toolbar(page)).toBeVisible();
      // When the Phone tab is clicked.
      await page.getByRole("tab", {name: "Phone"}).click();
      // Then the list resets to Phones with no search, sort, page or selection.
      await browserExpect.poll(async () => await currentLocation(page)).toBe("/entities?type=phone");
      await browserExpect.poll(() => lastBody(log)).toEqual({type_id: "phone", q: "", sort: null, order: "asc", page: 1,
        per_page: 25});
      await browserExpect(page.getByRole("searchbox", {name: "Search Phones"})).toHaveValue("");
      await browserExpect(toolbar(page)).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("drops a search still waiting for its debounce when a tab is clicked", async () => {
    // Given the people list.
    const {browser, page, errors, log} = await openEntities(code, "/entities?type=person");
    try {
      await tableReady(page, 25);
      // When "zz" is typed and the Organization tab is clicked within 300 ms.
      await page.getByRole("searchbox", {name: "Search People"}).focus();
      await page.keyboard.press("z");
      await page.keyboard.press("z");
      await page.getByRole("tab", {name: "Organization"}).click();
      // Then the new tab keeps no search, in the URL, the box or any query, after the debounce has passed.
      await browserExpect.poll(async () => await currentLocation(page)).toBe("/entities?type=organization");
      await page.waitForTimeout(700);
      expect(await currentLocation(page)).toBe("/entities?type=organization");
      await browserExpect(page.getByRole("searchbox", {name: "Search Organizations"})).toHaveValue("");
      expect(log.queries.map(query => query.body.q)).not.toContain("zz");
      expect(lastBody(log)).toMatchObject({type_id: "organization", q: ""});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the loading, empty and error states", async () => {
    // Given a server whose replies change per step.
    let reply: (body: QueryBody) => Reply | Promise<Reply> = body => hold(1000, {json: personPage(body)});
    const api = entitiesApi({query: body => reply(body)});
    const {browser, page, errors, log} = await openEntities(code, "/entities?type=person", api);
    try {
      // Then a held query shows the loading state.
      await browserExpect(page.locator('[aria-busy="true"][aria-label="Loading entities"]')).toBeVisible();
      await tableReady(page, 25);
      // When the reply is empty.
      reply = () => ({json: {items: [], total: 0, page: 1, per_page: 25}});
      await page.goto(`${origin}/entities?type=person&q=zzz`);
      // Then the empty state shows.
      await browserExpect(page.getByRole("status").filter({hasText: "No entities found"})).toBeVisible();
      // When the server answers 503 with a sentence.
      reply = () => ({status: 503, json: {detail: "Query took too long; narrow the search"}});
      await page.goto(`${origin}/entities?type=person&q=tan`);
      // Then the sentence and Reload show.
      await browserExpect(page.getByText("Query took too long; narrow the search")).toBeVisible();
      const failed = log.queries.length;
      const failedBody = lastBody(log);
      // When Reload is clicked.
      await page.getByRole("button", {name: "Reload"}).click();
      // Then the same body is sent again.
      await browserExpect.poll(() => log.queries.length).toBe(failed + 1);
      expect(lastBody(log)).toEqual(failedBody);
      // When the request is aborted on the way.
      reply = () => "abort";
      await page.goto(`${origin}/entities?type=person&q=wei`);
      // Then the connection sentence shows.
      await browserExpect(page.getByText(LOAD_FAILED)).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("moves a page past the end to the last page", async () => {
    // Given page 3 of 40 people, which the server answers with no items.
    const {browser, page, errors, log} = await openEntities(code, "/entities?type=person&page=3");
    try {
      // Then the explorer moves to page 2 and queries it.
      await browserExpect.poll(async () => await currentLocation(page)).toBe("/entities?type=person&page=2");
      await browserExpect.poll(() => log.queries.map(query => query.body.page)).toEqual([3, 2]);
      await tableReady(page, 15);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("opens the detail page in a new tab on Ctrl or Cmd click and from the row icon", async () => {
    // Given the first page of people and a recorded window.open.
    const {browser, page, errors, log} = await openEntities(code, "/entities?type=person");
    try {
      await tableReady(page, 25);
      await stubWindowOpen(page);
      const expected = ["/entities/person/p01", "_blank", "noopener"];
      const cell = await firstDataCell(page, "p01");
      // When the first data cell gets a Ctrl+click (synthetic: headless Chromium on darwin sends no click for it).
      await cell.dispatchEvent("click", {ctrlKey: true, button: 0});
      // Then the detail page opens in a new tab and no card opens.
      await browserExpect.poll(() => openedWindows(page)).toEqual([expected]);
      await browserExpect(page.getByRole("dialog")).toHaveCount(0);
      // When it gets a real Cmd+click.
      await cell.click({modifiers: ["Meta"]});
      await browserExpect.poll(() => openedWindows(page)).toEqual([expected, expected]);
      // When the focused row gets Control+Enter.
      await page.locator('tbody tr[data-row-id="p01"]').focus();
      await page.keyboard.press("Control+Enter");
      await browserExpect.poll(() => openedWindows(page)).toEqual([expected, expected, expected]);
      // When the row icon is clicked.
      await page.getByRole("button", {name: "Open Tan Wei Ming in a new tab"}).click();
      // Then each opened the same detail page and no card loaded.
      await browserExpect.poll(() => openedWindows(page)).toEqual([expected, expected, expected, expected]);
      await browserExpect(page.getByRole("dialog")).toHaveCount(0);
      expect(log.objects).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("goes to the Graph from the row icon", async () => {
    // Given the first page of people.
    const {browser, page, errors} = await openEntities(code, "/entities?type=person");
    try {
      await tableReady(page, 25);
      // When the Graph icon of Tan Wei Ming is clicked.
      await page.getByRole("button", {name: "Open Tan Wei Ming in Graph"}).click();
      // Then the Graph opens in the same tab, seeded with that row.
      await browserExpect(page.getByRole("heading", {name: "Graph stub"})).toBeVisible();
      expect(await currentLocation(page)).toBe("/graph?seed=p01");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the compare bar from 2 rows and disables Compare from 11 with Maximum 10 entities", async () => {
    // Given the first page of people.
    const {browser, page, errors} = await openEntities(code, "/entities?type=person");
    try {
      await tableReady(page, 25);
      // When one row is checked.
      await checkbox(page, nameOf(1)).click();
      // Then no bar shows.
      await browserExpect(toolbar(page)).toHaveCount(0);
      // When a second row is checked.
      await checkbox(page, nameOf(2)).click();
      // Then the bar shows with Compare enabled.
      await browserExpect(toolbar(page)).toContainText("2 selected");
      await browserExpect(page.getByRole("button", {name: "Compare 2 selected entities side by side"})).toBeEnabled();
      // When eleven rows are checked.
      for (let n = 3; n <= 11; n += 1) await checkbox(page, nameOf(n)).click();
      // Then Compare is disabled with the maximum tooltip, does nothing, and no further row can be checked.
      await browserExpect(toolbar(page)).toContainText("11 selected");
      const compare = page.getByRole("button", {name: "Compare 11 selected entities side by side"});
      await browserExpect(compare).toBeDisabled();
      await compare.hover();
      await browserExpect(page.getByText("Maximum 10 entities")).toBeVisible();
      const location = await currentLocation(page);
      await compare.click({force: true});
      await page.waitForTimeout(300);
      expect(await currentLocation(page)).toBe(location);
      await browserExpect(checkbox(page, nameOf(12))).toBeDisabled();
      // When the eleventh row is unchecked.
      await checkbox(page, nameOf(11)).click();
      // Then Compare is enabled again.
      await browserExpect(page.getByRole("button", {name: "Compare 10 selected entities side by side"})).toBeEnabled();
      // When the selection is cleared.
      await page.getByRole("button", {name: "Clear entity selection"}).click();
      // Then the bar goes away.
      await browserExpect(toolbar(page)).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("navigates to the compare page with the checked ids in check order", async () => {
    // Given the first page of people with p03, p01 and p02 checked in that order.
    const {browser, page, errors} = await openEntities(code, "/entities?type=person");
    try {
      await tableReady(page, 25);
      for (const n of [3, 1, 2]) await checkbox(page, nameOf(n)).click();
      // When Compare is clicked.
      await page.getByRole("button", {name: "Compare 3 selected entities side by side"}).click();
      // Then the compare page opens with the ids in check order.
      await browserExpect.poll(async () => await currentLocation(page)).toBe("/entities/compare?ids=p03,p01,p02");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("registers the entities.list view with the visible rows and the checked ids", async () => {
    // Given the acceptance URL.
    const {browser, page, errors} = await openEntities(code, ACCEPTANCE);
    try {
      await tableReady(page, 15);
      // When p15 and p14 are checked.
      await checkbox(page, "Person 15").click();
      await checkbox(page, "Person 14").click();
      // Then the view names the type, the state, the rows on screen and the checked ids.
      const shown = Array.from({length: 15}, (_, index) => `p${String(15 - index).padStart(2, "0")}`);
      await browserExpect.poll(() => currentView(page), {timeout: 2000}).toEqual({view: "entities.list",
        title: "Entities · People", route: ACCEPTANCE, type_id: "person", query: "tan", sort: "nationality",
        order: "desc", page: 2, object_ids: shown, focus_id: null, selection_ids: ["p15", "p14"], graph: null});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("renders rows in server order and never offers a create button", async () => {
    // Given a server that answers p07, p02 and p30 in that order.
    const api = entitiesApi({query: () => ({json: pageOf(["p07", "p02", "p30"])})});
    const {browser, page, errors} = await openEntities(code, "/entities?type=person&sort=name", api);
    try {
      // Then the rows keep the server's order.
      await tableReady(page, 3);
      expect(await rowIds(page)).toEqual(["p07", "p02", "p30"]);
      // And nothing offers to create an entity.
      await browserExpect(page.getByRole("button", {name: /^(create|new|add)\b/i})).toHaveCount(0);
      await browserExpect(page.getByRole("link", {name: /^(create|new|add)\b/i})).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

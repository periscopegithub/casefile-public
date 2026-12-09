import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, origin} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";
import {compareReply, currentView, entitiesApi, entitiesEntry, openEntities} from "./entitiesTestSupport";
import type {CompareBody} from "./entitiesTestSupport";

const LIMIT = "Compare 2 to 10 entities.";

let code: Bundle;
beforeAll(async () => { code = await bundle(entitiesEntry); }, 60000);

const table = (page: Page) => page.getByRole("table", {name: "Entity comparison table"});
const row = (page: Page, label: string) =>
  table(page).getByRole("row").filter({has: page.getByRole("rowheader", {name: label, exact: true})});
const ids = (n: number) => Array.from({length: n}, (_, index) => `p${String(index + 1).padStart(2, "0")}`).join(",");

describe("the compare page", () => {
  it("compares three entities side by side with a sticky 160 px label column and each value's source label", async () => {
    // Given three people to compare.
    const {browser, page, errors, log} = await openEntities(code, "/entities/compare?ids=p01,p02,p03");
    try {
      // Then one compare request carries the three ids.
      await browserExpect(table(page)).toBeVisible();
      expect(log.compares).toEqual([{object_ids: ["p01", "p02", "p03"]}]);
      // And each entity has a column whose name links to its detail page.
      const columns = table(page).locator('thead th[scope="col"]');
      await browserExpect(columns).toHaveCount(3);
      const expected = [["Tan Wei Ming", "/entities/person/p01"], ["Person 02", "/entities/person/p02"],
        ["Person 03", "/entities/person/p03"]];
      for (const [index, [name, target]] of expected.entries()) {
        await browserExpect(columns.nth(index).getByRole("link", {name: name ?? ""})).toHaveAttribute("href", target ?? "");
      }
      // And each value shows its source label, with the source date when there is one.
      const cells = row(page, "Nationality").locator("td");
      await browserExpect(cells.nth(0)).toContainText("Singaporean");
      await browserExpect(cells.nth(0)).toContainText("ICA");
      await browserExpect(cells.nth(0)).not.toContainText("·");
      await browserExpect(cells.nth(1)).toContainText("Malaysian");
      await browserExpect(cells.nth(1)).toContainText("SPF · 2024-01-02");
      // And the label column is sticky and 160 px wide.
      const label = row(page, "Nationality").getByRole("rowheader");
      expect(await label.evaluate(element => getComputedStyle(element).position)).toBe("sticky");
      expect(Math.abs(((await label.boundingBox())?.width ?? 0) - 160)).toBeLessThanOrEqual(1);
      // And three entities get no pair section, and the Graph link seeds all of them.
      await browserExpect(page.getByRole("heading", {name: "Paths and common neighbours"})).toHaveCount(0);
      await browserExpect(page.getByRole("link", {name: "Open in Graph"})).toHaveAttribute("href", "/graph?seed=p01,p02,p03");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("leaves a cell empty when its value is an empty list", async () => {
    // Given Person 02 with an empty alias list.
    const api = entitiesApi({compare: body => {
      const reply = compareReply(body.object_ids) as {rows: {property: string; values: unknown[]}[]};
      const rows = reply.rows.map(item => item.property !== "aliases" ? item : {...item, values: item.values.map(
        (value, index) => body.object_ids[index] === "p02" ? {object_id: "p02", value: [], source_label: "SPF",
          source_date: null} : value)});
      return {json: {...reply, rows}};
    }});
    const {browser, page, errors} = await openEntities(code, "/entities/compare?ids=p01,p02,p03", api);
    try {
      // Then the Tan Wei Ming alias shows with its source.
      const cells = row(page, "Aliases").locator("td");
      await browserExpect(cells.nth(0)).toContainText("Tan WM");
      await browserExpect(cells.nth(0)).toContainText("SPF");
      // And the empty list shows no source label without a value.
      await browserExpect(cells.nth(1)).toHaveText("");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("adds paths and common neighbours for exactly two entities", async () => {
    // Given two people joined through Harbour Holdings.
    let reply = (body: CompareBody): Reply => ({json: compareReply(body.object_ids)});
    const api = entitiesApi({compare: body => reply(body)});
    const {browser, page, errors} = await openEntities(code, "/entities/compare?ids=p01,p02", api);
    try {
      // Then the pair section shows the shortest path and the common neighbour.
      await browserExpect(page.getByRole("heading", {name: "Paths and common neighbours"})).toBeVisible();
      await browserExpect(page.getByText("2 hops", {exact: true})).toBeVisible();
      const path = page.getByRole("list", {name: "Shortest path"}).getByRole("listitem");
      await browserExpect(path).toHaveCount(3);
      for (const [index, name] of ["Tan Wei Ming", "Harbour Holdings", "Person 02"].entries()) {
        await browserExpect(path.nth(index)).toContainText(name);
      }
      await browserExpect(page.getByRole("list", {name: "Common neighbours"})).toContainText("Harbour Holdings");
      // When the server finds no path.
      reply = body => {
        const found = compareReply(body.object_ids) as Record<string, unknown>;
        return {json: {...found, pair: {status: "no_path", paths: [], common_neighbours: [], common_truncated: false}}};
      };
      await page.goto(`${origin}/entities/compare?ids=p01,p02`);
      // Then the section says so.
      await browserExpect(page.getByText("No path within 6 hops.")).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("asks for 2 to 10 entities without calling the server", async () => {
    // Given the compare page.
    const {browser, page, errors, log} = await openEntities(code, "/entities/compare?ids=p01");
    try {
      for (const path of ["/entities/compare?ids=p01", `/entities/compare?ids=${ids(11)}`,
        "/entities/compare?ids=p01,p01", "/entities/compare"]) {
        // When it is opened with one id, eleven ids, a repeated id or no ids.
        await page.goto(`${origin}${path}`);
        // Then it asks for 2 to 10 entities.
        await browserExpect(page.getByRole("alert")).toHaveText(LIMIT);
      }
      // And no comparison was requested.
      expect(log.compares).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("says an entity could not be found when the server answers 404", async () => {
    // Given a server that answers the comparison with 404.
    const api = entitiesApi({compare: () => ({status: 404, json: {detail: "Object not found"}})});
    const {browser, page, errors} = await openEntities(code, "/entities/compare?ids=p01,p02", api);
    try {
      // Then the page says one of the entities could not be found.
      await browserExpect(page.getByRole("alert")).toHaveText("One or more of these entities could not be found.");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("registers the entities.compare view with the ids", async () => {
    // Given three people to compare.
    const {browser, page, errors} = await openEntities(code, "/entities/compare?ids=p01,p02,p03");
    try {
      // Then the comparison shows and the view names the compare page and its ids.
      await browserExpect(table(page)).toBeVisible();
      await browserExpect.poll(() => currentView(page), {timeout: 2000}).toEqual({view: "entities.compare",
        title: "Compare", route: "/entities/compare?ids=p01,p02,p03", type_id: null, query: "", sort: null, order: null,
        page: 1, object_ids: ["p01", "p02", "p03"], focus_id: null, selection_ids: [], graph: null});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("leaves a hidden value's cell empty", async () => {
    // Given p05, whose nationality the reader cannot see, between two people.
    const {browser, page, errors} = await openEntities(code, "/entities/compare?ids=p01,p05,p06");
    try {
      // Then its Nationality cell is empty while the others show values.
      const cells = row(page, "Nationality").locator("td");
      await browserExpect(cells).toHaveCount(3);
      await browserExpect(cells.nth(1)).toHaveText("");
      await browserExpect(cells.nth(2)).toContainText("Malaysian");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

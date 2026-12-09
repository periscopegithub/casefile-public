import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {cardDetail, cellUnder, currentLocation, entitiesApi, entitiesEntry, firstDataCell, openEntities, rows} from "./entitiesTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(entitiesEntry); }, 60000);

const card = (page: Page) => page.getByRole("dialog");

async function openList(api = entitiesApi()) {
  const opened = await openEntities(code, "/entities?type=person", api);
  await browserExpect(rows(opened.page)).toHaveCount(25);
  return opened;
}

async function openCard(page: Page, id = "p01") {
  await (await firstDataCell(page, id)).click();
  await browserExpect(card(page)).toBeVisible();
}

describe("the floating entity card", () => {
  it("opens the card on a row click with readable properties, link-label counts and actions", async () => {
    // Given the first page of people.
    const {browser, page, errors, log} = await openList();
    try {
      // When the Tan Wei Ming row is clicked.
      await openCard(page);
      // Then one detail request loads the card for that entity.
      await browserExpect(page.getByRole("dialog", {name: "Entity preview: Tan Wei Ming (Person)"})).toBeVisible();
      expect(log.objects).toEqual(["p01"]);
      // And Properties lists the presentation columns first, then the other properties, each with its source.
      const dialog = card(page);
      await browserExpect(dialog.getByRole("tab", {name: "Properties"})).toHaveAttribute("aria-selected", "true");
      await browserExpect(dialog.locator("dt")).toHaveText(["Name", "Nationality", "Date of Birth", "Aliases"]);
      const items = dialog.locator("dd");
      const expected = [["Tan Wei Ming", "ICA"], ["Singaporean", "ICA"], ["1980-04-12", "SPF"], ["Tan WM", "SPF"]];
      for (const [index, [text, source]] of expected.entries()) {
        await browserExpect(items.nth(index)).toContainText(text ?? "");
        await browserExpect(items.nth(index).locator("span")).toHaveText(source ?? "");
      }
      // And properties without a value are not listed.
      for (const absent of ["Gender", "ID Type", "ID Number"]) await browserExpect(dialog.getByText(absent)).toHaveCount(0);
      // When the Connections tab is opened.
      await dialog.getByRole("tab", {name: "Connections"}).click();
      // Then each link label shows its count, the presentation label winning, sorted by label.
      await browserExpect(dialog.getByText(/^[A-Z]+ \(\d+\)$/)).toHaveText(["OWNS (2)", "USES (1)"]);
      // When the Actions tab is opened.
      await dialog.getByRole("tab", {name: "Actions"}).click();
      // Then it links to the detail page and the Graph.
      await browserExpect(dialog.getByRole("link", {name: "Open detail page"})).toHaveAttribute("href", "/entities/person/p01");
      await browserExpect(dialog.getByRole("link", {name: "Open in Graph"})).toHaveAttribute("href", "/graph?seed=p01");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("leaves out a property whose value is an empty list", async () => {
    // Given Tan Wei Ming with an empty alias list.
    const api = entitiesApi({object: id => {
      const detail = cardDetail(id) as {object: {properties: Record<string, unknown>}};
      return {json: {...detail, object: {...detail.object, properties: {...detail.object.properties, aliases: []}}}};
    }});
    const {browser, page, errors} = await openList(api);
    try {
      // When the card opens.
      await openCard(page);
      // Then Aliases is not listed, so no source label shows without a value.
      await browserExpect(card(page).locator("dt")).toHaveText(["Name", "Nationality", "Date of Birth"]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("closes the card and clears the selection when Back or Forward changes the type", async () => {
    // Given Organizations, then a click on the Person tab.
    const {browser, page, errors} = await openEntities(code, "/entities?type=organization");
    try {
      await page.getByRole("tab", {name: "Person"}).click();
      await browserExpect(rows(page)).toHaveCount(25);
      // And two checked rows and an open card.
      await page.getByRole("checkbox", {name: "Select Person 02 for comparison"}).click();
      await page.getByRole("checkbox", {name: "Select Person 03 for comparison"}).click();
      await openCard(page);
      // When the browser goes Back to Organizations.
      await page.goBack();
      await browserExpect.poll(async () => await currentLocation(page)).toBe("/entities?type=organization");
      // Then no card names a person under the wrong type, and the selection is gone.
      await browserExpect(card(page)).toHaveCount(0);
      await browserExpect(page.getByRole("toolbar", {name: /^Entity comparison actions/})).toHaveCount(0);
      // When the browser goes Forward to People.
      await page.goForward();
      await browserExpect(rows(page)).toHaveCount(25);
      // Then the card stays closed and no row is checked.
      await browserExpect(card(page)).toHaveCount(0);
      await browserExpect(page.getByRole("checkbox", {checked: true})).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("closes the card on Escape", async () => {
    // Given an open card.
    const {browser, page, errors} = await openList();
    try {
      await openCard(page);
      // When Escape is pressed.
      await page.keyboard.press("Escape");
      // Then the card closes.
      await browserExpect(card(page)).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("closes the card on a click outside it and keeps it open on a click inside", async () => {
    // Given an open card.
    const {browser, page, errors} = await openList();
    try {
      await openCard(page);
      // When a tab inside the card is clicked.
      await card(page).getByRole("tab", {name: "Connections"}).click();
      // Then the card stays open.
      await page.waitForTimeout(200);
      await browserExpect(card(page)).toBeVisible();
      // When the page heading outside the card is clicked.
      await page.getByRole("heading", {level: 1, name: "Entities", exact: true}).click();
      // Then the card closes.
      await browserExpect(card(page)).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("swaps the card in place when another row is clicked", async () => {
    // Given the card open for Tan Wei Ming.
    const {browser, page, errors} = await openList();
    try {
      await openCard(page);
      // When a cell of the Person 02 row clear of the card is clicked.
      await (await cellUnder(page, "p02", "ID Number")).click();
      // Then one card shows, for Person 02.
      await browserExpect(page.getByRole("dialog", {name: "Entity preview: Person 02 (Person)"})).toBeVisible();
      await browserExpect(card(page)).toHaveCount(1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("says the entity failed to load when the detail request fails", async () => {
    // Given a server that answers the detail request with 404.
    const {browser, page, errors} = await openList(entitiesApi({object: () =>
      ({status: 404, json: {detail: "Object not found"}})}));
    try {
      // When the Tan Wei Ming row is clicked.
      await openCard(page);
      // Then the card says it failed to load.
      await browserExpect(card(page).getByText("Failed to load entity. Try clicking the entity again.")).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("opens the detail page from the Actions tab", async () => {
    // Given the card open for Tan Wei Ming on its Actions tab.
    const {browser, page, errors} = await openList();
    try {
      await openCard(page);
      await card(page).getByRole("tab", {name: "Actions"}).click();
      // When Open detail page is clicked.
      await card(page).getByRole("link", {name: "Open detail page"}).click();
      // Then the detail page opens in the same tab and the card is gone.
      await browserExpect(page.getByRole("heading", {name: "Detail stub"})).toBeVisible();
      expect(await currentLocation(page)).toBe("/entities/person/p01");
      await browserExpect(card(page)).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

import {expect as browserExpect, type Locator} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import type {Bundle} from "../test/browserBuild";
import {detailApi} from "../entities/detail/detailTestSupport";
import {copilotBundle, openCoPilot} from "./copilotTestSupport";

type Box = {readonly left: number; readonly right: number};

async function partsOutside(element: Locator, card: Locator): Promise<readonly string[]> {
  const outer = await card.evaluate(node => {
    const box = node.getBoundingClientRect();
    return {left: box.left, right: box.right};
  });
  return element.evaluate((node, box: Box) => [node, ...node.querySelectorAll("*")].flatMap(item => {
    const rect = item.getBoundingClientRect();
    if (rect.width === 0) return [];
    const name = item.getAttribute("aria-label") ?? item.textContent?.trim().slice(0, 30) ?? item.tagName;
    return rect.left < box.left - 0.5 || rect.right > box.right + 0.5
      ? [`${name}: ${Math.round(rect.left)}-${Math.round(rect.right)} outside ${Math.round(box.left)}-${Math.round(box.right)}`]
      : [];
  }), outer);
}

let code: Bundle;
beforeAll(async () => { code = await copilotBundle(); }, 120000);

describe("the screens at the minimum desktop width with the co-pilot open", () => {
  it("keeps the whole graph toolbar inside the graph card at 1280 × 800", async () => {
    // Given cara on the graph at 1280 × 800 with the co-pilot pane open.
    const {browser, page, errors} = await openCoPilot(code, "cara", "/graph", {
      overrides: path => path === "/api/graph/views" ? {json: []} : undefined});
    try {
      const search = page.getByRole("textbox", {name: "Search entities to add"});
      await browserExpect(search).toBeVisible();
      const toolbar = search.locator("xpath=ancestor::div[contains(@class, 'absolute')][1]");
      const card = toolbar.locator("xpath=..");
      // Then no part of the toolbar, from the search box to Views, runs past the card's edges.
      expect(await partsOutside(toolbar, card)).toEqual([]);
      await browserExpect(page.getByRole("button", {name: "Views"})).toBeInViewport({ratio: 1});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("keeps the relationships label filter inside its card at 1280 × 800", async () => {
    // Given ana on Tan Wei Ming's page at 1280 × 800 with the co-pilot pane open.
    const detail = detailApi();
    const {browser, page, errors} = await openCoPilot(code, "ana", "/entities/person/p01", {
      overrides: (path, request) => path.startsWith("/api/objects/") ? detail.reply(path, request) : undefined});
    try {
      const card = page.locator('[data-slot="card"]').filter({hasText: /^Relationships/});
      const filter = card.getByLabel("Filter relationships by label");
      await browserExpect(filter).toBeVisible();
      // Then the title and the label filter both fit inside the card.
      expect(await partsOutside(card.locator('[data-slot="card-header"]'), card)).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);
});

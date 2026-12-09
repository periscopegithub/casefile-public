import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {clickNode, graphApi, graphEntry, hook, openGraph, slicesWith, sorted, waitSettled} from "./graphTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(graphEntry); }, 60000);

const EMPTY = "Use the search above to add entities to the canvas";
const FULL = "The canvas holds at most 100 entities. Remove some first.";
const TAN_CANVAS = ["org1", "ph1", "ph2", "tan"];

async function seeded(page: Page, ids: readonly string[]) {
  await browserExpect.poll(async () => sorted((await hook(page)).nodeIds), {timeout: 20000}).toEqual(sorted(ids));
  await waitSettled(page);
}

const menu = (page: Page, name: string) => page.getByRole("menu", {name: `Actions for ${name}`});
const item = (page: Page, name: string, action: string) => menu(page, name).getByRole("menuitem", {name: action, exact: true});

describe("the graph canvas", () => {
  it("shows the empty-state sentence and sends no graph request without a seed", async () => {
    // Given the graph opened without a seed.
    const {browser, page, errors, log} = await openGraph(code, "/graph?qa=1");
    try {
      // Then the heading and the empty-state sentence show.
      await browserExpect(page.getByRole("heading", {level: 1, name: "Graph", exact: true})).toBeVisible();
      await browserExpect(page.getByRole("heading", {name: EMPTY})).toBeVisible();
      // And nothing is loaded.
      await page.waitForTimeout(1000);
      expect(log.slices).toEqual([]);
      expect(log.analyses).toEqual([]);
      expect((await hook(page)).nodeIds).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("loads a seed and its neighbours with one request each, 150 ms apart", async () => {
    // Given Tan Wei Ming as the only seed.
    const one = await openGraph(code, "/graph?seed=tan&qa=1");
    try {
      // Then one expansion loads him and his neighbours, highlighted as an expansion.
      await seeded(one.page, TAN_CANVAS);
      expect(slicesWith(one.log, {expand_id: "tan"}).map(slice => slice.body))
        .toEqual([{node_ids: ["tan"], expand_id: "tan", drop_missing: true}]);
      const state = await hook(one.page);
      expect(sorted(state.linkIds)).toEqual(["l1", "l2", "l5"]);
      expect(state.highlight?.kind).toBe("expansion");
      expect(one.log.objects).toEqual([]);
      expect(one.errors).toEqual([]);
    } finally { await one.browser.close(); }
    // Given Tan Wei Ming and a vehicle as seeds.
    const two = await openGraph(code, "/graph?seed=tan,veh1&qa=1");
    try {
      // Then each seed is expanded once, the second at least 150 ms after the first, and both are seed-highlighted.
      await seeded(two.page, [...TAN_CANVAS, "veh1"]);
      const [tan] = slicesWith(two.log, {expand_id: "tan"});
      const [vehicle] = slicesWith(two.log, {expand_id: "veh1"});
      expect(slicesWith(two.log, {expand_id: "tan"})).toHaveLength(1);
      expect(slicesWith(two.log, {expand_id: "veh1"})).toHaveLength(1);
      expect(vehicle?.body).toEqual({node_ids: [...TAN_CANVAS, "veh1"], expand_id: "veh1", drop_missing: true});
      expect((vehicle?.at ?? 0) - (tan?.at ?? 0)).toBeGreaterThanOrEqual(150);
      const state = await hook(two.page);
      expect(state.highlight?.kind).toBe("seed");
      expect(sorted(state.highlight?.nodeIds ?? [])).toEqual(["tan", "veh1"]);
      expect(two.log.objects).toEqual([]);
      expect(two.errors).toEqual([]);
    } finally { await two.browser.close(); }
  }, 60000);

  it("expands a node on double click with one request", async () => {
    // Given Tan Wei Ming's canvas.
    const {browser, page, errors, log} = await openGraph(code, "/graph?seed=tan&qa=1");
    try {
      await seeded(page, TAN_CANVAS);
      // When the first phone is double-clicked.
      await clickNode(page, "ph1", "double");
      // Then one expansion sends the canvas and adds Somchai and the leaf phone.
      await seeded(page, [...TAN_CANVAS, "leaf1", "som"]);
      await page.waitForTimeout(500);
      expect(slicesWith(log, {expand_id: "ph1"}).map(slice => slice.body))
        .toEqual([{node_ids: TAN_CANVAS, expand_id: "ph1", drop_missing: true}]);
      // And no card opens for the double click.
      expect((await hook(page)).cardId).toBeNull();
      expect(log.objects).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("runs each radial action", async () => {
    // Given Tan Wei Ming's canvas.
    const {browser, page, errors, log} = await openGraph(code, "/graph?seed=tan&qa=1");
    try {
      await seeded(page, TAN_CANVAS);
      // When Tan is right-clicked.
      await clickNode(page, "tan", "right");
      // Then his radial menu offers the five actions.
      await browserExpect(menu(page, "Tan Wei Ming")).toBeVisible();
      for (const action of ["Expand", "View", "Pin", "Remove", "Collapse"]) {
        await browserExpect(item(page, "Tan Wei Ming", action)).toBeVisible();
      }
      // When Pin is chosen.
      await item(page, "Tan Wei Ming", "Pin").click();
      // Then he is pinned and the menu offers Unpin.
      await browserExpect.poll(async () => (await hook(page)).pinnedIds).toEqual(["tan"]);
      await clickNode(page, "tan", "right");
      await browserExpect(item(page, "Tan Wei Ming", "Unpin")).toBeVisible();
      // When View is chosen.
      await item(page, "Tan Wei Ming", "View").click();
      // Then his floating card opens without the graph action.
      const card = page.getByRole("dialog", {name: "Entity preview: Tan Wei Ming (Person)"});
      await browserExpect(card).toBeVisible();
      expect((await hook(page)).cardId).toBe("tan");
      await card.getByRole("tab", {name: "Actions"}).click();
      await browserExpect(card.getByRole("link", {name: "Open detail page"})).toBeVisible();
      await browserExpect(card.getByText("Open in Graph")).toHaveCount(0);
      await page.keyboard.press("Escape");
      await browserExpect(card).toHaveCount(0);
      // When the first phone is expanded from its menu.
      await clickNode(page, "ph1", "right");
      await item(page, "+65 8777 8888", "Expand").click();
      // Then one expansion adds the leaf phone and Somchai.
      await seeded(page, [...TAN_CANVAS, "leaf1", "som"]);
      expect(slicesWith(log, {expand_id: "ph1"})).toHaveLength(1);
      // When the phone is collapsed.
      await clickNode(page, "ph1", "right");
      await item(page, "+65 8777 8888", "Collapse").click();
      // Then only the leaf phone, linked to nothing else, leaves.
      await browserExpect.poll(async () => sorted((await hook(page)).nodeIds)).toEqual(sorted([...TAN_CANVAS, "som"]));
      // When Tan is removed.
      await clickNode(page, "tan", "right");
      await item(page, "Tan Wei Ming", "Remove").click();
      // Then he and his links leave the canvas.
      await browserExpect.poll(async () => sorted((await hook(page)).nodeIds)).toEqual(["org1", "ph1", "ph2", "som"]);
      expect(sorted((await hook(page)).linkIds)).toEqual(["l3", "l4"]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("hides nodes of an unticked entity type and counts a of b", async () => {
    // Given a canvas of people, phones, an organization and a vehicle.
    const {browser, page, errors} = await openGraph(code, "/graph?seed=tan,veh1&qa=1");
    try {
      await seeded(page, [...TAN_CANVAS, "veh1"]);
      const types = page.getByRole("button", {name: "Filter entity types: 4 of 4 visible"});
      await browserExpect(types).toHaveText("Entity Types (4/4)");
      // When Phone is unticked.
      await types.click();
      await page.getByRole("checkbox", {name: /^Phone/}).click();
      // Then no phone is visible and the count says 3 of 4.
      await browserExpect.poll(async () => sorted((await hook(page)).visibleNodeIds)).toEqual(["org1", "tan", "veh1"]);
      expect((await hook(page)).hiddenTypeIds).toEqual(["phone"]);
      await browserExpect(page.getByRole("button", {name: "Filter entity types: 3 of 4 visible"}))
        .toHaveText("Entity Types (3/4)");
      // When Phone is ticked again.
      await page.getByRole("checkbox", {name: /^Phone/}).click();
      await browserExpect.poll(async () => sorted((await hook(page)).visibleLinkIds)).toEqual(["l1", "l2", "l5", "l6"]);
      await page.keyboard.press("Escape");
      // Then the link labels count every presentation link type.
      const labels = page.getByRole("button", {name: "Filter link labels: 4 of 4 visible"});
      await browserExpect(labels).toHaveText("Link labels (4/4)");
      // When USES is unticked.
      await labels.click();
      await page.getByRole("checkbox", {name: /^USES/}).click();
      // Then the USES links are hidden and the count says 3 of 4.
      await browserExpect.poll(async () => sorted((await hook(page)).visibleLinkIds)).toEqual(["l5", "l6"]);
      expect((await hook(page)).hiddenLinkTypeIds).toEqual(["uses"]);
      await browserExpect(page.getByRole("button", {name: "Filter link labels: 3 of 4 visible"}))
        .toHaveText("Link labels (3/4)");
      expect(sorted((await hook(page)).visibleNodeIds)).toEqual([...TAN_CANVAS, "veh1"]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("scales nodes by the server's readable degree, not the canvas links", async () => {
    // Given Tan Wei Ming's canvas, where 3 of his 7 readable links are shown.
    const {browser, page, errors} = await openGraph(code, "/graph?seed=tan&qa=1");
    try {
      await seeded(page, TAN_CANVAS);
      const before = await hook(page);
      expect(before.degrees).toEqual({org1: 2, ph1: 3, ph2: 2, tan: 7});
      expect(before.scaleByConnections).toBe(false);
      expect(before.radii).toEqual({org1: 6, ph1: 6, ph2: 6, tan: 6});
      // When scaling by connections is switched on.
      const scale = page.getByRole("button", {name: "Scale by connections"});
      await scale.click();
      // Then each radius follows the readable degree.
      await browserExpect(scale).toHaveAttribute("aria-pressed", "true");
      await browserExpect.poll(async () => (await hook(page)).radii).toEqual({org1: 9, ph1: 10.5, ph2: 9, tan: 16.5});
      expect((await hook(page)).linkIds.filter(id => ["l1", "l2", "l5"].includes(id))).toHaveLength(3);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("zooms by 1.5 and fits to screen", async () => {
    // Given Tan Wei Ming's canvas at rest.
    const {browser, page, errors} = await openGraph(code, "/graph?seed=tan&qa=1");
    try {
      await seeded(page, TAN_CANVAS);
      const start = (await hook(page)).zoom;
      // When Zoom in is clicked.
      await page.getByRole("button", {name: "Zoom in"}).click();
      // Then the zoom grows by 1.5.
      await browserExpect.poll(async () => (await hook(page)).zoom).toBeCloseTo(start * 1.5, 3);
      // When Zoom out is clicked.
      await page.getByRole("button", {name: "Zoom out"}).click();
      // Then it is back where it was.
      await browserExpect.poll(async () => (await hook(page)).zoom).toBeCloseTo(start, 3);
      // When Fit to screen is clicked.
      await page.getByRole("button", {name: "Fit to screen"}).click();
      // Then the zoom changes to fit with the toolbar's padding.
      await browserExpect.poll(async () => Math.abs((await hook(page)).zoom - start)).toBeGreaterThan(0.001);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("adds and expands a search hit in one request", async () => {
    // Given Tan Wei Ming's canvas.
    const {browser, page, errors, log} = await openGraph(code, "/graph?seed=tan&qa=1");
    try {
      await seeded(page, TAN_CANVAS);
      // When "Som" is typed in the toolbar search.
      await page.getByLabel("Search entities to add").pressSequentially("Som", {delay: 50});
      // Then one debounced search runs and offers Somchai Rattanakorn.
      const hit = page.getByRole("list", {name: "Search results"})
        .getByRole("button", {name: "Add Somchai Rattanakorn (Person)"});
      await browserExpect(hit).toBeVisible();
      expect(log.searches).toEqual(["Som"]);
      // When the hit is chosen.
      await hit.click();
      // Then one expansion adds and expands him.
      await seeded(page, [...TAN_CANVAS, "som"]);
      expect(slicesWith(log, {expand_id: "som"}).map(slice => slice.body))
        .toEqual([{node_ids: [...TAN_CANVAS, "som"], expand_id: "som", drop_missing: true}]);
      expect(log.objects).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("toasts when the canvas is full and sends nothing", async () => {
    // Given a saved view holding 100 entities.
    const extras = Array.from({length: 100}, (_, index) => {
      const number = String(index + 1).padStart(3, "0");
      return {id: `x${number}`, type_id: "phone", name: `Extra ${number}`};
    });
    const full = {id: "full", name: "Full", version: 1, state: {
      nodes: extras.map((extra, index) => ({id: extra.id, x: (index % 10) * 40, y: Math.floor(index / 10) * 40,
        pinned: false})),
      viewport: {x: 0, y: 0, zoom: 1}, hidden_types: [], hidden_link_types: [], hidden_ids: []}};
    const api = graphApi({extraObjects: extras, views: [full]});
    const {browser, page, errors, log} = await openGraph(code, "/graph?view=full&qa=1", api);
    try {
      await browserExpect.poll(async () => (await hook(page)).nodeIds.length, {timeout: 20000}).toBe(100);
      // When Tan Wei Ming is chosen from the search.
      await page.getByLabel("Search entities to add").fill("Tan");
      await page.getByRole("button", {name: "Add Tan Wei Ming (Person)"}).click();
      // Then the canvas says it is full and nothing is requested.
      await browserExpect(page.getByText(FULL)).toBeVisible();
      await page.waitForTimeout(500);
      expect(slicesWith(log, {expand_id: "tan"})).toEqual([]);
      expect((await hook(page)).nodeIds).toHaveLength(100);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);
});

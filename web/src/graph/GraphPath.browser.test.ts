import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {
  clickBackground, clickNode, currentView, graphApi, graphEntry, hook, openGraph, slicesWith, sorted, tanSomAnalysis,
  waitSettled,
} from "./graphTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(graphEntry); }, 60000);

const PATH_NODES = ["tan", "ph1", "som", "ph2"];
const PATH_LINKS = ["l1", "l3", "l2", "l4"];
const BOTH_CANVAS = ["org1", "ph1", "ph2", "som", "tan"];

async function seeded(page: Page, ids: readonly string[]) {
  await browserExpect.poll(async () => sorted((await hook(page)).nodeIds), {timeout: 20000}).toEqual(sorted(ids));
  await waitSettled(page);
}

async function findPath(page: Page, first: string, second: string) {
  await clickNode(page, first, "shift");
  await clickNode(page, second, "shift");
  await browserExpect(page.getByText("2 selected", {exact: true})).toBeVisible();
  await page.getByRole("button", {name: "Find shortest path between 2 selected graph nodes"}).click();
}

describe("graph paths", () => {
  it("highlights every minimal path between two shift-selected nodes and dims the rest", async () => {
    // Given Tan Wei Ming and Somchai Rattanakorn on the canvas with their phones and an organization.
    const {browser, page, errors, log} = await openGraph(code, "/graph?seed=tan,som&qa=1");
    try {
      await seeded(page, BOTH_CANVAS);
      // When both are shift-selected and the shortest path is asked for.
      await findPath(page, "tan", "som");
      // Then one undirected six-hop search runs.
      await browserExpect.poll(() => log.analyses).toEqual([{source_id: "tan", target_id: "som", max_hops: 6,
        follow_direction: false}]);
      // And both minimal paths are highlighted, everything else at 20%, and the selection is cleared.
      await browserExpect.poll(async () => (await hook(page)).highlight)
        .toEqual({kind: "path", nodeIds: PATH_NODES, linkIds: PATH_LINKS});
      const state = await hook(page);
      expect(state.alphas).toEqual({org1: 0.2, ph1: 1, ph2: 1, som: 1, tan: 1});
      expect(state.selection).toEqual([]);
      await browserExpect(page.getByText("2 paths found: 2 hops each.")).toBeVisible();
      // And nothing was missing from the canvas.
      expect(slicesWith(log, {expand_id: null})).toEqual([]);
      // And the co-pilot sees the path highlight.
      await browserExpect.poll(async () => (await currentView(page) as {graph?: {highlight?: unknown}}).graph?.highlight)
        .toEqual({kind: "path", ids: PATH_NODES});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("toasts No path within 6 hops and highlights nothing", async () => {
    // Given an isolated text and a vehicle on the canvas, their seed highlight cleared.
    const {browser, page, errors, log} = await openGraph(code, "/graph?seed=txt1,veh1&qa=1");
    try {
      await seeded(page, ["org1", "txt1", "veh1"]);
      await clickBackground(page);
      await browserExpect.poll(async () => (await hook(page)).highlight).toBeNull();
      // When the shortest path between them is asked for.
      await findPath(page, "txt1", "veh1");
      // Then the search says there is none and nothing is highlighted or dimmed.
      await browserExpect(page.getByText("No path within 6 hops", {exact: true})).toBeVisible();
      expect(log.analyses).toEqual([{source_id: "txt1", target_id: "veh1", max_hops: 6, follow_direction: false}]);
      const state = await hook(page);
      expect(state.highlight).toBeNull();
      expect(state.alphas).toEqual({org1: 1, txt1: 1, veh1: 1});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("adds missing path nodes with one request", async () => {
    // Given a saved view holding only Tan Wei Ming and Somchai Rattanakorn.
    const pair = {id: "pair", name: "Pair", version: 1, state: {nodes: [{id: "tan", x: -150, y: 0, pinned: false},
      {id: "som", x: 150, y: 0, pinned: false}], viewport: {x: 0, y: 0, zoom: 1}, hidden_types: [],
    hidden_link_types: [], hidden_ids: []}};
    const {browser, page, errors, log} = await openGraph(code, "/graph?view=pair&qa=1", graphApi({views: [pair]}));
    try {
      await seeded(page, ["som", "tan"]);
      // When the shortest path between them is asked for.
      await findPath(page, "tan", "som");
      // Then the two phones on the paths are added in one request without an expansion.
      await seeded(page, ["ph1", "ph2", "som", "tan"]);
      expect(slicesWith(log, {node_ids: ["som", "tan", "ph1", "ph2"]}).map(slice => slice.body))
        .toEqual([{node_ids: ["som", "tan", "ph1", "ph2"], expand_id: null, drop_missing: true}]);
      expect(slicesWith(log, {expand_id: null})).toHaveLength(2);
      // And both paths are highlighted.
      await browserExpect.poll(async () => (await hook(page)).highlight)
        .toEqual({kind: "path", nodeIds: PATH_NODES, linkIds: PATH_LINKS});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("highlights the URL path after the seeds", async () => {
    // Given a link that asks for the path from Tan Wei Ming to Somchai Rattanakorn.
    let analyzedAt = 0;
    const api = graphApi({analyze: () => { analyzedAt = Date.now(); return {json: tanSomAnalysis}; }});
    const {browser, page, errors, log} = await openGraph(code, "/graph?seed=tan&pathFrom=tan&pathTo=som&qa=1", api);
    try {
      // Then both ends are seeded, then the path is searched 300 ms after the last seed.
      await seeded(page, BOTH_CANVAS);
      await browserExpect.poll(async () => (await hook(page)).highlight?.kind).toBe("path");
      expect(slicesWith(log, {expand_id: "tan"})).toHaveLength(1);
      const [somchai] = slicesWith(log, {expand_id: "som"});
      expect(slicesWith(log, {expand_id: "som"})).toHaveLength(1);
      expect(log.analyses).toEqual([{source_id: "tan", target_id: "som", max_hops: 6, follow_direction: false}]);
      expect(analyzedAt - (somchai?.at ?? Infinity)).toBeGreaterThanOrEqual(300);
      // And the path is highlighted with its toast.
      expect((await hook(page)).highlight).toEqual({kind: "path", nodeIds: PATH_NODES, linkIds: PATH_LINKS});
      await browserExpect(page.getByText("Path highlighted: 2 hops.")).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("clears the path on Escape and on a background click", async () => {
    // Given the path between Tan Wei Ming and Somchai Rattanakorn highlighted.
    const {browser, page, errors} = await openGraph(code, "/graph?seed=tan,som&qa=1");
    try {
      await seeded(page, BOTH_CANVAS);
      await findPath(page, "tan", "som");
      await browserExpect.poll(async () => (await hook(page)).highlight?.kind).toBe("path");
      // When Escape is pressed.
      await page.keyboard.press("Escape");
      // Then nothing is highlighted or dimmed.
      await browserExpect.poll(async () => (await hook(page)).highlight).toBeNull();
      expect(Object.values((await hook(page)).alphas).every(alpha => alpha === 1)).toBe(true);
      // When the path is found again and the background is clicked.
      await findPath(page, "tan", "som");
      await browserExpect.poll(async () => (await hook(page)).highlight?.kind).toBe("path");
      await clickBackground(page);
      // Then the path is cleared again.
      await browserExpect.poll(async () => (await hook(page)).highlight).toBeNull();
      expect((await hook(page)).selection).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);
});

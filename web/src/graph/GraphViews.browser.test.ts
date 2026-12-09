import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {
  currentLocation, currentView, graphApi, graphEntry, hook, openGraph, slicesWith, sorted, sse, until, waitSettled,
} from "./graphTestSupport";
import type {GraphLog} from "./graphTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(graphEntry); }, 60000);

const TAN_CANVAS = ["org1", "ph1", "ph2", "tan"];

async function seeded(page: Page, ids: readonly string[]) {
  await browserExpect.poll(async () => sorted((await hook(page)).nodeIds), {timeout: 20000}).toEqual(sorted(ids));
  await waitSettled(page);
}

const viewParam = (location: string) => new URL(location, "http://127.0.0.1").searchParams.get("view");
const change = (records: readonly {readonly kind: string; readonly id: string; readonly operation: string}[]) =>
  ({at: "2026-11-24T09:00:00Z", actor: "reviewer-a", cause: {kind: "proposal", id: "p1"}, topics: ["records"], records});

type SavedState = {readonly nodes: readonly {readonly id: string; readonly x: number; readonly y: number;
  readonly pinned: boolean}[]; readonly viewport: {readonly x: number; readonly y: number; readonly zoom: number};
  readonly hidden_types: readonly string[]; readonly hidden_link_types: readonly string[];
  readonly hidden_ids: readonly string[]};
type SavedBody = {readonly name: string; readonly expected_version: number; readonly state: SavedState};

function feedAfterSeed(log: () => GraphLog, before: () => void, records: Parameters<typeof change>[0]) {
  return async () => {
    await until(() => slicesWith(log(), {expand_id: "tan"}).length === 1);
    await new Promise(resolve => setTimeout(resolve, 1500));
    before();
    return sse(["change", change(records)]);
  };
}

describe("graph views and live updates", () => {
  it("lists, saves, opens and deletes private views", async () => {
    // Given Tan Wei Ming's canvas.
    const {browser, page, errors, log} = await openGraph(code, "/graph?seed=tan&qa=1");
    try {
      await seeded(page, TAN_CANVAS);
      expect(log.views).toEqual([]);
      // When the Views popover opens.
      await page.getByRole("button", {name: "Saved views"}).click();
      // Then the private views are listed once.
      await browserExpect(page.getByText("No saved views yet.")).toBeVisible();
      expect(log.views.map(item => [item.method, item.path])).toEqual([["GET", "/api/graph/views"]]);
      // When the canvas is saved as "Harbour".
      await page.getByLabel("View name").fill("Harbour");
      await page.getByRole("button", {name: "Save as new view"}).click();
      // Then a new view is put with the canvas state and opened in the URL without being read back.
      await browserExpect(page.getByText("Saved view “Harbour”")).toBeVisible();
      const created = log.views[1];
      const id = /^\/api\/graph\/views\/([0-9a-f-]{36})$/.exec(created?.path ?? "")?.[1];
      expect(created?.method).toBe("PUT");
      expect(id).toBeTruthy();
      const body = created?.body as SavedBody;
      expect([body.name, body.expected_version]).toEqual(["Harbour", 0]);
      expect(body.state.nodes.map(node => node.id)).toEqual(TAN_CANVAS);
      expect(body.state.nodes.every(node => Number.isFinite(node.x) && Number.isFinite(node.y) && !node.pinned))
        .toBe(true);
      expect([body.state.hidden_types, body.state.hidden_link_types, body.state.hidden_ids]).toEqual([[], [], []]);
      await browserExpect.poll(async () => viewParam(await currentLocation(page))).toBe(id);
      await page.waitForTimeout(500);
      expect(log.views).toHaveLength(2);
      expect(slicesWith(log, {expand_id: null})).toEqual([]);
      // When the open view is updated.
      await page.getByRole("button", {name: "Update “Harbour”"}).click();
      // Then the same view is put at its version, still without a read or a slice.
      await browserExpect.poll(() => log.views.length).toBe(3);
      expect([log.views[2]?.method, log.views[2]?.path, (log.views[2]?.body as SavedBody).expected_version])
        .toEqual(["PUT", `/api/graph/views/${id}`, 1]);
      await page.waitForTimeout(500);
      expect(slicesWith(log, {expand_id: null})).toEqual([]);
      const updated = (log.views[2]?.body as SavedBody).state.nodes.map(node => node.id);
      // When the popover is opened again and the view is opened from it.
      await page.keyboard.press("Escape");
      await browserExpect(page.getByRole("button", {name: "Open view Harbour"})).toHaveCount(0);
      await page.getByRole("button", {name: "Saved views"}).click();
      await page.getByRole("button", {name: "Open view Harbour"}).click();
      // Then the listed view replaces the canvas with one slice and no read of the view.
      await browserExpect.poll(() => slicesWith(log, {expand_id: null}).length).toBe(1);
      expect(slicesWith(log, {expand_id: null})[0]?.body).toEqual({node_ids: updated, expand_id: null, drop_missing: true});
      await waitSettled(page);
      // When the view is deleted.
      await page.getByRole("button", {name: "Delete view Harbour"}).click();
      // Then it is deleted at its version, the toast names it as the server answered and the URL drops it.
      await browserExpect(page.getByText("Deleted view “Harbour (shown)”")).toBeVisible();
      await browserExpect.poll(async () => viewParam(await currentLocation(page))).toBeNull();
      await page.waitForTimeout(500);
      expect(log.views.map(item => [item.method, item.path])).toEqual([["GET", "/api/graph/views"],
        ["PUT", `/api/graph/views/${id}`], ["PUT", `/api/graph/views/${id}`], ["GET", "/api/graph/views"],
        ["DELETE", `/api/graph/views/${id}?expected_version=2`]]);
      expect(slicesWith(log, {expand_id: null})).toHaveLength(1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("opens ?view= with its nodes, pins and filters and drops nodes the reader no longer sees", async () => {
    // Given a saved view whose third entity the reader can no longer see.
    const saved = {id: "v1", name: "Harbour", version: 3, state: {nodes: [{id: "tan", x: -80, y: 0, pinned: true},
      {id: "ph1", x: 80, y: 0, pinned: false}, {id: "som", x: 0, y: 90, pinned: false}],
    viewport: {x: 0, y: 0, zoom: 1.5}, hidden_types: ["phone"], hidden_link_types: [], hidden_ids: []}};
    const api = graphApi({views: [saved], hidden: ["som"]});
    const {browser, page, errors, log} = await openGraph(code, "/graph?view=v1&qa=1", api);
    try {
      // Then the view is read and one slice replaces the canvas, without the hidden entity.
      await seeded(page, ["ph1", "tan"]);
      expect(log.views.map(item => [item.method, item.path])).toEqual([["GET", "/api/graph/views/v1"]]);
      expect(slicesWith(log, {expand_id: null}).map(slice => slice.body))
        .toEqual([{node_ids: ["tan", "ph1", "som"], expand_id: null, drop_missing: true}]);
      // And the pin and the hidden type are restored.
      const state = await hook(page);
      expect(state.pinnedIds).toEqual(["tan"]);
      expect(state.hiddenTypeIds).toEqual(["phone"]);
      expect(state.visibleNodeIds).toEqual(["tan"]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
    // Given a view id that does not exist.
    const missing = await openGraph(code, "/graph?view=nope&qa=1");
    try {
      // Then the page says so and loads nothing.
      await browserExpect(missing.page.getByText("That saved view could not be found.")).toBeVisible();
      expect(missing.log.slices).toEqual([]);
      expect(missing.errors).toEqual([]);
    } finally { await missing.browser.close(); }
  }, 60000);

  it("refreshes only the affected visible nodes on a record change", async () => {
    // Given Tan Wei Ming's canvas and a change, after the seed loads, deleting his surveillance link.
    let api: ReturnType<typeof graphApi> | undefined;
    api = graphApi({stream: feedAfterSeed(() => api?.log as GraphLog, () => {
      const links = api?.world.links ?? [];
      links.splice(links.findIndex(item => (item as {id: string}).id === "l1"), 1);
    }, [{kind: "link", id: "l1", operation: "deleted"}])});
    const deleted = await openGraph(code, "/graph?seed=tan&qa=1", api);
    try {
      await seeded(deleted.page, TAN_CANVAS);
      // Then one slice refreshes only the link's two ends, sorted.
      await browserExpect.poll(() => slicesWith(deleted.log, {expand_id: null}).length, {timeout: 20000}).toBe(1);
      expect(slicesWith(deleted.log, {expand_id: null})[0]?.body)
        .toEqual({node_ids: ["ph1", "tan"], expand_id: null, drop_missing: true});
      // And the link leaves while every node stays.
      await browserExpect.poll(async () => sorted((await hook(deleted.page)).linkIds)).toEqual(["l2", "l5"]);
      expect(sorted((await hook(deleted.page)).nodeIds)).toEqual(TAN_CANVAS);
      await deleted.page.waitForTimeout(800);
      expect(slicesWith(deleted.log, {expand_id: null})).toHaveLength(1);
      expect(deleted.errors).toEqual([]);
    } finally { await deleted.browser.close(); }
    // Given the same canvas and a change naming a link created off the canvas.
    let created: ReturnType<typeof graphApi> | undefined;
    created = graphApi({stream: feedAfterSeed(() => created?.log as GraphLog, () => {},
      [{kind: "link", id: "l9", operation: "created"}])});
    const offCanvas = await openGraph(code, "/graph?seed=tan&qa=1", created);
    try {
      await seeded(offCanvas.page, TAN_CANVAS);
      const order = (await hook(offCanvas.page)).nodeIds;
      // Then one slice refreshes every canvas node in canvas order.
      await browserExpect.poll(() => slicesWith(offCanvas.log, {expand_id: null}).length, {timeout: 20000}).toBe(1);
      expect(slicesWith(offCanvas.log, {expand_id: null})[0]?.body)
        .toEqual({node_ids: order, expand_id: null, drop_missing: true});
      await offCanvas.page.waitForTimeout(800);
      expect(slicesWith(offCanvas.log, {expand_id: null})).toHaveLength(1);
      expect(offCanvas.errors).toEqual([]);
    } finally { await offCanvas.browser.close(); }
  }, 60000);

  it("ignores the start-up restart of the change feed", async () => {
    // Given Tan Wei Ming's canvas and a change feed that stays open after its first head read.
    const {browser, page, errors, log} = await openGraph(code, "/graph?seed=tan&qa=1");
    try {
      await seeded(page, TAN_CANVAS);
      await browserExpect.poll(() => log.heads).toBe(1);
      await waitSettled(page);
      // Then the feed's start-up restart reloads nothing: the seed slice is the only one.
      await page.waitForTimeout(800);
      expect(log.slices).toHaveLength(1);
      expect(log.slices[0]?.body).toEqual({node_ids: ["tan"], expand_id: "tan", drop_missing: true});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("publishes the graph view snapshot", async () => {
    // Given Tan Wei Ming's canvas.
    const {browser, page, errors} = await openGraph(code, "/graph?seed=tan&qa=1");
    try {
      await seeded(page, TAN_CANVAS);
      // Then the co-pilot sees the visible canvas and the expansion highlight.
      type Snapshot = {graph: {highlight: {kind: string; ids: string[]} | null}};
      await browserExpect.poll(async () => (await currentView(page) as Snapshot | null)?.graph?.highlight?.kind)
        .toBe("expansion");
      const view = await currentView(page) as Snapshot & Record<string, unknown>;
      expect(sorted(view.graph.highlight?.ids ?? [])).toEqual(TAN_CANVAS);
      expect({...view, graph: {...view.graph, highlight: null}}).toEqual({view: "graph", title: "Graph",
        route: "/graph?seed=tan&qa=1", type_id: null, query: "", sort: null, order: null, page: 1, object_ids: [],
        focus_id: null, selection_ids: [], graph: {node_ids: TAN_CANVAS, link_ids: ["l1", "l2", "l5"],
          hidden_type_ids: [], hidden_link_type_ids: [], highlight: null}});
      // When phones are hidden.
      await page.getByRole("button", {name: "Filter entity types: 3 of 3 visible"}).click();
      await page.getByRole("checkbox", {name: /^Phone/}).click();
      // Then the snapshot names the hidden type and only the visible ids.
      await browserExpect.poll(async () => (await currentView(page) as {graph: unknown}).graph).toMatchObject({
        node_ids: ["org1", "tan"], link_ids: ["l5"], hidden_type_ids: ["phone"], hidden_link_type_ids: []});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("defines the test hook only with ?qa=1 and the server's qa", async () => {
    for (const path of ["/graph?seed=tan", "/graph?seed=tan&qa=1&qa-off=1"]) {
      // Given the graph opened without ?qa=1, or with it while the server reports no QA mode.
      const {browser, page, errors, log} = await openGraph(code, path);
      try {
        await browserExpect.poll(() => slicesWith(log, {expand_id: "tan"}).length, {timeout: 20000}).toBe(1);
        await page.waitForTimeout(800);
        // Then the hook is not defined.
        expect(await page.evaluate(() => typeof (window as unknown as Record<string, unknown>)["__ontographGraph"]))
          .toBe("undefined");
        expect(errors).toEqual([]);
      } finally { await browser.close(); }
    }
  }, 60000);

  it("registers graph commands after the URL load and runs them", async () => {
    // Given Tan Wei Ming's canvas loaded from the URL.
    const {browser, page, errors, log} = await openGraph(code, "/graph?seed=tan&qa=1");
    type Probe = Window & {__graphSearchesForTest: string[]; __graphSearchTimesForTest: number[];
      __graphCommandsForTest: Record<string, (...args: unknown[]) => unknown>};
    const run = (name: string, ...args: unknown[]) => page.evaluate(([command, values]) =>
      (window as unknown as Probe).__graphCommandsForTest[command]?.(...values), [name, args] as const);
    try {
      await seeded(page, TAN_CANVAS);
      // Then the commands were registered once, for the loaded search, after the seed slice answered.
      const searches = await page.evaluate(() => (window as unknown as Probe).__graphSearchesForTest);
      const times = await page.evaluate(() => (window as unknown as Probe).__graphSearchTimesForTest);
      expect(searches).toEqual(["?seed=tan&qa=1"]);
      expect(times[0] ?? 0).toBeGreaterThanOrEqual(slicesWith(log, {expand_id: "tan"})[0]?.at ?? Infinity);
      // When Dragon Shipping is expanded through the commands.
      expect(await run("expand", "org1")).toEqual({ok: true, message: "Expanded Dragon Shipping: added 1 new connection."});
      // Then one expansion added the vehicle.
      expect(slicesWith(log, {expand_id: "org1"})).toHaveLength(1);
      await seeded(page, [...TAN_CANVAS, "veh1"]);
      // When only people are shown, and then a filter that would hide everything is asked for.
      expect(await run("filterTypes", ["person"])).toEqual({ok: true, message: "Showing only: Person."});
      await browserExpect.poll(async () => (await hook(page)).visibleNodeIds).toEqual(["tan"]);
      expect(await run("filterTypes", ["text"])).toEqual({ok: false,
        message: "Filter would hide every entity on the canvas — left unchanged."});
      expect(sorted((await hook(page)).hiddenTypeIds)).toEqual(["organization", "phone", "vehicle"]);
      // When entities are selected, one of them off the canvas.
      expect(await run("select", ["tan", "org1", "nope"])).toEqual({ok: true,
        message: "Selected 2 entities on the canvas."});
      await browserExpect.poll(async () => (await hook(page)).selection).toEqual(["tan", "org1"]);
      expect(await run("select", ["nope"])).toEqual({ok: false, message: "None of those entities are on the canvas."});
      // When the path to Somchai Rattanakorn, not yet on the canvas, is asked for.
      expect(await run("findPath", "tan", "som")).toEqual({ok: true, message: "2 paths found: 2 hops each."});
      // Then he is added with one load and the paths are highlighted.
      expect(slicesWith(log, {expand_id: null}).map(slice => slice.body))
        .toEqual([{node_ids: [...TAN_CANVAS, "veh1", "som"], expand_id: null, drop_missing: true}]);
      await browserExpect.poll(async () => (await hook(page)).highlight?.kind).toBe("path");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);
});

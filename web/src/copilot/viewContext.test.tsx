import {renderToStaticMarkup} from "react-dom/server";
import {MemoryRouter} from "react-router";
import {afterEach, describe, expect, it, vi} from "vitest";
import {ViewContextProvider, createViewStore, useCurrentView, useViewContext} from "./viewContext";
import {
  MAX_VIEW_BYTES, VIEW_KINDS, VIEW_LABELS, normalizeView, suggestionListSchema, viewBadgeText, viewBytes,
  viewContextSchema,
} from "./viewContextContract";
import type {ViewContext, ViewSnapshot} from "./viewContextContract";

const {readFileSync} = await vi.importActual<{readonly readFileSync: (path: URL, encoding: "utf8") => string}>("node:fs");

const KEYS = ["view", "title", "route", "type_id", "query", "sort", "order", "page", "object_ids", "focus_id",
  "selection_ids", "graph"];
const bytes = (value: unknown) => new TextEncoder().encode(JSON.stringify(value)).length;
const ids = (prefix: string, count: number, length = 0) =>
  Array.from({length: count}, (_, index) => `${prefix}${index}`.padEnd(length, "x"));
const base = (): ViewContext => normalizeView({view: "graph", graph: {}}, "/graph");
const accepts = (change: (view: Record<string, unknown>) => void) => {
  const view = structuredClone(base()) as unknown as Record<string, unknown>;
  change(view);
  return viewContextSchema.safeParse(view).success;
};
const graphOf = (view: Record<string, unknown>) => view["graph"] as Record<string, unknown>;

afterEach(() => { vi.useRealTimers(); });

describe("the co-pilot view context", () => {
  it("lists the same view kinds and byte limit as the backend", () => {
    // Given the backend's view contract.
    const source = readFileSync(new URL("../../../src/harbor/view_contracts.py", import.meta.url), "utf8");
    const literal = /ViewKind = Literal\[([^\]]*)\]/.exec(source)?.[1] ?? "";
    const kinds = [...literal.matchAll(/"([^"]+)"/g)].map(match => match[1]);
    const limit = Number(/MAX_VIEW_BYTES: Final = (\d+)/.exec(source)?.[1]);
    // Then the client mirrors its view kinds in order and its byte limit.
    expect(kinds).toHaveLength(17);
    expect([...VIEW_KINDS]).toEqual(kinds);
    expect(MAX_VIEW_BYTES).toBe(limit);
    expect(MAX_VIEW_BYTES).toBe(16384);
  });

  it("normalizes a snapshot into the full ViewContext with defaults", () => {
    // Given the smallest snapshot.
    // When it is normalized for a route.
    const view = normalizeView({view: "dashboard"}, "/?tab=x");
    // Then every key is present, in the backend's order, with its default.
    expect(view).toEqual({view: "dashboard", title: "", route: "/?tab=x", type_id: null, query: "", sort: null,
      order: null, page: 1, object_ids: [], focus_id: null, selection_ids: [], graph: null});
    expect(Object.keys(view)).toEqual(KEYS);
    expect(viewContextSchema.parse(view)).toEqual(view);
    // And a graph snapshot gets every graph key too.
    const graph = normalizeView({view: "graph", graph: {node_ids: ["a"], highlight: {kind: "seed"}}}, "/graph");
    expect(graph.graph).toEqual({node_ids: ["a"], link_ids: [], hidden_type_ids: [], hidden_link_type_ids: [],
      highlight: {kind: "seed", ids: []}});
    expect(Object.keys(graph.graph ?? {})).toEqual(["node_ids", "link_ids", "hidden_type_ids", "hidden_link_type_ids",
      "highlight"]);
  });

  it("never sends keys the backend forbids", () => {
    // Given a snapshot carrying runtime keys the backend does not accept.
    const snapshot = {view: "graph", available_actions: ["navigate"], foo: 1,
      graph: {node_ids: ["a"], extra: true, highlight: {kind: "path", ids: ["a"], extra: 1}}} as unknown as ViewSnapshot;
    // When it is normalized.
    const view = normalizeView(snapshot, "/graph");
    // Then only the twelve backend keys remain, also inside the graph and its highlight.
    expect(Object.keys(view)).toEqual(KEYS);
    expect(Object.keys(view.graph ?? {})).not.toContain("extra");
    expect(Object.keys(view.graph?.highlight ?? {})).toEqual(["kind", "ids"]);
    // And the schema rejects every unknown key.
    expect(accepts(view => { view["available_actions"] = []; })).toBe(false);
    expect(accepts(view => { view["foo"] = 1; })).toBe(false);
    expect(accepts(view => { graphOf(view)["extra"] = true; })).toBe(false);
    expect(accepts(view => { graphOf(view)["highlight"] = {kind: "seed", ids: [], extra: 1}; })).toBe(false);
    expect(accepts(() => undefined)).toBe(true);
  });

  it("mirrors the backend limits in code points", () => {
    // Given a valid view.
    // Then text lengths count code points, as pydantic does.
    expect(accepts(view => { view["title"] = "x".repeat(121); })).toBe(false);
    expect(accepts(view => { view["title"] = "😀".repeat(120); })).toBe(true);
    expect(accepts(view => { view["title"] = "a\u0000b"; })).toBe(false);
    expect(accepts(view => { view["route"] = "r".repeat(301); })).toBe(false);
    expect(accepts(view => { view["query"] = "q".repeat(201); })).toBe(false);
    expect(accepts(view => { view["sort"] = ""; })).toBe(false);
    expect(accepts(view => { view["sort"] = "s".repeat(81); })).toBe(false);
    // And ids are 1 to 80 code points without NUL.
    expect(accepts(view => { view["type_id"] = "a".repeat(80); })).toBe(true);
    expect(accepts(view => { view["type_id"] = "a".repeat(81); })).toBe(false);
    expect(accepts(view => { view["focus_id"] = "a\u0000"; })).toBe(false);
    expect(accepts(view => { view["focus_id"] = ""; })).toBe(false);
    // And every list has the backend's cap.
    expect(accepts(view => { view["selection_ids"] = ids("s", 10); })).toBe(true);
    expect(accepts(view => { view["selection_ids"] = ids("s", 11); })).toBe(false);
    expect(accepts(view => { view["object_ids"] = ids("o", 50); })).toBe(true);
    expect(accepts(view => { view["object_ids"] = ids("o", 51); })).toBe(false);
    expect(accepts(view => { graphOf(view)["node_ids"] = ids("n", 151); })).toBe(false);
    expect(accepts(view => { graphOf(view)["link_ids"] = ids("l", 301); })).toBe(false);
    expect(accepts(view => { graphOf(view)["hidden_type_ids"] = ids("t", 21); })).toBe(false);
    expect(accepts(view => { graphOf(view)["hidden_link_type_ids"] = ids("k", 41); })).toBe(false);
    expect(accepts(view => { graphOf(view)["highlight"] = {kind: "path", ids: ids("h", 21)}; })).toBe(false);
    expect(accepts(view => { graphOf(view)["highlight"] = {kind: "path", ids: ids("h", 20)}; })).toBe(true);
    // And the page, order and view kind are checked.
    for (const page of [0, 10001, 1.5]) expect(accepts(view => { view["page"] = page; })).toBe(false);
    expect(accepts(view => { view["page"] = 10000; })).toBe(true);
    expect(accepts(view => { view["order"] = "up"; })).toBe(false);
    expect(accepts(view => { view["view"] = "unknown"; })).toBe(false);
    expect(accepts(view => { graphOf(view)["highlight"] = {kind: "glow", ids: []}; })).toBe(false);
  });

  it("clips text, drops invalid ids and caps every list", () => {
    // Given a snapshot with long text, NUL characters, invalid ids and overlong lists.
    const snapshot = {
      view: "entities.list", title: `T\u0000${"x".repeat(200)}`, query: "q".repeat(250), sort: "\u0000",
      order: "up", page: 3.7, type_id: "a".repeat(81), focus_id: "",
      object_ids: ["ok", "", "b\u0000", "x".repeat(81), "ok", ...ids("o", 60)],
      selection_ids: ids("s", 12),
      graph: {node_ids: ids("n", 200), link_ids: ids("l", 400), hidden_type_ids: ids("t", 30),
        hidden_link_type_ids: ids("k", 50), highlight: {kind: "expansion", ids: ids("h", 30)}},
    } as unknown as ViewSnapshot;
    // When it is normalized for an overlong route.
    const view = normalizeView(snapshot, `/${"r".repeat(400)}`);
    // Then text loses NUL and is clipped, and invalid scalars fall back to their defaults.
    expect(view.title).toBe(`T${"x".repeat(119)}`);
    expect(view.query).toBe("q".repeat(200));
    expect(view.route).toBe(`/${"r".repeat(299)}`);
    expect(view.sort).toBeNull();
    expect(view.order).toBeNull();
    expect(view.page).toBe(3);
    expect(view.type_id).toBeNull();
    expect(view.focus_id).toBeNull();
    // And invalid ids are dropped in order, duplicates kept, before each list is capped.
    expect(view.object_ids).toEqual(["ok", "ok", ...ids("o", 48)]);
    expect(view.selection_ids).toEqual(ids("s", 10));
    expect(view.graph?.node_ids).toEqual(ids("n", 150));
    expect(view.graph?.link_ids).toEqual(ids("l", 300));
    expect(view.graph?.hidden_type_ids).toEqual(ids("t", 20));
    expect(view.graph?.hidden_link_type_ids).toEqual(ids("k", 40));
    expect(view.graph?.highlight).toEqual({kind: "expansion", ids: ids("h", 20)});
    expect(viewContextSchema.safeParse(view).success).toBe(true);
    // And code points are clipped whole, the page is clamped, and odd graph parts fall back.
    expect(normalizeView({view: "graph", title: "😀".repeat(130)}, "/").title).toBe("😀".repeat(120));
    expect(normalizeView({view: "graph", sort: `s\u0000${"t".repeat(90)}`}, "/").sort).toBe(`s${"t".repeat(79)}`);
    for (const [page, expected] of [[0, 1], [-4, 1], [20000, 10000], [Number.NaN, 1], [Number.POSITIVE_INFINITY, 1]]) {
      expect(normalizeView({view: "dashboard", page}, "/").page).toBe(expected);
    }
    expect(normalizeView({view: "graph", graph: null}, "/").graph).toBeNull();
    const odd = {view: "graph", graph: {highlight: {kind: "glow", ids: ["a"]}}} as unknown as ViewSnapshot;
    expect(normalizeView(odd, "/").graph?.highlight).toBeNull();
    expect(normalizeView({view: "review", order: "desc", sort: "name"}, "/").order).toBe("desc");
  });

  it("refuses a snapshot whose view kind the backend does not know", () => {
    // Given a snapshot cast past the ViewSnapshot type with an unknown view kind.
    const bogus = {view: "bogus", title: "T"} as unknown as ViewSnapshot;
    // When it is normalized.
    // Then normalizeView throws instead of producing a view the backend would refuse with 422.
    expect(() => normalizeView(bogus, "/")).toThrow(TypeError);
    // And a screen that registers it inside the provider still renders, with no view published.
    function Screen() {
      useViewContext(bogus);
      return <output>{String(useCurrentView())}</output>;
    }
    const markup = renderToStaticMarkup(
      <MemoryRouter><ViewContextProvider><Screen /></ViewContextProvider></MemoryRouter>);
    expect(markup).toBe("<output>null</output>");
  });

  it("trims the longest-prefix lists until the view fits 16384 bytes", () => {
    // Given 150 node ids and 300 link ids of 80 characters each, far over the byte limit.
    const nodes = ids("node-", 150, 80), links = ids("link-", 300, 80);
    // When the view is normalized.
    const view = normalizeView({view: "graph", graph: {node_ids: nodes, link_ids: links}}, "/graph");
    // Then it fits, the nodes are intact and the links are the longest prefix that fits.
    expect(viewBytes(view)).toBe(bytes(view));
    expect(bytes(view)).toBeLessThanOrEqual(MAX_VIEW_BYTES);
    expect(view.graph?.node_ids).toEqual(nodes);
    const kept = view.graph?.link_ids.length ?? 0;
    expect(kept).toBeGreaterThan(0);
    expect(view.graph?.link_ids).toEqual(links.slice(0, kept));
    const oneMore = {...view, graph: {...view.graph, link_ids: links.slice(0, kept + 1)}};
    expect(bytes(oneMore)).toBeGreaterThan(MAX_VIEW_BYTES);
    expect(viewContextSchema.safeParse(view).success).toBe(true);
    // And without links, the nodes are trimmed before the object ids.
    const objects = ids("object-", 50, 80);
    const crowded = normalizeView({view: "graph", object_ids: objects, graph: {node_ids: nodes}}, "/graph");
    expect(bytes(crowded)).toBeLessThanOrEqual(MAX_VIEW_BYTES);
    expect(crowded.object_ids).toEqual(objects);
    expect(crowded.graph?.node_ids.length).toBeLessThan(150);
    expect(crowded.graph?.node_ids).toEqual(nodes.slice(0, crowded.graph?.node_ids.length));
    // And a view that fits is left unchanged.
    const small = normalizeView({view: "graph", graph: {node_ids: nodes.slice(0, 10), link_ids: links.slice(0, 10)}}, "/graph");
    expect(small.graph?.node_ids).toEqual(nodes.slice(0, 10));
    expect(small.graph?.link_ids).toEqual(links.slice(0, 10));
  });

  it("publishes the current view 300 ms after the last change", () => {
    // Given a store on fake timers with one listener.
    vi.useFakeTimers();
    const store = createViewStore(300, {set: (run, ms) => setTimeout(run, ms),
      clear: handle => { clearTimeout(handle as ReturnType<typeof setTimeout>); }});
    let published = 0;
    const unsubscribe = store.subscribe(() => { published += 1; });
    const view = (title: string): ViewContext => normalizeView({view: "graph", title}, "/graph");
    const first = Symbol("first"), second = Symbol("second"), third = Symbol("third");
    // When a first screen registers its view.
    store.register(first, view("A"));
    // Then nothing is published before 300 ms, and the view is published once at 300 ms.
    vi.advanceTimersByTime(299);
    expect(store.getSnapshot()).toBeNull();
    expect(published).toBe(0);
    vi.advanceTimersByTime(1);
    expect(store.getSnapshot()?.title).toBe("A");
    expect(store.getSnapshot()).toBe(store.getSnapshot());
    expect(published).toBe(1);
    // When a later-mounted screen registers and changes its view after 200 ms.
    store.register(second, view("B"));
    vi.advanceTimersByTime(200);
    store.register(second, view("B2"));
    // Then the timer restarts from the change.
    vi.advanceTimersByTime(200);
    expect(store.getSnapshot()?.title).toBe("A");
    vi.advanceTimersByTime(100);
    expect(store.getSnapshot()?.title).toBe("B2");
    expect(published).toBe(2);
    // When the same screen re-registers an identical view midway.
    store.register(second, view("B3"));
    vi.advanceTimersByTime(200);
    store.register(second, view("B3"));
    // Then the timer is not restarted.
    vi.advanceTimersByTime(100);
    expect(store.getSnapshot()?.title).toBe("B3");
    expect(published).toBe(3);
    // When the earlier screen re-registers a new view.
    store.register(first, view("A2"));
    // Then the latest mounted registration still wins and nothing is published.
    vi.advanceTimersByTime(400);
    expect(store.getSnapshot()?.title).toBe("B3");
    expect(published).toBe(3);
    // When the latest screen unmounts.
    store.unregister(second);
    // Then the view falls back to the earlier one after 300 ms.
    vi.advanceTimersByTime(299);
    expect(store.getSnapshot()?.title).toBe("B3");
    vi.advanceTimersByTime(1);
    expect(store.getSnapshot()?.title).toBe("A2");
    expect(published).toBe(4);
    // When the last screen unmounts too.
    store.unregister(first);
    vi.advanceTimersByTime(300);
    // Then there is no view.
    expect(store.getSnapshot()).toBeNull();
    expect(published).toBe(5);
    // When a screen mounts and unmounts before its view settles.
    store.register(third, view("C"));
    vi.advanceTimersByTime(100);
    store.unregister(third);
    vi.advanceTimersByTime(500);
    // Then nothing is published.
    expect(store.getSnapshot()).toBeNull();
    expect(published).toBe(5);
    // When the listener unsubscribes.
    unsubscribe();
    store.register(third, view("D"));
    vi.advanceTimersByTime(300);
    // Then it is not called again, though the view settles.
    expect(store.getSnapshot()?.title).toBe("D");
    expect(published).toBe(5);
  });

  it("is a no-op outside the provider", () => {
    // Given a component that registers a view and reads the current one, with no provider and no router.
    function Screen() {
      useViewContext({view: "graph"});
      return <output>{String(useCurrentView())}</output>;
    }
    // When it renders.
    // Then it renders without throwing and sees no view.
    expect(renderToStaticMarkup(<Screen />)).toBe("<output>null</output>");
  });

  it("labels the badge with the view and its entity count", () => {
    // Given the D4 labels.
    expect(VIEW_LABELS).toEqual({dashboard: "Dashboard", "entities.list": "Entities", "entities.detail": "Entity",
      "entities.compare": "Compare", graph: "Graph", review: "Review", sources: "Sources", "sources.detail": "Source document",
      data: "Data", insights: "Summaries & dashboards", hypotheses: "Hypotheses", automation: "Automation", schema: "Schema",
      "admin.org": "Org chart", "admin.users": "Users", "admin.team": "Team setup", "settings.ai": "Organisation AI"});
    // Then the badge counts graph nodes for a graph view and object ids otherwise.
    expect(viewBadgeText(normalizeView({view: "graph", object_ids: ["x"], graph: {node_ids: ids("n", 12)}}, "/"))).toBe(
      "Graph · 12 entities");
    expect(viewBadgeText(normalizeView({view: "entities.detail", object_ids: ["p1"]}, "/"))).toBe("Entity · 1 entity");
    expect(viewBadgeText(normalizeView({view: "dashboard"}, "/"))).toBe("Dashboard");
    expect(viewBadgeText(normalizeView({view: "entities.list", object_ids: ["a", "b", "c"]}, "/"))).toBe("Entities · 3 entities");
    expect(viewBadgeText(normalizeView({view: "graph", object_ids: ["a"], graph: {}}, "/"))).toBe("Graph");
  });

  it("parses suggestion lists of at most four", () => {
    // Given suggestion lists of four and five items.
    const item = {label: "Open the graph", action: "navigate", params: {route: "/graph", ids: ["a", "b"]}};
    // Then four parse and five are rejected, as are empty and overlong labels.
    expect(suggestionListSchema.parse({items: [item, item, item, item]}).items).toHaveLength(4);
    expect(suggestionListSchema.safeParse({items: [item, item, item, item, item]}).success).toBe(false);
    expect(suggestionListSchema.safeParse({items: [{...item, label: ""}]}).success).toBe(false);
    expect(suggestionListSchema.safeParse({items: [{...item, label: "x".repeat(81)}]}).success).toBe(false);
    expect(suggestionListSchema.safeParse({items: [{...item, params: {n: 1}}]}).success).toBe(false);
  });
});

import type {KyInstance} from "ky";
import {describe, expect, it} from "vitest";
import {
  MAX_CANVAS, MAX_HOPS, analyzePath, deleteView, graphAnalysisSchema, graphSliceSchema, isNotFound, listViews, loadSlice,
  readView, saveView,
} from "./graphApi";

type Call = {readonly method: string; readonly url: unknown; readonly options: unknown};

function fakeKy(answer: unknown): {readonly api: KyInstance; readonly calls: Call[]} {
  const calls: Call[] = [];
  const respond = (method: string) => (url: unknown, options?: unknown) => {
    calls.push({method, url, options});
    return {json: async () => answer};
  };
  const api = {post: respond("post"), get: respond("get"), put: respond("put"), delete: respond("delete"),
    patch: respond("patch")} as unknown as KyInstance;
  return {api, calls};
}

const view = {id: "v1", name: "Harbour", version: 2, state: {nodes: [{id: "tan", x: 1, y: 2, pinned: true}],
  viewport: {x: 0, y: 0, zoom: 1}, hidden_types: [], hidden_link_types: [], hidden_ids: []}};

describe("the graph API", () => {
  it("parses a slice as the server sends it and defaults degrees and source labels", () => {
    // Given a slice with the server's extra record keys and no degrees or source labels.
    const raw = {
      objects: [{id: "tan", type_id: "person", type_version: 1, name: "Tan Wei Ming", version: 3, properties: {age: 44},
        name_source_id: "seed-ica", property_sources: {}}],
      links: [{id: "l1", type_id: "uses", type_version: 2, source_id: "tan", target_id: "ph1", version: 1,
        evidence_ids: ["e1"], metadata: {sourceDate: "2025-06-10", securityLevel: 4}, data_source_id: "seed-cnb"},
      {id: "l2", type_id: "uses", source_id: "tan", target_id: "ph2"}],
      link_types: [{id: "uses", version: 2, label: "Uses", directional: false, allowed_pairs: [], metadata: {}},
        {id: "owns", label: "Owns"}],
      truncated: true,
      link_violations: {l1: []},
      statuses: {uses: "deprecated"},
    };
    // When it is parsed.
    const slice = graphSliceSchema.parse(raw);
    // Then only the fields the graph uses remain, with their defaults.
    expect(slice).toEqual({
      objects: [{id: "tan", type_id: "person", name: "Tan Wei Ming"}],
      links: [{id: "l1", type_id: "uses", type_version: 2, source_id: "tan", target_id: "ph1",
        metadata: {sourceDate: "2025-06-10", securityLevel: 4}, data_source_id: "seed-cnb"},
      {id: "l2", type_id: "uses", type_version: 1, source_id: "tan", target_id: "ph2", metadata: {}, data_source_id: ""}],
      link_types: [{id: "uses", version: 2, label: "Uses", directional: false},
        {id: "owns", version: 1, label: "Owns", directional: false}],
      truncated: true, degrees: {}, source_labels: {},
    });
    // And degrees and source labels are kept when sent.
    const labelled = graphSliceSchema.parse({...raw, truncated: undefined, degrees: {tan: 7},
      source_labels: {"seed-cnb": "CNB Surveillance"}});
    expect([labelled.truncated, labelled.degrees, labelled.source_labels])
      .toEqual([false, {tan: 7}, {"seed-cnb": "CNB Surveillance"}]);
    expect(() => graphSliceSchema.parse({...raw, degrees: {tan: -1}})).toThrow();
  });

  it("parses an analysis with or without paths", () => {
    // Given a no-path answer as dumped today and a found answer with every minimal path.
    const none = graphAnalysisSchema.parse({status: "no_path", path_ids: [], edge_ids: [], common_ids: [],
      common_truncated: false, max_hops: 6, visited: 1, graph_complete: true});
    const found = graphAnalysisSchema.parse({status: "found", path_ids: ["tan", "ph1", "som"], edge_ids: ["l1", "l3"],
      common_ids: ["ph1"], common_truncated: false, max_hops: 6, visited: 6, graph_complete: true,
      paths: [{path_ids: ["tan", "ph1", "som"], edge_ids: ["l1", "l3"]}], paths_truncated: true});
    // Then the paths default to none and are kept when sent.
    expect(none).toEqual({status: "no_path", path_ids: [], edge_ids: [], paths: [], paths_truncated: false, max_hops: 6,
      visited: 1, graph_complete: true});
    expect(found.paths).toEqual([{path_ids: ["tan", "ph1", "som"], edge_ids: ["l1", "l3"]}]);
    expect(found.paths_truncated).toBe(true);
    expect(() => graphAnalysisSchema.parse({status: "lost", max_hops: 6, visited: 1, graph_complete: true})).toThrow();
  });

  it("sends one slice request with drop_missing and the analyze body with six hops undirected", async () => {
    // Given a client that records its calls.
    const slices = fakeKy({objects: [], links: [], link_types: [], truncated: false});
    const analyses = fakeKy({status: "no_path", max_hops: 6, visited: 1, graph_complete: true});
    const signal = new AbortController().signal;
    const body = {node_ids: ["org1", "tan"], expand_id: "tan", drop_missing: true} as const;
    // When a slice and a path are asked for.
    await loadSlice(slices.api, body, signal);
    await analyzePath(analyses.api, "tan", "som", signal);
    // Then each is one POST with the exact body.
    expect(MAX_CANVAS).toBe(100);
    expect(MAX_HOPS).toBe(6);
    expect(slices.calls).toEqual([{method: "post", url: "graph", options: {json: body, signal}}]);
    expect(analyses.calls).toEqual([{method: "post", url: "graph/analyze", options: {
      json: {source_id: "tan", target_id: "som", max_hops: 6, follow_direction: false}, signal}}]);
  });

  it("reads, saves and deletes saved views by encoded id and tells a 404 apart", async () => {
    // Given clients that answer a saved view.
    const listed = fakeKy([view]);
    const single = fakeKy(view);
    const state = view.state;
    // When the views are listed, read, saved and deleted.
    expect(await listViews(listed.api)).toEqual([view]);
    expect(await readView(single.api, "a/b")).toEqual(view);
    expect(await saveView(single.api, "a/b", {name: "Harbour", expected_version: 1, state})).toEqual(view);
    expect(await deleteView(single.api, "a/b", 2)).toEqual(view);
    // Then each names the view by its encoded id and deletion sends the expected version.
    expect(listed.calls.map(call => [call.method, call.url])).toEqual([["get", "graph/views"]]);
    expect(single.calls.map(call => [call.method, call.url])).toEqual([["get", "graph/views/a%2Fb"],
      ["put", "graph/views/a%2Fb"], ["delete", "graph/views/a%2Fb"]]);
    expect(single.calls[1]?.options).toMatchObject({json: {name: "Harbour", expected_version: 1, state}});
    expect(single.calls[2]?.options).toMatchObject({searchParams: {expected_version: 2}});
    // And only a 404 response counts as not found.
    expect(isNotFound({response: new Response(null, {status: 404})})).toBe(true);
    expect(isNotFound({response: new Response(null, {status: 409})})).toBe(false);
    expect(isNotFound({response: {status: 404}})).toBe(false);
    expect(isNotFound(new Error("Not found"))).toBe(false);
    expect(isNotFound(null)).toBe(false);
  });
});

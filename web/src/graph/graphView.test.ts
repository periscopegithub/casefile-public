import {describe, expect, it} from "vitest";
import {normalizeView} from "../copilot/viewContextContract";
import {GRAPH_TITLE, graphViewSnapshot} from "./graphView";

const range = (prefix: string, count: number) =>
  Array.from({length: count}, (_, index) => `${prefix}${String(index).padStart(3, "0")}`);

describe("the graph view snapshot", () => {
  it("builds the graph snapshot from the visible canvas", () => {
    // Given the visible canvas after a seed expansion with a card open.
    const snapshot = graphViewSnapshot({nodeIds: ["org1", "ph1", "tan"], linkIds: ["l1", "l5"], selection: ["tan"],
      hiddenTypeIds: ["vehicle"], hiddenLinkTypeIds: ["owns"],
      highlight: {kind: "expansion", nodeIds: ["tan", "org1", "ph1"], linkIds: []}, focusId: "tan"});
    // Then the snapshot names the graph view, its ids and the top highlight.
    expect(GRAPH_TITLE).toBe("Graph");
    expect(snapshot).toEqual({view: "graph", title: "Graph", object_ids: [], focus_id: "tan", selection_ids: ["tan"],
      graph: {node_ids: ["org1", "ph1", "tan"], link_ids: ["l1", "l5"], hidden_type_ids: ["vehicle"],
        hidden_link_type_ids: ["owns"], highlight: {kind: "expansion", ids: ["tan", "org1", "ph1"]}}});
    // And it normalizes to the D12 view context in its key order.
    expect(JSON.stringify(normalizeView(snapshot, "/graph?seed=tan"))).toBe(JSON.stringify({view: "graph",
      title: "Graph", route: "/graph?seed=tan", type_id: null, query: "", sort: null, order: null, page: 1,
      object_ids: [], focus_id: "tan", selection_ids: ["tan"], graph: {node_ids: ["org1", "ph1", "tan"],
        link_ids: ["l1", "l5"], hidden_type_ids: ["vehicle"], hidden_link_type_ids: ["owns"],
        highlight: {kind: "expansion", ids: ["tan", "org1", "ph1"]}}}));
    // And with no highlight and no card both are null.
    const quiet = graphViewSnapshot({nodeIds: [], linkIds: [], selection: [], hiddenTypeIds: [], hiddenLinkTypeIds: [],
      highlight: null, focusId: null});
    expect(quiet).toEqual({view: "graph", title: "Graph", object_ids: [], focus_id: null, selection_ids: [],
      graph: {node_ids: [], link_ids: [], hidden_type_ids: [], hidden_link_type_ids: [], highlight: null}});
  });

  it("keeps at most 150 node ids, 300 link ids, 20 hidden types, 40 hidden link types, 20 highlight ids and 10 selected", () => {
    // Given more of everything than D12 allows.
    const nodes = range("n", 200), links = range("l", 400), types = range("t", 30), linkTypes = range("k", 50);
    const selection = range("n", 12), path = range("n", 30);
    // When the snapshot is built.
    const snapshot = graphViewSnapshot({nodeIds: nodes, linkIds: links, selection, hiddenTypeIds: types,
      hiddenLinkTypeIds: linkTypes, highlight: {kind: "path", nodeIds: path, linkIds: links}, focusId: null});
    // Then each list keeps its first ids up to its limit.
    expect(snapshot.graph?.node_ids).toEqual(nodes.slice(0, 150));
    expect(snapshot.graph?.link_ids).toEqual(links.slice(0, 300));
    expect(snapshot.graph?.hidden_type_ids).toEqual(types.slice(0, 20));
    expect(snapshot.graph?.hidden_link_type_ids).toEqual(linkTypes.slice(0, 40));
    expect(snapshot.graph?.highlight).toEqual({kind: "path", ids: path.slice(0, 20)});
    expect(snapshot.selection_ids).toEqual(selection.slice(0, 10));
  });
});

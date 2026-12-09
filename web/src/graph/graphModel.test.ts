import {describe, expect, it} from "vitest";
import {presentationSchema} from "../api/contracts";
import type {Presentation} from "../api/contracts";
import {feedEntrySchema} from "../changeContracts";
import {graphAnalysisSchema, graphSliceSchema} from "./graphApi";
import type {GraphLinkType} from "./graphApi";
import {
  DEFAULT_COLOR, DEFAULT_ICON, EMPTY_GRAPH, NO_HIGHLIGHTS, canvasDegree, collapseTargets, endId, linkLabel, linkTypeRows,
  linkVisible, liveRequest, mergeSlice, nodeVisible, pathHighlight, shownCount, toDraftObject, toLink, toNode, togglePinned,
  topHighlight, typeRows, viewState, withoutNodes,
} from "./graphModel";
import type {GraphData, GraphLink, GraphNode, Highlights} from "./graphModel";

const shown = (label: string, color: string, icon: string) => ({label, plural: `${label}s`, category: "object",
  color, icon, columns: [], search_fields: ["name"], display_field: "name"});
const presentation: Presentation = presentationSchema.parse({
  object_types: {person: shown("Person", "#3b82f6", "User"), phone: shown("Phone", "#10b981", "Phone"),
    organization: shown("Organization", "#f97316", "Building"), vehicle: shown("Vehicle", "#f59e0b", "Car")},
  link_types: {uses: {label: "USES"}, owns: {label: "OWNS"}},
});

const linkTypes: GraphLinkType[] = [
  {id: "uses", version: 1, label: "Uses", directional: false},
  {id: "associated_with", version: 1, label: "Associated with", directional: false},
  {id: "registered_to", version: 1, label: "Registered to v1", directional: false},
  {id: "registered_to", version: 2, label: "Registered to", directional: true},
];

const sliceOf = (objects: readonly (readonly [string, string, string])[],
  links: readonly (readonly [string, string, string, string])[], truncated = false) => graphSliceSchema.parse({
  objects: objects.map(([id, type_id, name]) => ({id, type_id, name})),
  links: links.map(([id, type_id, source_id, target_id]) => ({id, type_id, type_version: 1, source_id, target_id,
    metadata: {}, data_source_id: "seed-spf"})),
  link_types: linkTypes, truncated});

const node = (id: string, typeId: string, extra: Partial<GraphNode> = {}): GraphNode =>
  ({id, typeId, label: id.toUpperCase(), color: "#3b82f6", icon: "User", ...extra});
const edge = (id: string, typeId: string, source: string, target: string): GraphLink => ({id, typeId, label: typeId,
  directional: false, source, target, sourceId: source, targetId: target, dataSourceId: "seed-spf", sourceDate: null,
  securityLevel: null, reference: null});
const ids = (items: readonly {readonly id: string}[]) => items.map(item => item.id);

const entry = (records: readonly {readonly kind: string; readonly id: string; readonly operation: string}[],
  more = false) => feedEntrySchema.parse({at: "2026-11-24T09:00:00Z", actor: "reviewer-a",
  cause: {kind: "proposal", id: "p1"}, topics: ["records"], records, more_records: more});

describe("the graph model", () => {
  it("maps a slice to nodes and links with presentation colours, icons, labels and direction", () => {
    // Given a slice with a known and an unknown type and links of three kinds.
    const slice = graphSliceSchema.parse({
      objects: [{id: "tan", type_id: "person", name: "Tan Wei Ming"}, {id: "v1", type_id: "vessel", name: "Sea Star"}],
      links: [
        {id: "l1", type_id: "uses", type_version: 1, source_id: "tan", target_id: "ph1", data_source_id: "seed-cnb",
          metadata: {sourceDate: "2025-06-10", securityLevel: 4, reference: "CNB-SUR-2025-0090"}},
        {id: "l2", type_id: "registered_to", type_version: 3, source_id: "v1", target_id: "org1",
          metadata: {sourceDate: "10 June 2025", securityLevel: "4", reference: ""}},
        {id: "l3", type_id: "unknown", type_version: 1, source_id: "v1", target_id: "tan", metadata: {securityLevel: 2.5}},
        {id: "l4", type_id: "registered_to", type_version: 1, source_id: "v1", target_id: "tan"},
      ],
      link_types: linkTypes,
    });
    // When the slice is mapped.
    const [tan, vessel] = slice.objects;
    const [l1, l2, l3, l4] = slice.links;
    if (!tan || !vessel || !l1 || !l2 || !l3 || !l4) throw new Error("fixture");
    // Then nodes take the presentation colour and icon, or the D14 defaults for an unknown type.
    expect(DEFAULT_COLOR).toBe("#6b7280");
    expect(DEFAULT_ICON).toBe("Circle");
    expect(toNode(tan, presentation)).toEqual({id: "tan", typeId: "person", label: "Tan Wei Ming", color: "#3b82f6",
      icon: "User"});
    expect(toNode(vessel, presentation)).toEqual({id: "v1", typeId: "vessel", label: "Sea Star", color: "#6b7280",
      icon: "Circle"});
    expect(toNode(tan, null)).toEqual({id: "tan", typeId: "person", label: "Tan Wei Ming", color: "#6b7280",
      icon: "Circle"});
    // And link labels come from the presentation, then the slice's latest version, then the id.
    expect(linkLabel("uses", presentation, slice.link_types)).toBe("USES");
    expect(linkLabel("uses", null, slice.link_types)).toBe("Uses");
    expect(linkLabel("registered_to", presentation, slice.link_types)).toBe("Registered to");
    expect(linkLabel("unknown", presentation, slice.link_types)).toBe("unknown");
    // And links carry direction by version, the source and the seed metadata only when well formed.
    expect(toLink(l1, presentation, slice.link_types)).toEqual({id: "l1", typeId: "uses", label: "USES",
      directional: false, source: "tan", target: "ph1", sourceId: "tan", targetId: "ph1", dataSourceId: "seed-cnb",
      sourceDate: "2025-06-10", securityLevel: 4, reference: "CNB-SUR-2025-0090"});
    expect(toLink(l2, presentation, slice.link_types)).toEqual({id: "l2", typeId: "registered_to",
      label: "Registered to", directional: true, source: "v1", target: "org1", sourceId: "v1", targetId: "org1",
      dataSourceId: "", sourceDate: null, securityLevel: null, reference: null});
    expect(toLink(l3, presentation, slice.link_types)).toMatchObject({label: "unknown", directional: false,
      securityLevel: null});
    expect(toLink(l4, presentation, slice.link_types).directional).toBe(false);
    // And an end is read the same as an id or as the node d3 puts in its place.
    expect(endId("tan")).toBe("tan");
    expect(endId(node("tan", "person"))).toBe("tan");
  });

  it("merges a slice into the canvas keeping node objects and dropping requested ids the reader no longer sees", () => {
    // Given a canvas loaded from Tan Wei Ming's expansion, with d3 positions.
    const first = mergeSlice(EMPTY_GRAPH, sliceOf([["ph1", "phone", "+65 8777 8888"], ["ph2", "phone", "+66 81"],
      ["tan", "person", "Tan Wei Ming"]], [["l1", "uses", "tan", "ph1"], ["l2", "uses", "tan", "ph2"]]), ["tan"],
    presentation);
    expect(first.changed).toBe(true);
    expect([...first.added].sort()).toEqual(["ph1", "ph2", "tan"]);
    expect(ids(first.data.nodes)).toEqual(["ph1", "ph2", "tan"]);
    const tan = first.data.nodes.find(item => item.id === "tan");
    const l1 = first.data.links.find(item => item.id === "l1");
    if (!tan || !l1) throw new Error("fixture");
    tan.x = 10;
    // When Tan and the second phone are asked for again and the phone is no longer readable.
    const second = mergeSlice(first.data, sliceOf([["tan", "person", "Tan W. M."]], [["l1", "uses", "tan", "ph1"]]),
      ["ph2", "tan"], presentation);
    // Then the phone and its link leave, Tan keeps its node object and position, and the other link is kept.
    expect(second.changed).toBe(true);
    expect(second.data).not.toBe(first.data);
    expect([...second.removed]).toEqual(["ph2"]);
    expect(second.added).toEqual([]);
    expect(ids(second.data.nodes)).toEqual(["ph1", "tan"]);
    expect(second.data.nodes.find(item => item.id === "tan")).toBe(tan);
    expect(tan.label).toBe("Tan W. M.");
    expect(tan.x).toBe(10);
    expect(ids(second.data.links)).toEqual(["l1"]);
    expect(second.data.links[0]).toBe(l1);
    // When the same answer arrives again.
    const third = mergeSlice(second.data, sliceOf([["tan", "person", "Tan W. M."]], [["l1", "uses", "tan", "ph1"]]),
      ["ph2", "tan"], presentation);
    // Then nothing changes and the canvas object is returned as it is.
    expect(third.changed).toBe(false);
    expect(third.data).toBe(second.data);
  });

  it("treats the slice's links as the truth for the requested nodes unless it was truncated", () => {
    // Given Tan Wei Ming linked to a phone and to an organization.
    const canvas = mergeSlice(EMPTY_GRAPH, sliceOf([["org1", "organization", "Dragon Shipping"],
      ["ph1", "phone", "+65 8777 8888"], ["tan", "person", "Tan Wei Ming"]],
    [["l1", "uses", "tan", "ph1"], ["l5", "associated_with", "tan", "org1"]]), ["tan"], presentation).data;
    const refreshed = sliceOf([["ph1", "phone", "+65 8777 8888"], ["tan", "person", "Tan Wei Ming"]], []);
    // When Tan and the phone are refreshed and the slice lacks their link.
    const complete = mergeSlice(canvas, refreshed, ["ph1", "tan"], presentation);
    // Then that link goes and the link to the organization, outside the request, stays.
    expect(ids(complete.data.links)).toEqual(["l5"]);
    // When the same answer was truncated.
    const truncated = mergeSlice(canvas, sliceOf([["ph1", "phone", "+65 8777 8888"], ["tan", "person", "Tan Wei Ming"]],
      [], true), ["ph1", "tan"], presentation);
    // Then no link is dropped.
    expect(ids(truncated.data.links)).toEqual(["l1", "l5"]);
  });

  it("replaces the canvas when opening a view", () => {
    // Given a canvas with Tan Wei Ming and a phone.
    const canvas = mergeSlice(EMPTY_GRAPH, sliceOf([["ph1", "phone", "+65 8777 8888"], ["tan", "person", "Tan Wei Ming"]],
      [["l1", "uses", "tan", "ph1"]]), ["tan"], presentation).data;
    // When a view's slice replaces it.
    const opened = mergeSlice(canvas, sliceOf([["org1", "organization", "Dragon Shipping"], ["veh1", "vehicle", "SGX"]],
      [["l6", "registered_to", "veh1", "org1"]]), ["veh1", "org1"], presentation, {replace: true});
    // Then the canvas is exactly the slice.
    expect(ids(opened.data.nodes)).toEqual(["org1", "veh1"]);
    expect(ids(opened.data.links)).toEqual(["l6"]);
    expect([...opened.removed].sort()).toEqual(["ph1", "tan"]);
  });

  it("counts entity types and link labels a of b in presentation order", () => {
    // Given a canvas with phones, a person, an organization and a type the presentation lacks.
    const data: GraphData = {
      nodes: [node("ph1", "phone"), node("tan", "person"), node("v1", "vessel"), node("org1", "organization"),
        node("ph2", "phone")],
      links: [edge("l1", "uses", "tan", "ph1"), edge("l5", "associated_with", "tan", "org1"),
        edge("l2", "uses", "tan", "ph2")],
    };
    // When phones and OWNS are hidden.
    const types = typeRows(data, presentation, new Set(["phone"]));
    const labels = linkTypeRows(data, presentation, linkTypes, new Set(["owns"]));
    // Then entity types follow the presentation order with canvas counts, the unknown type last.
    expect(types.map(({id, count, hidden}) => ({id, count, hidden}))).toEqual([
      {id: "person", count: 1, hidden: false}, {id: "phone", count: 2, hidden: true},
      {id: "organization", count: 1, hidden: false}, {id: "vessel", count: 1, hidden: false},
    ]);
    expect(types.slice(0, 3).map(row => [row.label, row.color, row.icon])).toEqual([
      ["Person", "#3b82f6", "User"], ["Phone", "#10b981", "Phone"], ["Organization", "#f97316", "Building"]]);
    expect(shownCount(types)).toEqual({shown: 3, total: 4});
    // And link labels list every presentation link type, then the canvas types it lacks.
    expect(labels.map(({id, label, count, hidden}) => ({id, label, count, hidden}))).toEqual([
      {id: "uses", label: "USES", count: 2, hidden: false}, {id: "owns", label: "OWNS", count: 0, hidden: true},
      {id: "associated_with", label: "Associated with", count: 1, hidden: false},
    ]);
    expect(shownCount(labels)).toEqual({shown: 2, total: 3});
    // And visibility follows the hidden sets and both ends.
    const byId = new Map(data.nodes.map(item => [item.id, item]));
    expect(nodeVisible(node("ph1", "phone"), new Set(["phone"]))).toBe(false);
    expect(nodeVisible(node("tan", "person"), new Set(["phone"]))).toBe(true);
    const [l1, l5] = data.links;
    if (!l1 || !l5) throw new Error("fixture");
    expect(linkVisible(l1, byId, new Set(["phone"]), new Set())).toBe(false);
    expect(linkVisible(l5, byId, new Set(), new Set(["associated_with"]))).toBe(false);
    expect(linkVisible(l5, byId, new Set(), new Set())).toBe(true);
    expect(linkVisible(edge("l9", "uses", "tan", "gone"), byId, new Set(), new Set())).toBe(false);
  });

  it("collapses only unpinned neighbours of canvas degree 1 and removes a node with its links", () => {
    // Given a phone between Tan Wei Ming and two leaves, one of them pinned.
    const data: GraphData = {
      nodes: [node("tan", "person"), node("ph1", "phone", {x: 5, y: 7}), node("leaf1", "phone"),
        node("leaf2", "phone", {fx: 1, fy: 1}), node("org1", "organization")],
      links: [edge("l1", "uses", "tan", "ph1"), edge("l7", "uses", "ph1", "leaf1"), edge("l8", "uses", "ph1", "leaf2"),
        edge("l5", "associated_with", "tan", "org1")],
    };
    // Then canvas degrees count canvas links and collapsing the phone takes only the unpinned leaf.
    expect(canvasDegree(data)).toEqual(new Map([["tan", 2], ["ph1", 3], ["leaf1", 1], ["leaf2", 1], ["org1", 1]]));
    expect(collapseTargets(data, "ph1")).toEqual(new Set(["leaf1"]));
    // When Tan is removed.
    const removed = withoutNodes(data, new Set(["tan"]));
    // Then he and his links leave the canvas.
    expect(ids(removed.nodes)).toEqual(["ph1", "leaf1", "leaf2", "org1"]);
    expect(ids(removed.links)).toEqual(["l7", "l8"]);
    // When the phone is pinned and unpinned.
    const phone = data.nodes[1];
    const pinned = togglePinned(data, "ph1");
    // Then its own node object is fixed in place, in a new nodes array, and released again.
    expect(pinned.nodes).not.toBe(data.nodes);
    expect(pinned.nodes[1]).toBe(phone);
    expect([phone?.fx, phone?.fy]).toEqual([5, 7]);
    togglePinned(pinned, "ph1");
    expect([phone?.fx, phone?.fy]).toEqual([undefined, undefined]);
  });

  it("unites every minimal path into the path highlight", () => {
    // Given an analysis with two minimal paths and one without the paths list.
    const both = graphAnalysisSchema.parse({status: "found", path_ids: ["tan", "ph1", "som"], edge_ids: ["l1", "l3"],
      paths: [{path_ids: ["tan", "ph1", "som"], edge_ids: ["l1", "l3"]}, {path_ids: ["tan", "ph2", "som"],
        edge_ids: ["l2", "l4"]}], max_hops: 6, visited: 6, graph_complete: true});
    const single = graphAnalysisSchema.parse({status: "found", path_ids: ["a", "b"], edge_ids: ["ab"], max_hops: 6,
      visited: 2, graph_complete: true});
    // Then the highlight is the union in first-seen order, falling back to the reported path.
    expect(pathHighlight(both)).toEqual({nodes: ["tan", "ph1", "som", "ph2"], links: ["l1", "l3", "l2", "l4"]});
    expect(pathHighlight(single)).toEqual({nodes: ["a", "b"], links: ["ab"]});
  });

  it("orders highlights path, expansion, seed", () => {
    // Given every combination of active highlights.
    const seed: Highlights = {...NO_HIGHLIGHTS, seed: ["tan", "veh1"]};
    const expansion: Highlights = {...seed, expansion: {nodes: ["tan", "ph1"], subject: "tan"}};
    const path: Highlights = {...expansion, path: {nodes: ["tan", "ph1", "som"], links: ["l1", "l3"]}};
    const emptyPath: Highlights = {...expansion, path: {nodes: [], links: []}};
    // Then the top one wins and empty highlights are skipped.
    expect(topHighlight(NO_HIGHLIGHTS)).toBeNull();
    expect(topHighlight(seed)).toEqual({kind: "seed", nodeIds: ["tan", "veh1"], linkIds: []});
    expect(topHighlight(expansion)).toEqual({kind: "expansion", nodeIds: ["tan", "ph1"], linkIds: []});
    expect(topHighlight(emptyPath)).toEqual({kind: "expansion", nodeIds: ["tan", "ph1"], linkIds: []});
    expect(topHighlight(path)).toEqual({kind: "path", nodeIds: ["tan", "ph1", "som"], linkIds: ["l1", "l3"]});
  });

  it("rounds and clamps a saved view state", () => {
    // Given nodes far out, unplaced and pinned, and a viewport zoomed past the limits.
    const data: GraphData = {nodes: [node("a", "person", {x: 1.23456, y: 150000}), node("b", "person"),
      node("c", "phone", {x: -3.006, y: 4, fx: -3.006, fy: 4})], links: []};
    // When the view state is built.
    const near = viewState(data, {x: 12.5, y: -50, zoom: 9}, ["phone"], ["uses"]);
    const far = viewState(data, {x: 0, y: 0, zoom: 0.01}, [], []);
    // Then coordinates are rounded to 2 decimals and clamped, pins come from fx and nothing is hidden by id.
    expect(near).toEqual({
      nodes: [{id: "a", x: 1.23, y: 100000, pinned: false}, {id: "b", x: 0, y: 0, pinned: false},
        {id: "c", x: -3.01, y: 4, pinned: true}],
      viewport: {x: 12.5, y: -50, zoom: 4}, hidden_types: ["phone"], hidden_link_types: ["uses"], hidden_ids: [],
    });
    expect(far.viewport.zoom).toBe(0.1);
  });

  it("asks for the touched nodes on a known record change, for every node on an unknown one, and for nothing otherwise", () => {
    // Given a canvas ordered org1, ph1, ph2, tan with two links.
    const data: GraphData = {nodes: [node("org1", "organization"), node("ph1", "phone"), node("ph2", "phone"),
      node("tan", "person")], links: [edge("l1", "uses", "tan", "ph1"), edge("l5", "associated_with", "tan", "org1")]};
    const object = (id: string, operation = "updated") => ({kind: "object", id, operation});
    const linkRef = (id: string, operation = "updated") => ({kind: "link", id, operation});
    // Then an object on the canvas is asked for alone.
    expect(liveRequest([entry([object("ph2")])], data)).toEqual({kind: "some", ids: ["ph2"]});
    // And a link on the canvas asks for both its ends.
    expect(liveRequest([entry([linkRef("l5")])], data)).toEqual({kind: "some", ids: ["org1", "tan"]});
    // And touched ids are distinct and sorted whatever the record order.
    expect(liveRequest([entry([linkRef("l1", "deleted"), object("tan")])], data))
      .toEqual({kind: "some", ids: ["ph1", "tan"]});
    expect(liveRequest([entry([object("tan")]), entry([object("ph1")])], data))
      .toEqual({kind: "some", ids: ["ph1", "tan"]});
    // And a link created or restored off the canvas, any assertion or more records ask for every node.
    expect(liveRequest([entry([linkRef("l9", "created")])], data)).toEqual({kind: "all"});
    expect(liveRequest([entry([linkRef("l9", "restored")])], data)).toEqual({kind: "all"});
    expect(liveRequest([entry([{kind: "assertion", id: "a1", operation: "created"}])], data)).toEqual({kind: "all"});
    expect(liveRequest([entry([], true)], data)).toEqual({kind: "all"});
    // And changes that touch nothing on the canvas ask for nothing.
    expect(liveRequest([entry([object("zz", "deleted"), linkRef("l9", "deleted"), linkRef("l8")])], data))
      .toEqual({kind: "none"});
    expect(liveRequest([], data)).toEqual({kind: "none"});
    // And an empty canvas asks for nothing.
    expect(liveRequest([entry([{kind: "assertion", id: "a1", operation: "created"}])], EMPTY_GRAPH))
      .toEqual({kind: "none"});
  });

  it("gives the proposal dialog the node's name and type", () => {
    // Given a canvas node, then the draft object names it by its label and type.
    expect(toDraftObject({id: "tan", typeId: "person", label: "Tan Wei Ming", color: "#3b82f6", icon: "User", x: 3}))
      .toEqual({id: "tan", name: "Tan Wei Ming", type_id: "person"});
  });
});

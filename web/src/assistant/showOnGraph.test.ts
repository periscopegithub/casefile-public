import { describe, expect, it } from "vitest";
import { showOnGraphSchema, showOnGraphStep } from "./showOnGraph";

const ids = (count: number) => Array.from({length: count}, (_, index) => `object-${index}`);
const accepts = (value: unknown) => showOnGraphSchema.safeParse(value).success;

describe("ShowOnGraph views", () => {
  it.each([
    {kind: "objects", ids: ["A"]},
    {kind: "objects", ids: ids(10)},
    {kind: "objects", ids: ["x".repeat(80)]},
    {kind: "path", source: "A", target: "B", maxHops: 1, followDirection: false},
    {kind: "path", source: "A", target: "B", maxHops: 6, followDirection: true},
    {kind: "compare", left: "A", right: "B"},
  ])("accepts %j", view => {
    expect(showOnGraphSchema.parse(view)).toEqual(view);
  });

  it.each([
    ["no objects", {kind: "objects", ids: []}],
    ["eleven objects", {kind: "objects", ids: ids(11)}],
    ["repeated objects", {kind: "objects", ids: ["A", "B", "A"]}],
    ["an empty id", {kind: "objects", ids: [""]}],
    ["an 81-character id", {kind: "objects", ids: ["x".repeat(81)]}],
    ["a non-string id", {kind: "objects", ids: [7]}],
    ["a path to itself", {kind: "path", source: "A", target: "A", maxHops: 4, followDirection: false}],
    ["zero hops", {kind: "path", source: "A", target: "B", maxHops: 0, followDirection: false}],
    ["seven hops", {kind: "path", source: "A", target: "B", maxHops: 7, followDirection: false}],
    ["fractional hops", {kind: "path", source: "A", target: "B", maxHops: 2.5, followDirection: false}],
    ["a missing direction", {kind: "path", source: "A", target: "B", maxHops: 4}],
    ["a string direction", {kind: "path", source: "A", target: "B", maxHops: 4, followDirection: "true"}],
    ["a comparison with itself", {kind: "compare", left: "A", right: "A"}],
    ["a missing right object", {kind: "compare", left: "A"}],
    ["an extra key on objects", {kind: "objects", ids: ["A"], layout: "force"}],
    ["an extra key on a path", {kind: "path", source: "A", target: "B", maxHops: 4, followDirection: false, link_types: ["owns"]}],
    ["an extra key on a comparison", {kind: "compare", left: "A", right: "B", save: true}],
    ["an unknown kind", {kind: "hide", ids: ["A"]}],
    ["no kind", {ids: ["A"]}],
    ["null", null],
    ["a string", "objects"],
  ])("rejects %s", (_, view) => {
    expect(accepts(view)).toBe(false);
  });

  it("maps each suggested graph view to its co-pilot step", () => {
    // Given the three graph views a tool step can suggest.
    // When each becomes a co-pilot step.
    // Then objects open the graph seeded with them, a path finds it, and a comparison opens Compare.
    expect(showOnGraphStep({kind: "objects", ids: ["A", "B", "C"]}))
      .toEqual({label: "Show 3 objects on graph", action: "open_graph", params: {object_ids: ["A", "B", "C"]}});
    expect(showOnGraphStep({kind: "path", source: "A", target: "B", maxHops: 3, followDirection: true}))
      .toEqual({label: "Find path on graph", action: "graph_find_path", params: {from_id: "A", to_id: "B"}});
    expect(showOnGraphStep({kind: "compare", left: "A", right: "B"}))
      .toEqual({label: "Compare these two on graph", action: "open_compare", params: {object_ids: ["A", "B"]}});
  });
});

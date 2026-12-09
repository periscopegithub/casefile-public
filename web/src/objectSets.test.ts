import { describe, expect, it } from "vitest";
import {
  isCatalogEditable, objectQueryPageSchema, objectSetSchema, operatorsFor, queryFieldsSchema,
  savedObjectSetSchema, toBaseSet,
} from "./objectSetContracts";

describe("object set contracts", () => {
  it("parses nested sets and rejects unknown kinds", () => {
    const nested = { kind: "intersect", sets: [
      { kind: "base", types: ["person"], q: "", filters: [{ property: "age", op: "range", gte: 30 }], linked_to: [] },
      { kind: "around", of: { kind: "base", q: "North" }, link_type: "employed", direction: "in", types: [] },
    ] };
    expect(objectSetSchema.parse(nested).kind).toBe("intersect");
    expect(() => objectSetSchema.parse({ kind: "not", sets: [] })).toThrow();
  });

  it("offers the operators each property kind supports", () => {
    expect(operatorsFor("boolean")).toEqual(["equals", "missing"]);
    expect(operatorsFor("json")).toEqual(["missing"]);
    expect(operatorsFor("integer")).toEqual(["equals", "in", "missing", "range"]);
    expect(operatorsFor("text")).toEqual(["equals", "in", "missing", "range"]);
  });

  it("builds the base set the catalog posts", () => {
    expect(toBaseSet({ types: ["person"], q: " ada ", filters: [], linked: [] })).toEqual(
      { kind: "base", types: ["person"], q: " ada ", filters: [], linked_to: [] });
    expect(isCatalogEditable({ kind: "base", types: [], q: "", filters: [], linked_to: [] })).toBe(true);
    expect(isCatalogEditable({ kind: "union", sets: [] } as never)).toBe(false);
  });

  it("parses pages, fields and saved sets from the server", () => {
    const page = objectQueryPageSchema.parse({ items: [], total: 3, counts: { person: 3 }, next_cursor: null });
    expect(page.counts.person).toBe(3);
    const fields = queryFieldsSchema.parse({ object_types: [{ id: "person", label: "Person",
      properties: [{ name: "age", label: "Age", kind: "integer" }] }], link_types: [{ id: "employed", label: "Employed by", directional: true }] });
    expect(fields.object_types[0]?.properties[0]?.kind).toBe("integer");
    const saved = savedObjectSetSchema.parse({ id: "x", name: "Over 30", version: 1, set: { kind: "base" }, stale: false, stale_reason: "" });
    expect(saved.set.kind).toBe("base");
  });
});

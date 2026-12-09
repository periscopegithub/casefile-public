import {describe, expect, it} from "vitest";
import {typeEntry} from "./schemaFixtures";
import {definitionFrom, draftFrom, knownPaths} from "./typeDraft";

const property = (name: string, label: string, kind: string, extra: object = {}) =>
  ({name, label, kind, nullable: false, description: "", value_type: null, deprecated: false, ...extra});

describe("the type draft", () => {
  it("builds the next version's definition for each kind", () => {
    // Given the saved shipment, ships, crate_count, incoterm and named types.
    const next = (kind: "object" | "link" | "value" | "interface", id: string) =>
      definitionFrom(kind, draftFrom(typeEntry(kind, id)), id, 2);
    // Then each draft builds its next version with every field the server expects.
    expect(next("object", "shipment")).toEqual({id: "shipment", version: 2, label: "Shipment", description: "",
      implements: [], properties: [property("name", "Name", "text"), property("description", "Description", "text"),
        property("declared_crates", "Declared crates", "integer"), property("received_crates", "Received crates", "integer")]});
    expect(next("link", "ships")).toEqual({id: "ships", version: 2, label: "Ships", description: "", properties: [],
      directional: true, metadata: {}, allowed_pairs: [{source: "party", target: "shipment"}], source_label: "ships",
      target_label: "shipped by", cardinality: "many_to_many"});
    expect(next("value", "crate_count")).toEqual({id: "crate_count", version: 2, label: "Crate count", description: "",
      base: "integer", enum_values: null, pattern: null, min_length: null, max_length: null, minimum: 0, maximum: 100,
      unit: "crates"});
    expect(next("value", "incoterm")).toEqual({id: "incoterm", version: 2, label: "Incoterm", description: "",
      base: "text", enum_values: ["FOB", "CIF"], pattern: null, min_length: null, max_length: null, minimum: null,
      maximum: null, unit: ""});
    expect(next("interface", "named")).toEqual({id: "named", version: 2, label: "Named", description: "",
      properties: [property("name", "Name", "text")]});
    // And a new type starts empty.
    expect(definitionFrom("object", draftFrom(null), "port", 1)).toEqual({id: "port", version: 1, label: "",
      description: "", properties: [], implements: []});
  });

  it("lists the known control paths of a draft", () => {
    // Given the shipment draft implementing one interface, the ships draft and a text value type draft.
    const shipment = {...draftFrom(typeEntry("object", "shipment")), implements: [{id: "named", version: 1}]};
    const objectPaths = knownPaths("object", shipment, false);
    const linkPaths = knownPaths("link", draftFrom(typeEntry("link", "ships")), false);
    const valuePaths = knownPaths("value", draftFrom(typeEntry("value", "incoterm")), false);
    // Then each lists the controls an error can point at.
    for (const path of ["label", "description", "properties", "properties.0.name", "properties.3.kind",
      "properties.3.value_type", "properties.3.deprecated", "implements", "implements.0"]) {
      expect(objectPaths.has(path)).toBe(true);
    }
    expect(objectPaths.has("id")).toBe(false);
    expect(objectPaths.has("properties.4.name")).toBe(false);
    expect(knownPaths("object", shipment, true).has("id")).toBe(true);
    for (const path of ["allowed_pairs", "allowed_pairs.0.source", "allowed_pairs.0.target", "cardinality",
      "source_label", "target_label", "directional"]) {
      expect(linkPaths.has(path)).toBe(true);
    }
    for (const path of ["base", "pattern", "enum_values", "min_length", "max_length"]) {
      expect(valuePaths.has(path)).toBe(true);
    }
    expect(valuePaths.has("minimum")).toBe(false);
    expect(valuePaths.has("properties")).toBe(false);
  });
});

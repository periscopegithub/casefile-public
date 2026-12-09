import { describe, expect, it } from "vitest";
import { graphSliceSchema } from "./graphContracts";
import { objectDetailSchema } from "./objectContracts";
import { queryFieldsSchema } from "./objectSetContracts";
import { typeChangeSchema, typePreviewSchema, typeRegistrySchema, valueTypeSchema } from "./typeContracts";

const shipment = { id: "shipment", version: 1, label: "Shipment", properties: [
  { name: "name", label: "Name", kind: "text" }, { name: "received_crates", label: "Received", kind: "integer" }] };
const entry = (kind: string, definition: object, extra: object = {}) => ({ kind, id: (definition as { id: string }).id,
  label: (definition as { label: string }).label, status: "active", latest_version: 1, versions: [1], definition, ...extra });

describe("type contracts", () => {
  it("parses a registry whose stored definitions omit the new fields", () => {
    const registry = typeRegistrySchema.parse({
      object_types: [entry("object", shipment)],
      link_types: [entry("link", { id: "ships", version: 1, label: "Ships", allowed_pairs: [{ source: "party", target: "shipment" }] })],
      value_types: [entry("value", { id: "crate_count", version: 1, label: "Crate count", base: "integer", minimum: 0, maximum: 100, unit: "crates" }, { used_by: ["shipment"] })],
      interfaces: [entry("interface", { id: "party", version: 1, label: "Party", properties: [{ name: "name", label: "Name", kind: "text" }] }, { implementers: ["person"] })],
    });
    const [object] = registry.object_types, [link] = registry.link_types, [value] = registry.value_types;
    expect(object?.kind === "object" && object.definition.implements).toEqual([]);
    expect(object?.kind === "object" && object.definition.properties[0]).toMatchObject({ nullable: false, value_type: null, deprecated: false });
    expect(link?.kind === "link" && link.definition).toMatchObject({ directional: false, cardinality: "many_to_many", source_label: "",
      target_label: "", properties: [], metadata: {} });
    expect(value?.kind === "value" && value.definition).toMatchObject({ enum_values: null, pattern: null, min_length: null, unit: "crates" });
    expect(registry.value_types[0]?.used_by).toEqual(["shipment"]);
    expect(registry.object_types[0]?.implementers).toEqual([]);
  });

  it("rejects an unknown status", () => {
    expect(() => typeRegistrySchema.parse({ object_types: [{ ...entry("object", shipment), status: "retired" }],
      link_types: [], value_types: [], interfaces: [] })).toThrow();
  });

  it("parses previews and type changes by kind", () => {
    const preview = typePreviewSchema.parse({ classification: { kind: "constraining",
      reasons: [{ path: "properties.1.value_type", rule: "value_type", message: "Limits received_crates to Crate count v1", kind: "constraining" }] },
      records_to_migrate: 3, violations: [{ rule: "range", count: 1, records: [{ id: "S2", name: "HL-2" }] }],
      stale_proposals: [], references: { action_types: [], datasets: ["d1"], saved_sets: [] } });
    expect(preview.violations[0]?.records[0]?.name).toBe("HL-2");
    const change = typeChangeSchema.parse({ subject: "object_type", type_kind: "object", type_id: "shipment", base_version: 1,
      before: shipment, after: { ...shipment, version: 2, implements: [{ id: "party", version: 1 }] }, status_before: "active",
      status_after: "active", classification: preview.classification, reason: "Track crates" });
    expect(change.type_kind === "object" && change.after?.implements).toEqual([{ id: "party", version: 1 }]);
    expect(change.impact_at_proposal).toBeNull();
    const status = typeChangeSchema.parse({ subject: "status", type_kind: "value", type_id: "crate_count", base_version: 1,
      before: null, after: null, status_before: "active", status_after: "deprecated",
      classification: { kind: "compatible" }, reason: "Unused", impact_at_proposal: preview });
    expect(status.classification.reasons).toEqual([]);
    expect(() => valueTypeSchema.parse({ id: "x", version: 1, label: "X", base: "decimal" })).toThrow();
  });

  it("defaults the violation and status fields on details, graph slices and query fields", () => {
    const detail = objectDetailSchema.parse({
      object: { id: "S1", type_id: "shipment", type_version: 1, name: "HL-1", description: "", version: 1, properties: {} },
      definition: shipment, assertions: [], links: [], link_types: [],
    });
    expect(detail).toMatchObject({ violations: [], link_violations: {}, type_status: "active", value_types: [] });
    expect(graphSliceSchema.parse({ objects: [], links: [], link_types: [], truncated: false }))
      .toMatchObject({ link_violations: {}, statuses: {} });
    const fields = queryFieldsSchema.parse({ object_types: [{ id: "shipment", label: "Shipment", properties: [{ name: "n", label: "N", kind: "text" }] }],
      link_types: [{ id: "ships", label: "Ships", directional: true }] });
    expect(fields.object_types[0]).toMatchObject({ status: "active", properties: [{ deprecated: false }] });
    expect(fields.link_types[0]).toMatchObject({ status: "active", source_label: "", target_label: "" });
  });
});

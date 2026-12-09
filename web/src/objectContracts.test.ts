import { describe, expect, it } from "vitest";
import { objectDetailSchema } from "./objectContracts";

const oldDetail = {
  object: { id: "S001", type_id: "shipment", type_version: 1, name: "HL-104", description: "", version: 1, properties: {} },
  definition: { id: "shipment", version: 1, label: "Shipment", properties: [{ name: "name", label: "Name", kind: "text" }] },
  assertions: [],
  links: [{ id: "L1", type_id: "co_mention", type_version: 1, source_id: "S001", target_id: "P001", evidence_ids: ["E001"] }],
  link_types: [{ id: "co_mention", version: 1, label: "Co-mentioned in source", directional: false }],
};

describe("object contracts", () => {
  it("parses a detail payload stored before schema evolution", () => {
    const detail = objectDetailSchema.parse(oldDetail);
    expect(detail.definition.properties.at(0)).toEqual({
      name: "name", label: "Name", kind: "text", nullable: false, description: "", value_type: null, deprecated: false,
    });
    expect(detail.definition.implements).toEqual([]);
    expect(detail.link_types.at(0)).toMatchObject({ cardinality: "many_to_many", source_label: "", target_label: "", properties: [] });
    expect(detail.links.at(0)?.properties).toEqual({});
  });

  it("keeps the new fields when they are present", () => {
    const detail = objectDetailSchema.parse({
      ...oldDetail,
      definition: { ...oldDetail.definition, implements: [{ id: "party", version: 1 }],
        properties: [{ name: "received_crates", label: "Received", kind: "integer", value_type: { id: "crate_count", version: 1 }, deprecated: true }] },
      link_types: [{ ...oldDetail.link_types[0], cardinality: "one_to_many", source_label: "ships", target_label: "shipped by" }],
    });
    expect(detail.definition.properties.at(0)?.value_type).toEqual({ id: "crate_count", version: 1 });
    expect(detail.definition.properties.at(0)?.deprecated).toBe(true);
    expect(detail.link_types.at(0)?.cardinality).toBe("one_to_many");
    expect(() => objectDetailSchema.parse({ ...oldDetail, link_types: [{ ...oldDetail.link_types[0], cardinality: "some" }] })).toThrow();
  });
});

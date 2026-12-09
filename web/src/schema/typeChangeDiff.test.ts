import {describe, expect, it} from "vitest";
import {typeChangeSchema} from "../typeContracts";
import {shipmentChange, shipsV1, statusChange, typeRegistry} from "./schemaFixtures";
import {changeRequest, diffRows} from "./TypeChangeDiff";

describe("type change diff", () => {
  it("lists added, changed, retired and constraint rows in order with their reasons and the why", () => {
    // Given shipment v1 → v2 that adds incoterm, relabels and relaxes declared_crates, retires description and
    // limits received_crates.
    const rows = diffRows(shipmentChange, typeRegistry);
    // Then the rows read added, changed, retired and constraint, in that order.
    expect(rows.map(row => row.text)).toEqual(["Added incoterm",
      "Relabelled declared_crates: Declared crates → Crates declared", "declared_crates may be empty",
      "received_crates value type: none → Crate count · v1", "Retired description", "received_crates must be 0–100"]);
    // And each row carries the server's reason, the retired row is marked and the new property names its limit.
    expect(rows.find(row => row.text === "Added incoterm")).toMatchObject({reason: "Adds incoterm",
      note: "Incoterm · v1: one of FOB, CIF"});
    expect(rows.find(row => row.text === "Retired description")).toMatchObject({retired: true,
      reason: "Retires description"});
    expect(rows.find(row => row.text === "received_crates must be 0–100")?.reason)
      .toBe("Limits received_crates to Crate count v1");
    // And the why travels with the change it explains.
    expect(changeRequest(shipmentChange)).toEqual({subject: "object_type", type_kind: "object", type_id: "shipment",
      base_version: 1, definition: shipmentChange.after, status: null,
      reason: "Track incoterms"});
  });

  it("renders a status change as from → to", () => {
    // Given a proposal to deprecate shipment.
    // Then it has no definition rows and asks for the status alone.
    expect(diffRows(statusChange, typeRegistry)).toEqual([]);
    expect(changeRequest(statusChange)).toEqual({subject: "status", type_kind: "object", type_id: "shipment",
      base_version: 1, definition: null, status: "deprecated", reason: "Replaced by consignment"});
  });

  it("explains link cardinality, side-label and pair changes", () => {
    // Given ships v1 → v2 that becomes one to many, relabels its target and allows vessel → shipment.
    const linkAfter = {...shipsV1, version: 2, cardinality: "one_to_many", target_label: "carried by",
      allowed_pairs: [...shipsV1.allowed_pairs, {source: "vessel", target: "shipment"}]};
    const change = typeChangeSchema.parse({subject: "link_type", type_kind: "link", type_id: "ships", base_version: 1,
      before: shipsV1, after: linkAfter, status_before: "active", status_after: "active",
      reason: "One shipper per shipment", classification: {kind: "constraining", reasons: [
        {path: "cardinality", rule: "cardinality", message: "Cardinality many_to_many → one_to_many",
          kind: "constraining"}]}});
    const rows = diffRows(change, typeRegistry);
    // Then the rows say what each side and pair now means.
    expect(rows.map(row => row.text)).toEqual(["Target label: “shipped by” → “carried by”",
      "Cardinality: Many to many: any number on each side → One to many: each target has at most one source",
      "Allows vessel → shipment"]);
    expect(rows[1]?.reason).toBe("Cardinality many_to_many → one_to_many");
  });
});

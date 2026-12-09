import {describe, expect, it} from "vitest";
import {typePreviewSchema} from "../typeContracts";
import {flagged} from "./TypeImpact";

const base = {
  classification: {kind: "constraining", reasons: []}, records_to_migrate: 3, stale_proposals: [], references: {},
  violations: [{rule: "pattern", count: 1, records: [{id: "S2", name: "HL-2"}]},
    {rule: "length", count: 1, records: [{id: "S2", name: "HL-2"}]}],
};

describe("type impact", () => {
  it("shows the server's distinct flagged count, not a sum of rules", () => {
    // Given a preview that counts one distinct record flagged by two rules.
    // Then the flagged count is the server's.
    expect(flagged(typePreviewSchema.parse({...base, records_flagged: 1}))).toBe(1);
  });

  it("falls back to the per-rule sum for previews stored before the count existed", () => {
    // Given a stored preview without a distinct count.
    // Then the flagged count sums the rules.
    expect(flagged(typePreviewSchema.parse(base))).toBe(2);
  });
});

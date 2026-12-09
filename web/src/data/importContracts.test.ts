import {describe, expect, it} from "vitest";
import {SEED_COUNTS, SEED_WARNINGS, seedBatchJson} from "./dataFixtures";
import {IMPORT_COUNT_LABELS, IMPORT_DOWNLOADS, countLabel, importBatchSchema, importStateSchema, importStatus} from "./importContracts";

describe("import contracts", () => {
  it("parses a seed batch with its counts, mapping version and proposer", () => {
    // Given the seed batch as the server sends it.
    // When it crosses the batch contract.
    const batch = importBatchSchema.parse(seedBatchJson);
    // Then its counts, mapping version, proposer and warnings survive.
    expect(batch).toEqual(seedBatchJson);
    expect(batch.counts).toEqual(SEED_COUNTS);
    expect(batch.warnings).toEqual(SEED_WARNINGS);
    // And a batch stored without them gets the seed mapping version and no proposer.
    const older = Object.fromEntries(Object.entries(seedBatchJson).filter(([key]) => key !== "mapping_version" && key !== "created_by"));
    expect(importBatchSchema.parse(older)).toMatchObject({mapping_version: "ontograph-seed-v1", created_by: null});
  });

  it("parses the import state", () => {
    // Given both answers the server can give.
    const empty = {graph_empty: true, can_preview: true, reason: null};
    const held = {graph_empty: false, can_preview: false, reason: "Your Team can't approve changes"};
    // Then both parse unchanged, and an answer without a key fails.
    expect(importStateSchema.parse(empty)).toEqual(empty);
    expect(importStateSchema.parse(held)).toEqual(held);
    expect(importStateSchema.safeParse({graph_empty: true, can_preview: true}).success).toBe(false);
  });

  it("labels each status with its action and acknowledgement", () => {
    // Given each batch status.
    // Then only a ready batch can be approved and only an approved one rolled back.
    expect(importStatus.ready).toEqual({label: "Ready for review", action: "approve", button: "Approve import",
      acknowledgement: "I reviewed the mappings, changes and limitations and approve this import."});
    expect(importStatus.approved).toEqual({label: "Approved", action: "rollback", button: "Roll back import",
      acknowledgement: "I understand rollback removes this batch’s imported records and confirm rollback."});
    expect([importStatus.blocked.action, importStatus.rolled_back.action]).toEqual([null, null]);
    expect([importStatus.blocked.label, importStatus.rolled_back.label]).toEqual(["Blocked", "Rolled back"]);
  });

  it("labels the seed counts", () => {
    // Given every count key of the seed batch, and one the labels do not know.
    // Then each has its label, and an unknown key is spelled out.
    expect(Object.keys(SEED_COUNTS).map(countLabel)).toEqual(["Objects", "Links", "Candidate values", "Values",
      "Link types", "Text artifacts", "Source rows", "Evidence items", "Accounted fields", "Data sources"]);
    expect(Object.keys(IMPORT_COUNT_LABELS)).toEqual(Object.keys(SEED_COUNTS));
    expect(countLabel("other_rows")).toBe("Other rows");
    // And the downloads keep their seed names.
    expect(IMPORT_DOWNLOADS).toEqual({source: "ontograph-seed-source.sql", canonical: "ontograph-seed-canonical.json"});
  });
});

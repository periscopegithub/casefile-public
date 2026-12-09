import { describe, expect, it } from "vitest";
import { feedEntrySchema, feedHistoryPageSchema, feedPageSchema } from "./changeContracts";

const entry = { at: "2026-10-21T09:00:00Z", actor: "reviewer-a", cause: { kind: "proposal", id: "p1" }, topics: ["records", "workspace"] };

describe("change contracts", () => {
  it("defaults the fields the server omits", () => {
    expect(feedEntrySchema.parse(entry)).toEqual({ ...entry, records: [], more_records: false, proposals: [], jobs: [] });
  });

  it("parses pages in both directions", () => {
    const record = { kind: "object", id: "S001", operation: "updated" };
    expect(feedPageSchema.parse({ entries: [{ ...entry, records: [record] }], cursor: "c:0000000000000001", more: false })
      .entries[0]?.records).toEqual([record]);
    expect(feedHistoryPageSchema.parse({ entries: [], older: null })).toEqual({ entries: [], older: null });
  });

  it("rejects unknown topics and record kinds", () => {
    expect(feedEntrySchema.safeParse({ ...entry, topics: ["secrets"] }).success).toBe(false);
    expect(feedEntrySchema.safeParse({ ...entry, records: [{ kind: "evidence", id: "E1", operation: "created" }] }).success).toBe(false);
  });
});

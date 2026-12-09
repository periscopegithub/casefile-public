import {describe, expect, it} from "vitest";
import {feedEntrySchema} from "../changeContracts";
import type {FeedEntry} from "../changeContracts";
import {activityLabel, causeLabel, LIVE_LIMIT, prependLive, recordSummary, sameEntry, topicLabels,
  withoutHistory} from "./activityFormat";
import type {ActivityRow} from "./activityFormat";
import {feedEntry} from "./screensTestSupport";

const entry = (actor: string, value: object = {}): FeedEntry => feedEntrySchema.parse(feedEntry(actor, value));
const records = [
  {kind: "object", id: "S001", operation: "updated"}, {kind: "object", id: "S002", operation: "created"},
  {kind: "object", id: "S003", operation: "deleted"}, {kind: "link", id: "L1", operation: "created"},
];

describe("the activity format", () => {
  it("words causes, and calls a proposal that changed records an approved proposal", () => {
    // Given the cause kinds the change feed sends, and one it may send later.
    const kinds = ["proposal", "dataset_revision", "import", "import_rollback", "job", "seed", "marking", "type_change",
      "action_type", "workspace", "trigger", "setup", "restore", "reset", "migration", "custom_kind"];
    // Then each has its word, and an unknown kind is spelled out.
    expect(kinds.map(causeLabel)).toEqual(["Proposal", "Dataset revision", "Import", "Import rollback", "Job",
      "Seed import", "Marking change", "Type change", "Action type", "Workspace update", "Trigger", "Setup", "Restore",
      "Reset", "Migration", "Custom kind"]);
    // And a proposal entry that applied records is an approved proposal; one without records is a proposal.
    expect(activityLabel(entry("ben", {cause: {kind: "proposal", id: "p1"}, records}))).toBe("Approved proposal");
    expect(activityLabel(entry("ana", {cause: {kind: "proposal", id: "p1"}, topics: ["workspace"]}))).toBe("Proposal");
    // And other causes keep their word, records or not.
    expect(activityLabel(entry("importer", {records}))).toBe("Dataset revision");
  });

  it("summarises records and topics", () => {
    // Given an entry with three objects, a link, an assertion and more records than it lists.
    const many = entry("ben", {records: [...records, {kind: "assertion", id: "A1", operation: "restored"}],
      more_records: true});
    // Then the summary counts each kind and says there are more.
    expect(recordSummary(many)).toBe("3 objects, 1 link, 1 assertion and more");
    // And an entry without records has no summary.
    expect(recordSummary(entry("ana", {topics: ["workspace"]}))).toBe("");
    // And topics are worded and joined in order.
    expect(topicLabels(entry("ben", {topics: ["records", "workspace"]}))).toBe("Records, Workspace");
    expect(topicLabels(entry("ben", {topics: ["jobs", "markings", "types", "actions", "triggers"]})))
      .toBe("Jobs, Markings, Types, Action types, Triggers");
  });

  it("keeps live entries newest first, without the ones history holds, at most 200", () => {
    // Given 205 live entries prepended one by one.
    let live: ActivityRow[] = [];
    for (let key = 0; key < 205; key++) live = prependLive(live, {key, entry: entry(`actor-${key}`)});
    // Then the newest comes first and only 200 are kept.
    expect(LIVE_LIMIT).toBe(200);
    expect(live).toHaveLength(200);
    expect(live[0]?.key).toBe(204);
    expect(live.at(-1)?.key).toBe(5);
    // When history loads holding an entry equal to a live one, and one that differs only in its time.
    const kept = entry("actor-204"), copy = entry("actor-203");
    const later = entry("actor-202", {at: "2026-11-20T09:00:01Z"});
    const rows = withoutHistory(live.slice(0, 3), [copy, later]);
    // Then only the equal entry is dropped.
    expect(rows.map(row => row.key)).toEqual([204, 202]);
    expect(sameEntry(kept, entry("actor-204"))).toBe(true);
    expect(sameEntry(kept, later)).toBe(false);
  });
});

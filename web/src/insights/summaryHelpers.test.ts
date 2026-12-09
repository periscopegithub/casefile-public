import {describe, expect, it} from "vitest";
import {summaryGroupKeySchema, summaryGroupSchema} from "./summaryContracts";
import {compareSummaryGroups, summaryCanPublish, summaryGroupId, summaryKeyLabel, summaryRunTarget} from "./summaryHelpers";
import {readyRun, summaryGroup} from "./summaryFixtures";

describe("the insights summary helpers", () => {
  it("labels added, changed, absent and unchanged groups by their typed keys", () => {
    // Given an earlier result with USD and a numeric zero group, and a later one with a changed USD sum and a false group.
    const zero = summaryGroupSchema.parse({...summaryGroup, keys: [{property: "flag", kind: "number", value: "0"}]});
    const falseGroup = summaryGroupSchema.parse({...summaryGroup, keys: [{property: "flag", kind: "boolean", value: false}]});
    const changed = summaryGroupSchema.parse({...summaryGroup, measures: summaryGroup.measures.map(item =>
      item.op === "sum" ? {...item, value: "9007199254740993.002"} : item)});
    // When the two results are compared.
    // Then the groups match by typed keys, not by display text, and exact values decide a change.
    expect(compareSummaryGroups([summaryGroup, zero], [changed, falseGroup]).map(item => item.status))
      .toEqual(["changed", "added", "absent"]);
    expect(compareSummaryGroups([summaryGroup], [summaryGroup])[0]?.status).toBe("unchanged");
  });

  it("labels missing, null, string, number and boolean keys", () => {
    // Given the five key kinds, including an empty string, false and a numeric zero.
    const keys = [{kind: "missing"}, {kind: "null"}, {kind: "string", value: ""}, {kind: "boolean", value: false},
      {kind: "number", value: "0"}].map(key => summaryGroupKeySchema.parse({property: "flag", ...key}));
    // Then each keeps its own identity and label.
    expect(new Set(keys.map(key => summaryGroupId({...summaryGroup, keys: [key]}))).size).toBe(5);
    expect(keys.map(summaryKeyLabel)).toEqual(["Not recorded (missing)", "null", '""', "false", "0 (number)"]);
    // And a number key must be an exact decimal string.
    expect(summaryGroupKeySchema.safeParse({property: "flag", kind: "number", value: 0}).success).toBe(false);
  });

  it("publishes only a ready, complete run made against the current workspace version", () => {
    // Given a ready, complete run prepared against workspace version 7.
    // Then it can be published at version 7 only.
    expect(summaryCanPublish(readyRun, 7)).toBe(true);
    expect(summaryCanPublish(readyRun, 8)).toBe(false);
    // And not when it is blocked, published, has errors or lacks a result or a binding.
    expect(summaryCanPublish({...readyRun, status: "blocked"}, 7)).toBe(false);
    expect(summaryCanPublish({...readyRun, status: "published"}, 7)).toBe(false);
    expect(summaryCanPublish({...readyRun, errors: ["Row 2 has no currency"]}, 7)).toBe(false);
    expect(summaryCanPublish({...readyRun, result: null}, 7)).toBe(false);
    expect(summaryCanPublish({...readyRun, input_manifest: null}, 7)).toBe(false);
    expect(summaryCanPublish({...readyRun, manifest_sha256: null}, 7)).toBe(false);
    expect(summaryCanPublish({...readyRun, source_lineage_sha256: null}, 7)).toBe(false);
    expect(summaryCanPublish({...readyRun, result_sha256: null}, 7)).toBe(false);
    expect(summaryCanPublish({...readyRun, lineage_sha256: null}, 7)).toBe(false);
  });

  it("encodes the run target id", () => {
    // Given run ids with a slash and a space.
    // Then the target id encodes them.
    expect(summaryRunTarget("run-1")).toBe("summary-run-run-1");
    expect(summaryRunTarget("run/1 a")).toBe("summary-run-run%2F1%20a");
  });
});

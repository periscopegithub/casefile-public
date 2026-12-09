import {describe, expect, it} from "vitest";
import {summaryDefinitionSchema, summaryInputManifestSchema, summaryRunSchema} from "./summaryContracts";
import {summaryDecision} from "./summaryHelpers";
import {readyRun, summaryManifestJson, summaryRun, summaryVersion} from "./summaryFixtures";

const OLD_SCOPE_KEY = "ca" + "se_id";
const DECISION_KEYS = ["definition_version", "input_revision_id", "expected_version", "definition_sha256", "engine_version",
  "manifest_sha256", "source_lineage_sha256", "result_sha256", "lineage_sha256", "acknowledged"];

describe("the insights summary contracts", () => {
  it("parses a published run without the old scope key", () => {
    // Given a published run as the server sends it, with the old workspace scope key added.
    const parsed = summaryRunSchema.parse({...summaryRun, [OLD_SCOPE_KEY]: "lab"});
    // Then it keeps the expected workspace version and its publication, and adds no scope key.
    expect(parsed.status).toBe("published");
    expect(parsed.expected_version).toBe(7);
    expect(parsed.applied_version).toBe(8);
    expect(Object.keys(parsed)).not.toContain(OLD_SCOPE_KEY);
    expect(Object.keys(parsed)).not.toContain("expected_case_version");
    // And the old name of the expected version is not accepted in its place.
    const {expected_version: _dropped, ...withoutVersion} = summaryRun;
    expect(summaryRunSchema.safeParse({...withoutVersion, expected_case_version: 7}).success).toBe(false);
  });

  it("builds the exact decision payload from a run", () => {
    // Given a ready run.
    // When its decision payload is built.
    const decision = summaryDecision(readyRun);
    // Then it holds exactly the nine bindings and the acknowledgement.
    expect(Object.keys(decision).sort()).toEqual([...DECISION_KEYS].sort());
    expect(decision).toEqual({definition_version: 2, input_revision_id: "input-1", expected_version: 7,
      definition_sha256: "b".repeat(64), engine_version: "1", manifest_sha256: "e".repeat(64),
      source_lineage_sha256: "f".repeat(64), result_sha256: "1".repeat(64), lineage_sha256: "2".repeat(64),
      acknowledged: true});
  });

  it("refuses repeated grouping or measure names and a monetary sum not grouped by its currency", () => {
    // Given definitions that repeat a grouping, repeat a measure name or sum money without its currency.
    const count = {op: "count", name: "Rows"};
    const repeatedGroup = summaryDefinitionSchema.safeParse({dataset_id: "accounts", group_by: ["a", "a"], measures: [count]});
    const repeatedMeasure = summaryDefinitionSchema.safeParse({dataset_id: "accounts", group_by: [], measures: [count, count]});
    const ungrouped = summaryDefinitionSchema.safeParse({dataset_id: "accounts", group_by: [],
      measures: [{op: "sum", name: "Balance", property: "balance"}]});
    // Then each is refused with its sentence.
    expect(repeatedGroup.error?.issues.map(issue => issue.message)).toContain("Grouping properties must be unique.");
    expect(repeatedMeasure.error?.issues.map(issue => issue.message)).toContain("Measure names must be unique.");
    expect(ungrouped.error?.issues.map(issue => issue.message)).toContain("Sum of balance requires grouping by currency.");
    // And the bounds hold: at most three groupings and one to ten measures.
    expect(summaryDefinitionSchema.safeParse({dataset_id: "d", group_by: ["a", "b", "c", "d"], measures: [count]}).success).toBe(false);
    expect(summaryDefinitionSchema.safeParse({dataset_id: "d", group_by: [], measures: []}).success).toBe(false);
    expect(summaryDefinitionSchema.safeParse({dataset_id: "d", group_by: [],
      measures: Array.from({length: 11}, (_, index) => ({...count, name: String(index)}))}).success).toBe(false);
    // And the fixture definition, grouped by its currency, is accepted.
    expect(summaryDefinitionSchema.safeParse(summaryVersion).success).toBe(true);
  });

  it("parses an input manifest with a pinned pipeline and without the old scope key", () => {
    // Given a manifest that pins a pipeline version and carries the old scope key.
    const parsed = summaryInputManifestSchema.parse({...summaryManifestJson, [OLD_SCOPE_KEY]: "lab",
      pipeline: {pipeline_id: "normalize", version: 2}, engine_version: "1", output_sha256: "9".repeat(64)});
    // Then the pin is kept exactly and no scope key is added.
    expect(parsed.pipeline).toEqual({pipeline_id: "normalize", version: 2});
    expect(parsed.output_sha256).toBe("9".repeat(64));
    expect(parsed.acknowledged_warning_ids).toEqual([]);
    expect(Object.keys(parsed)).not.toContain(OLD_SCOPE_KEY);
    // And a pipeline pin with an extra key is refused.
    expect(summaryInputManifestSchema.safeParse({...summaryManifestJson,
      pipeline: {pipeline_id: "normalize", version: 2, extra: true}}).success).toBe(false);
  });
});

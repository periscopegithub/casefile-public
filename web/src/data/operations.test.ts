import {describe, expect, it} from "vitest";
import {revisionSchema} from "./datasetContracts";
import {pipelineRevisionFixture, qualityReportFixture} from "./dataFixtures";
import {activeQualityLabel, latestQualitySummary, revisionTargetId} from "./operationsSummary";
import {pipelineVersionSchema} from "./pipelineContracts";
import {pinnedPipelineVersion} from "./pipelineState";
import {emptyRerun, rerunReducer} from "./rerunPreparation";

const revision = revisionSchema.parse({...pipelineRevisionFixture, id: "r1", upload_id: "u1", number: 4, mapping_version: 3,
  expected_version: 5, quality_policy_version: 2, quality_report: qualityReportFixture});

function withResult(status: "passed" | "failed" | "not_evaluable", severity: "blocking" | "warning") {
  const result = qualityReportFixture.results[1];
  return revisionSchema.parse({...revision, quality_report: {...qualityReportFixture, results: [{...result, status, severity}]}});
}

describe("dataset operations", () => {
  it("prefills pinned bindings, permits explicit upload replacement, and clears on cancel", () => {
    // Given a source revision chosen for rerun.
    // When preparation, replacement and cancellation occur.
    const prepared = rerunReducer(emptyRerun, {type: "prepare", revision});
    const replaced = rerunReducer(prepared, {type: "upload", uploadId: "u2"});
    const cancelled = rerunReducer(replaced, {type: "cancel"});
    // Then the original revision remains the reference until cancellation, without queuing work.
    expect(prepared).toMatchObject({revision: {id: "r1", mapping_version: 3}, uploadId: "u1"});
    expect(replaced).toMatchObject({revision: {id: "r1"}, uploadId: "u2"});
    expect(cancelled).toEqual(emptyRerun);
  });

  it("selects an earlier pinned pipeline version when a newer version exists", () => {
    // Given two versions of one pipeline.
    const base = {pipeline_id: "p1", engine_version: "2", created_by: "investigator", created_at: "now",
      request_id: "00000000-0000-4000-8000-000000000001", steps: []};
    const earlier = pipelineVersionSchema.parse({...base, version: 2});
    const latest = pipelineVersionSchema.parse({...base, version: 3});
    // Then the pinned version is chosen, not the newest.
    expect(pinnedPipelineVersion([latest, earlier], {pipeline_id: "p1", version: 2})).toEqual(earlier);
  });

  it("labels every latest-run quality outcome", () => {
    // Given runs that pass, warn, fail to evaluate, block or have no report.
    // When the datasets table summarizes them.
    // Then each outcome has its own label.
    expect(activeQualityLabel(null)).toBe("None");
    expect(activeQualityLabel(2)).toBe("Version 2");
    expect(latestQualitySummary(null)).toBe("No run yet");
    expect(latestQualitySummary(withResult("not_evaluable", "blocking"))).toContain("Blocked · 1 blocking not evaluable");
    expect(latestQualitySummary(withResult("failed", "warning"))).toContain("Warning · 1 failed");
    expect(latestQualitySummary(withResult("passed", "blocking"))).toContain("Passed · 1 check");
    expect(latestQualitySummary(revisionSchema.parse({...revision, status: "blocked", quality_report: null, errors: []})))
      .toBe("Blocked · quality not evaluated");
  });

  it("labels historical missing reports as not evaluated and active previews as pending", () => {
    // Given a historical revision without a quality report and running or queued previews.
    // Then a past absence differs from work still in progress.
    expect(latestQualitySummary(revisionSchema.parse({...revision, status: "approved", quality_report: null}))).toBe("Not evaluated");
    expect(latestQualitySummary(revisionSchema.parse({...revision, status: "running", quality_report: null}))).toBe("Pending evaluation");
    expect(latestQualitySummary(revisionSchema.parse({...revision, status: "queued", quality_report: null}))).toBe("Pending evaluation");
  });

  it("keeps a previous approved revision directly inspectable", () => {
    // Given a revision id with a space.
    // Then its target id names it unchanged.
    expect(revisionTargetId("r 1")).toBe("dataset-revision-r 1");
    expect(revisionTargetId(revision.id)).toBe("dataset-revision-r1");
  });
});

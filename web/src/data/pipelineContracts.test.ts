import {describe, expect, it} from "vitest";
import {referenceManifestSchema} from "./joinContracts";
import {pipelineSchema, pipelineStepsSchema, pipelineVersionSchema} from "./pipelineContracts";

const REQUEST_ID = "00000000-0000-4000-8000-000000000001";
const join = {op: "join", field: "bank_id", reference: {dataset_id: "banks", revision_id: "bank-r1"},
  mode: "left", outputs: {$display_name: "institution_name"}} as const;
const manifest = {dataset_id: "banks", revision_id: "bank-r1", source_sha256: "a".repeat(64), mapping_version: 1,
  pipeline_id: null, pipeline_version: null, engine_version: null, output_sha256: null, snapshot_sha256: "b".repeat(64)};

describe("pipeline and join contracts", () => {
  it("accepts a pinned join in an engine 2 recipe", () => {
    // Given an engine 2 version with one pinned join.
    const input = {pipeline_id: "p1", version: 1, engine_version: "2", steps: [join], request_id: REQUEST_ID,
      created_by: "editor", created_at: "now"};
    // When it crosses the version contract.
    const parsed = pipelineVersionSchema.safeParse(input);
    // Then the join step survives unchanged.
    expect(parsed.success).toBe(true);
    if (parsed.success) expect(parsed.data.steps).toEqual([join]);
  });

  it("blocks two joins and duplicate output names", () => {
    // Given recipes with two joins, or one join naming two outputs the same.
    // Then neither crosses the steps contract.
    expect(pipelineStepsSchema.safeParse([join, join]).success).toBe(false);
    expect(pipelineStepsSchema.safeParse([{...join, outputs: {name: "same", country: "same"}}]).success).toBe(false);
  });

  it("parses pipelines and versions without a scope id, and refuses unknown manifest keys", () => {
    // Given a pipeline, a version and a reference manifest as the server sends them.
    const pipeline = {id: "p1", name: "People cleanup", request_id: REQUEST_ID, created_by: "ana", created_at: "now"};
    const version = {pipeline_id: "p1", version: 1, engine_version: "1", request_id: REQUEST_ID, created_by: "ana",
      created_at: "now", steps: [{op: "trim", field: "first_name", output: "first_clean"}]};
    // When they cross the contracts.
    // Then they parse unchanged.
    expect(pipelineSchema.parse(pipeline)).toEqual(pipeline);
    expect(pipelineVersionSchema.parse(version)).toEqual(version);
    expect(referenceManifestSchema.parse(manifest)).toEqual(manifest);
    // And a manifest with a key the server does not send is refused.
    expect(referenceManifestSchema.safeParse({...manifest, scope_id: "lab"}).success).toBe(false);
  });
});

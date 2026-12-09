import {describe, expect, it} from "vitest";
import {datasetSchema, datasetTypesSchema, datasetUploadSchema, revisionDecisionSchema, revisionSchema} from "./datasetContracts";
import {joinReferenceFixture, joinRevisionFixture, pipelineTypesJson} from "./dataFixtures";

const REQUEST_ID = "00000000-0000-4000-8000-000000000001";

describe("dataset contracts", () => {
  it("parses datasets, uploads and revisions as the server sends them", () => {
    // Given a dataset, an upload without a data source and a revision with its type version, without a scope id.
    const dataset = {id: "d1", name: "People v1", kind: "object", type_id: "person", type_version: 1,
      request_id: REQUEST_ID, created_by: "ana", created_at: "2026-11-24T08:00:00+00:00"};
    const upload = {id: "u1", dataset_id: "d1", filename: "people-v1.csv", format: "csv", source_sha256: "a".repeat(64),
      size_bytes: 120, row_count: 3, fields: ["source_id", "display_name"],
      sample_rows: [{number: 1, locator: "row 2", values: {source_id: "001", display_name: "Mira Tan"}}],
      created_by: "ana", created_at: "2026-11-24T08:00:00+00:00"};
    const revision = {id: "r1", dataset_id: "d1", job_id: "j1", number: 1, upload_id: "u1", mapping_version: 1,
      expected_version: 7, request_id: REQUEST_ID, status: "queued", source_sha256: "a".repeat(64),
      created_by: "ana", created_at: "2026-11-24T08:00:00+00:00", type_version: 3};
    // When they cross the contracts.
    const parsedDataset = datasetSchema.parse(dataset);
    const parsedUpload = datasetUploadSchema.parse(upload);
    const parsedRevision = revisionSchema.parse(revision);
    // Then every field survives, the upload's data source defaults to empty and the type version is kept.
    expect(parsedDataset).toEqual(dataset);
    expect(parsedUpload).toEqual({...upload, data_source_id: ""});
    expect(datasetUploadSchema.parse({...upload, data_source_id: "T0003"}).data_source_id).toBe("T0003");
    expect(parsedRevision).toMatchObject({id: "r1", status: "queued", preview_digest: "", counts: {}, changes: [],
      errors: [], reviewed_by: null, applied_version: null, type_version: 3});
    expect(revisionSchema.parse({...revision, type_version: undefined}).type_version).toBeUndefined();
  });

  it("keeps the exact review bindings when preparing a revision decision", () => {
    // Given a ready revision with a pinned join reference.
    // When its decision is prepared without a request id.
    const decision = revisionDecisionSchema.omit({request_id: true}).parse({...joinRevisionFixture, acknowledged: true});
    // Then every binding survives and the review projection does not.
    expect(decision).toMatchObject({pipeline: joinRevisionFixture.pipeline, engine_version: "2",
      output_sha256: "c".repeat(64), reference_manifest: joinReferenceFixture.manifest,
      source_sha256: joinRevisionFixture.source_sha256, preview_digest: joinRevisionFixture.preview_digest,
      expected_version: joinRevisionFixture.expected_version, acknowledged: true});
    expect(decision).not.toHaveProperty("counts");
    expect(decision).not.toHaveProperty("changes");
    expect(decision).not.toHaveProperty("request_id");
  });

  it("reads dataset types from the type registry", () => {
    // Given the type registry with its value types, interfaces and entry kinds.
    const registry = {
      object_types: pipelineTypesJson.object_types.map(entry => ({...entry, kind: "object_type", latest_version: 1, versions: [1]})),
      link_types: pipelineTypesJson.link_types.map(entry => ({...entry, kind: "link_type", latest_version: 1, versions: [1]})),
      value_types: [], interfaces: [],
    };
    // When it crosses the dataset types contract.
    const types = datasetTypesSchema.parse(registry);
    // Then statuses, versions and deprecated flags survive.
    expect(types.object_types.map(entry => [entry.id, entry.status, entry.definition.version])).toEqual([
      ["person", "active", 1], ["old_person", "deprecated", 1]]);
    expect(types.object_types[0]?.definition.properties.map(property => [property.name, property.deprecated])).toEqual([
      ["name", false], ["nationality", false], ["legacy_code", true]]);
    expect(types.link_types[0]?.definition).toMatchObject({id: "employed_by", version: 1, directional: true,
      allowed_pairs: [{source: "person", target: "organization"}]});
    expect(types.link_types[0]?.definition.properties.map(property => [property.name, property.deprecated])).toEqual([
      ["since", false], ["legacy_ref", true]]);
  });
});

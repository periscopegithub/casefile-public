import {datasetSchema, datasetTypesSchema, datasetUploadSchema, revisionSchema} from "./datasetContracts";
import {importBatchSchema} from "./importContracts";
import {joinRunSchema, joinStepSchema, referenceSummarySchema} from "./joinContracts";
import {pipelineVersionSchema} from "./pipelineContracts";
import {qualityReportSchema} from "./qualityContracts";
import type {Eligibility} from "./useApproval";

const REQUEST_ID = "00000000-0000-4000-8000-000000000001";

export const pipelineFixture = pipelineVersionSchema.parse({
  pipeline_id: "people-cleanup", version: 2, engine_version: "1", request_id: REQUEST_ID,
  created_by: "investigator", created_at: "2026-09-25",
  steps: [
    {op: "trim", field: "first_name", output: "first_clean"},
    {op: "trim", field: "last_name", output: "last_clean"},
    {op: "concat", fields: ["first_clean", "last_clean"], separator: " ", output: "full_name"},
    {op: "trim", field: "country", output: "country_clean"},
    {op: "lookup", field: "country_clean", output: "country_code", values: {singapore: "SG", sg: "SG", taiwan: "TW"}},
    {op: "filter", field: "include", mode: "keep", predicate: "equals", value: "yes", values: []},
  ],
});

export const pipelineDatasetFixture = datasetSchema.parse({id: "people", name: "People", kind: "object",
  type_id: "person", type_version: 1, request_id: REQUEST_ID, created_by: "investigator", created_at: "now"});

export const pipelineTypesJson = {
  object_types: [
    {id: "person", label: "Person", status: "active", definition: {id: "person", version: 1, label: "Person", properties: [
      {name: "name", label: "Name", kind: "text", nullable: false},
      {name: "nationality", label: "Nationality", kind: "text", nullable: true},
      {name: "legacy_code", label: "Legacy code", kind: "text", nullable: true, deprecated: true},
    ]}},
    {id: "old_person", label: "Old person", status: "deprecated", definition: {id: "old_person", version: 1,
      label: "Old person", properties: [{name: "name", label: "Name", kind: "text", nullable: false}]}},
  ],
  link_types: [
    {id: "employed_by", label: "Employed by", status: "active", definition: {id: "employed_by", version: 1,
      label: "Employed by", directional: true, allowed_pairs: [{source: "person", target: "organization"}], properties: [
        {name: "since", label: "Since", kind: "date", nullable: true},
        {name: "legacy_ref", label: "Legacy reference", kind: "text", nullable: true, deprecated: true},
      ]}},
  ],
} as const;
export const pipelineTypesFixture = datasetTypesSchema.parse(pipelineTypesJson);

export const pipelineUploadFixture = datasetUploadSchema.parse({id: "upload-1", dataset_id: "people",
  filename: "people-v1.csv", format: "csv", source_sha256: "a".repeat(64), size_bytes: 180, row_count: 3,
  fields: ["source_id", "first_name", "last_name", "country", "include"],
  sample_rows: [
    {number: 1, locator: "row 2", values: {source_id: "PL-001", first_name: " Mira ", last_name: " Tan ", country: " singapore ", include: "yes"}},
    {number: 3, locator: "row 4", values: {source_id: "PL-003", first_name: " Sample ", last_name: " Excluded ", country: " taiwan ", include: "no"}},
  ],
  created_by: "investigator", created_at: "now", data_source_id: "T0003",
});

export const pipelineRevisionFixture = revisionSchema.parse({id: "r1", dataset_id: "people", job_id: "j1", number: 1,
  upload_id: "upload-1", mapping_version: 1, expected_version: 2, request_id: REQUEST_ID,
  status: "ready", source_sha256: "a".repeat(64), preview_digest: "b".repeat(64), counts: {new: 2}, changes: [], errors: [],
  created_by: "investigator", created_at: "now", reviewed_by: null, reviewed_at: null, decision_request_id: null,
  applied_version: null, pipeline: {pipeline_id: pipelineFixture.pipeline_id, version: 2}, engine_version: "1",
  output_sha256: "c".repeat(64),
  pipeline_run: {engine_version: "1", output_sha256: "c".repeat(64), input_rows: 3, output_rows: 2, fields: [], steps: [
    {index: 5, op: "filter", input_rows: 3, output_rows: 2, changed_rows: 1, excluded_rows: [3]}],
    derivations: [{field: "full_name", input_fields: ["first_name", "last_name"], step_indices: [0, 1, 2]}], excluded_rows: [3]},
  transformed_sample_rows: [{number: 1, locator: "row 2", values: {source_id: "PL-001", full_name: "Mira Tan", country_code: "SG"}}],
});

export const joinReferenceFixture = referenceSummarySchema.parse({
  manifest: {dataset_id: "banks", revision_id: "banks-r1", source_sha256: "d".repeat(64), mapping_version: 1,
    pipeline_id: "bank-cleanup", pipeline_version: 1, engine_version: "1", output_sha256: "e".repeat(64),
    snapshot_sha256: "f".repeat(64)},
  dataset_name: "Institutions", revision_number: 1, row_count: 2, fields: ["$display_name", "country"],
  newer_revision_id: "banks-r2",
});

export const joinStepFixture = joinStepSchema.parse({op: "join", field: "bank_id",
  reference: {dataset_id: "banks", revision_id: "banks-r1"}, mode: "left",
  outputs: {$display_name: "institution_name", country: "institution_country"}});

export const joinPipelineFixture = pipelineVersionSchema.parse({...pipelineFixture, pipeline_id: "account-enrichment",
  engine_version: "2", steps: [joinStepFixture]});

export const joinRunFixture = joinRunSchema.parse({reference: joinReferenceFixture.manifest, step_index: 0, field: "bank_id",
  mode: "left", matched_rows: [1, 2], unmatched_rows: [3, 4], outputs: joinStepFixture.outputs,
  derived_fields: {institution_name: ["$display_name"], institution_country: ["country"],
    normalized_institution_name: ["$display_name"]},
  matches: [{primary_row: 1, reference_source_id: "B-1", reference_row: 2, reference_locator: "row 3"},
    {primary_row: 2, reference_source_id: "B-1", reference_row: 2, reference_locator: "row 3"}],
});

export const joinRevisionFixture = revisionSchema.parse({...pipelineRevisionFixture, engine_version: "2",
  pipeline: {pipeline_id: joinPipelineFixture.pipeline_id, version: joinPipelineFixture.version},
  reference_manifest: joinReferenceFixture.manifest,
  pipeline_run: {...pipelineRevisionFixture.pipeline_run, engine_version: "2", input_rows: 4, output_rows: 4, excluded_rows: [],
    steps: [{index: 0, op: "join", input_rows: 4, output_rows: 4, changed_rows: 2, excluded_rows: []}], join: joinRunFixture},
});

export const qualityReportFixture = qualityReportSchema.parse({policy_version: 2, evaluator_version: "1",
  digest: "c".repeat(64), results: [
    {check_id: "names", name: "Names present", severity: "blocking", status: "passed", message: "Every row has a name",
      expected: {required: true}, observed: {evaluated_rows: 2, affected_rows: 0}, affected_rows: []},
    {check_id: "warn-1", name: "Required bank", severity: "warning", status: "failed", message: "Missing in row 2",
      expected: {required: true}, observed: {evaluated_rows: 2, affected_rows: 1},
      affected_rows: [{row_number: 2, locator: "JSON /1", source_id: null}]},
    {check_id: "warn-2", name: "Known country", severity: "warning", status: "not_evaluable",
      message: "No country values to check", expected: {values: ["SG", "TW"]}, observed: {evaluated_rows: 0}, affected_rows: []},
  ]});

export const SEED_COUNTS = {objects: 165, links: 200, assertions: 1244, values: 407, link_types: 17, text_artifacts: 25,
  source_rows: 789, evidence_artifacts: 815, accounted_fields: 5107, sources: 15} as const;

// Task 17's warnings 1, 2, 3, 4 and 6 (contract D-23 leaves out the fifth).
export const SEED_WARNINGS = [
  "Synthetic seed export of old Ontograph. Allegations and risk labels are not reviewed findings.",
  "Original reports and PDFs are absent. Text artifacts contain only the 25 exported Text contents.",
  "Every value keeps its data source: one of 7 agencies, one of 7 text categories, or Ontograph seed for the export's own columns.",
  "Teams read seeded values only through the data sources an admin grants them.",
  "Realistic names and locations may collide with real people. Review before any public demonstration.",
] as const;

export const seedBatchJson = {
  id: "b-1", status: "ready", source_sha256: "a".repeat(64), mapping_version: "ontograph-seed-v1", expected_version: 7,
  counts: SEED_COUNTS,
  mappings: [{table: "Person", object_type: "person", columns: ["id", "name", "nationality"]},
    {table: "Edge", object_type: null, columns: ["id", "source", "target"]}],
  warnings: [...SEED_WARNINGS], errors: [], changes: [], created_at: "2026-11-24T08:00:00+00:00",
  reviewed_by: null, reviewed_at: null, created_by: "ben",
};
export const seedBatchFixture = importBatchSchema.parse(seedBatchJson);

export const eligible: Eligibility = {status: "ready", can_approve: true, reason: null, error: "", reload() {}};

export type RenderedButton = {readonly attrs: string; readonly text: string};

const ENTITIES: Readonly<Record<string, string>> = {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": "\"", "&#x27;": "'", "&#39;": "'"};

export function textOf(html: string): string {
  return html.replace(/<[^>]*>/g, "").replace(/&(?:amp|lt|gt|quot|#x27|#39);/g, entity => ENTITIES[entity] ?? entity);
}

export function buttons(html: string): RenderedButton[] {
  return [...html.matchAll(/<button\b([^>]*)>([\s\S]*?)<\/button>/g)]
    .map(match => ({attrs: match[1] ?? "", text: textOf(match[2] ?? "").trim()}));
}

export function buttonAttrs(html: string, label: string): string | null {
  return buttons(html).find(button => button.text === label)?.attrs ?? null;
}

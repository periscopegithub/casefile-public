import { z } from "zod";
import { pipelineRevisionFields, pipelineRunSchema, pipelineSourceRowSchema } from "./pipelineContracts";
import { qualityReportSchema } from "./qualityContracts";

const digest = z.string().regex(/^[0-9a-f]{64}$/);
const version = z.number().int().min(1);
export const datasetKindSchema = z.enum(["object", "relationship"]);
export const createDatasetSchema = z.object({
  name: z.string().trim().min(1).max(120), kind: datasetKindSchema,
  type_id: z.string().min(1), type_version: version, request_id: z.uuid(),
});
export const datasetSchema = createDatasetSchema.extend({
  id: z.string(), created_by: z.string(), created_at: z.string(),
});
export const datasetUploadSchema = z.object({
  id: z.string(), dataset_id: z.string(), filename: z.string(),
  format: z.enum(["csv", "json"]), source_sha256: digest, size_bytes: z.number().int(),
  row_count: z.number().int(), fields: z.array(z.string()),
  sample_rows: z.array(z.object({ number: z.number().int(), locator: z.string(), values: z.record(z.string(), z.json()) })),
  created_by: z.string(), created_at: z.string(), data_source_id: z.string().default(""),
});
const endpoint = z.object({ dataset_id: z.string().min(1), field: z.string().min(1) });
export const mappingRecipeSchema = z.object({
  source_id_field: z.string().min(1), display_name_field: z.string().min(1).nullable(),
  properties: z.record(z.string(), z.string().min(1)), ignored_fields: z.array(z.string()),
  source: endpoint.nullable(), target: endpoint.nullable(),
});
export const mappingVersionSchema = mappingRecipeSchema.extend({
  dataset_id: z.string(), version, request_id: z.uuid(),
  created_by: z.string(), created_at: z.string(),
});
export const revisionSchema = z.object({
  ...pipelineRevisionFields,
  pipeline_run: pipelineRunSchema.nullable().default(null),
  transformed_sample_rows: z.array(pipelineSourceRowSchema).default([]),
  id: z.string(), dataset_id: z.string(), job_id: z.string(), number: version,
  upload_id: z.string(), mapping_version: version, expected_version: version, request_id: z.uuid(),
  status: z.enum(["queued", "running", "ready", "blocked", "approved", "rejected", "cancelled", "failed"]),
  source_sha256: digest, preview_digest: z.union([digest, z.literal("")]).default(""),
  counts: z.record(z.string(), z.number().int()).default({}),
  changes: z.array(z.object({
    source_id: z.string(), record_id: z.string().nullable().default(null),
    status: z.enum(["new", "unchanged", "changed", "missing"]),
    fields: z.array(z.object({ field: z.string(), before_present: z.boolean(), before: z.json().default(null),
      after_present: z.boolean(), after: z.json().default(null) })).default([]),
  })).default([]),
  errors: z.array(z.object({ row: z.number().int().nullable().default(null), field: z.string().nullable().default(null),
    message: z.string() })).default([]),
  created_by: z.string(), created_at: z.string(),
  reviewed_by: z.string().nullable().default(null), reviewed_at: z.string().nullable().default(null),
  decision_request_id: z.uuid().nullable().default(null), applied_version: version.nullable().default(null),
  quality_policy_version: version.nullable().default(null), quality_report: qualityReportSchema.nullable().default(null),
  acknowledged_warning_ids: z.array(z.string()).default([]),
  type_version: version.optional(),
});
export const revisionDecisionSchema = z.object({
  ...pipelineRevisionFields,
  source_sha256: digest, mapping_version: version, preview_digest: digest,
  expected_version: version, request_id: z.uuid(), acknowledged: z.literal(true),
  quality_policy_version: version.nullable().default(null), quality_report_digest: digest.nullable().default(null),
  acknowledged_warning_ids: z.array(z.string()).default([]),
});
export const datasetPropertySchema = z.object({
  name: z.string(), label: z.string(),
  kind: z.enum(["text", "integer", "number", "boolean", "date", "timestamp", "json"]),
  nullable: z.boolean().default(false), deprecated: z.boolean().default(false),
});
const typeStatus = z.enum(["experimental", "active", "deprecated"]);
export const datasetTypesSchema = z.object({
  object_types: z.array(z.object({
    id: z.string(), label: z.string(), status: typeStatus,
    definition: z.object({ id: z.string(), version: version.default(1), label: z.string(),
      properties: z.array(datasetPropertySchema) }),
  })),
  link_types: z.array(z.object({
    id: z.string(), label: z.string(), status: typeStatus,
    definition: z.object({ id: z.string(), version: version.default(1), label: z.string(),
      directional: z.boolean().default(false),
      allowed_pairs: z.array(z.object({ source: z.string(), target: z.string() })),
      properties: z.array(datasetPropertySchema).default([]) }),
  })),
});
export type Dataset = z.infer<typeof datasetSchema>;
export type DatasetUpload = z.infer<typeof datasetUploadSchema>;
export type MappingRecipe = z.infer<typeof mappingRecipeSchema>;
export type MappingVersion = z.infer<typeof mappingVersionSchema>;
export type DatasetRevision = z.infer<typeof revisionSchema>;
export type DatasetTypes = z.infer<typeof datasetTypesSchema>;
export type DatasetProperty = z.infer<typeof datasetPropertySchema>;
export type CreateDataset = Omit<z.infer<typeof createDatasetSchema>, "request_id">;
export type RevisionDecision = z.infer<typeof revisionDecisionSchema>;

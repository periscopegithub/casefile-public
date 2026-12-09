import { z } from "zod";
import { referenceManifestSchema } from "../data/joinContracts";
import { pipelineRefSchema, pipelineVersionSchema } from "../data/pipelineContracts";
import { qualityReportSchema } from "../data/qualityContracts";

const digest = z.string().regex(/^[0-9a-f]{64}$/);
const version = z.number().int().positive();
const count = z.number().int().nonnegative();
const property = z.string().min(1).max(200).regex(/\S/);
const decimal = z.string().regex(/^-?\d+(?:\.\d+)?$/);

export const summaryMeasureSchema = z.discriminatedUnion("op", [
  z.strictObject({ op: z.literal("count"), name: property }),
  z.strictObject({ op: z.literal("sum"), name: property, property, currency_property: property.nullable().default(null) }),
]);
export const summaryDefinitionSchema = z.object({
  dataset_id: property, group_by: z.array(property).max(3), measures: z.array(summaryMeasureSchema).min(1).max(10),
}).superRefine((value, context) => {
  if (new Set(value.group_by).size !== value.group_by.length) {
    context.addIssue({ code: "custom", message: "Grouping properties must be unique." });
  }
  if (new Set(value.measures.map(item => item.name)).size !== value.measures.length) {
    context.addIssue({ code: "custom", message: "Measure names must be unique." });
  }
  for (const measure of value.measures) {
    if (measure.op !== "sum") continue;
    const name = measure.property.toLowerCase();
    const currency = measure.currency_property
      ?? (["balance", "amount"].includes(name) || name.endsWith("_minor") ? "currency" : null);
    if (currency && !value.group_by.includes(currency)) {
      context.addIssue({ code: "custom", message: `Sum of ${measure.property} requires grouping by ${currency}.` });
    }
  }
});
export const summarySchema = z.object({
  id: z.string(), name: z.string(), request_id: z.uuid(), created_by: z.string(), created_at: z.string(),
});
export const summaryVersionSchema = summaryDefinitionSchema.safeExtend({
  summary_id: z.string(), version, request_id: z.uuid(), engine_version: z.string(), created_by: z.string(),
  created_at: z.string(),
});
export const summaryGroupKeySchema = z.discriminatedUnion("kind", [
  z.object({ property: z.string(), kind: z.literal("missing"), value: z.null().default(null) }),
  z.object({ property: z.string(), kind: z.literal("null"), value: z.null().default(null) }),
  z.object({ property: z.string(), kind: z.literal("string"), value: z.string() }),
  z.object({ property: z.string(), kind: z.literal("number"), value: decimal }),
  z.object({ property: z.string(), kind: z.literal("boolean"), value: z.boolean() }),
]);
const measureResultFields = {
  name: z.string(), source_ids: z.array(z.string()), missing_count: count.default(0), null_count: count.default(0),
};
export const summaryGroupSchema = z.object({
  keys: z.array(summaryGroupKeySchema), input_rows: count, source_ids: z.array(z.string()),
  measures: z.array(z.discriminatedUnion("op", [
    z.object({ ...measureResultFields, op: z.literal("count"), value: count }),
    z.object({ ...measureResultFields, op: z.literal("sum"), value: decimal.nullable() }),
  ])),
});
export const summaryResultSchema = z.object({
  engine_version: z.string(), input_rows: count.max(1000), groups: z.array(summaryGroupSchema).max(1000),
  result_sha256: digest, lineage_sha256: digest,
});
export const summaryInputManifestSchema = z.object({
  dataset_id: z.string(), revision_id: z.string(), source_sha256: digest, mapping_version: version,
  pipeline: pipelineRefSchema.nullable(), engine_version: z.string().nullable(), output_sha256: digest.nullable(),
  preview_digest: digest, reference_manifest: referenceManifestSchema.nullable(), snapshot_sha256: digest,
  quality_report_digest: digest.nullable(), acknowledged_warning_ids: z.array(z.string()).default([]),
});
export const summaryCitationSchema = z.object({
  dataset_id: z.string(), revision_id: z.string(), upload_id: z.string(), source_sha256: digest,
  row_number: version, locator: z.string(), quote: z.string().min(1).max(1500),
});
export const summarySourceRowSchema = z.object({
  source_id: z.string(), record_id: z.string(), row_number: version, locator: z.string(),
  values: z.record(z.string(), z.json()), raw_values: z.record(z.string(), z.json()), source: summaryCitationSchema,
  property_fields: z.record(z.string(), z.string()), pipeline: pipelineVersionSchema.nullable(),
  reference_source: summaryCitationSchema.nullable(), reference_values: z.record(z.string(), z.json()).nullable(),
  reference_property_fields: z.record(z.string(), z.string()).default({}),
  reference_pipeline: pipelineVersionSchema.nullable(),
});
export const summaryRunSchema = z.object({
  id: z.string(), summary_id: z.string(), dataset_id: z.string(), job_id: z.string(),
  definition_version: version, input_revision_id: z.string(), expected_version: version, request_id: z.uuid(),
  status: z.enum(["queued", "running", "ready", "blocked", "cancelled", "published", "rejected", "failed"]),
  definition_sha256: digest, engine_version: z.string(), created_by: z.string(), created_at: z.string(),
  input_manifest: summaryInputManifestSchema.nullable().default(null), manifest_sha256: digest.nullable().default(null),
  input_quality_report: qualityReportSchema.nullable().default(null),
  input_acknowledged_warning_ids: z.array(z.string()).default([]),
  source_rows: z.array(summarySourceRowSchema).default([]), source_lineage_sha256: digest.nullable().default(null),
  result: summaryResultSchema.nullable().default(null), result_sha256: digest.nullable().default(null),
  lineage_sha256: digest.nullable().default(null), errors: z.array(z.string()).default([]),
  reviewed_by: z.string().nullable().default(null), reviewed_at: z.string().nullable().default(null),
  decision_request_id: z.uuid().nullable().default(null), decision_sha256: digest.nullable().default(null),
  publication_id: z.string().nullable().default(null), applied_version: version.nullable().default(null),
});
export const summaryDecisionSchema = z.object({
  definition_version: version, input_revision_id: z.string(), expected_version: version, definition_sha256: digest,
  engine_version: z.string(), manifest_sha256: digest.nullable(), source_lineage_sha256: digest.nullable(),
  result_sha256: digest.nullable(), lineage_sha256: digest.nullable(), acknowledged: z.literal(true),
});

export type Summary = z.infer<typeof summarySchema>;
export type SummaryDefinition = z.infer<typeof summaryDefinitionSchema>;
export type SummaryVersion = z.infer<typeof summaryVersionSchema>;
export type SummaryMeasure = z.infer<typeof summaryMeasureSchema>;
export type SummaryGroup = z.infer<typeof summaryGroupSchema>;
export type SummaryGroupKey = z.infer<typeof summaryGroupKeySchema>;
export type SummaryRun = z.infer<typeof summaryRunSchema>;
export type SummarySourceRow = z.infer<typeof summarySourceRowSchema>;
export type SummaryCitation = z.infer<typeof summaryCitationSchema>;

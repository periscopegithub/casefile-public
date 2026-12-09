import { z } from "zod";

const digest = z.string().regex(/^[0-9a-f]{64}$/);
const field = z.string().min(1).max(200).regex(/\S/);
const row = z.number().int().positive();
export const joinReferenceSchema = z.strictObject({ dataset_id: z.string().min(1).max(80), revision_id: z.string().min(1).max(80) });
export const joinModeSchema = z.enum(["left", "inner"]);
export const joinStepSchema = z.strictObject({
  op: z.literal("join"), field, reference: joinReferenceSchema, mode: joinModeSchema,
  outputs: z.record(field, field).refine(outputs => Object.keys(outputs).length > 0 && Object.keys(outputs).length <= 100,
    "Select between 1 and 100 reference fields.").refine(outputs => new Set(Object.values(outputs)).size === Object.values(outputs).length,
    "Each reference field needs a unique output name."),
});
export const referenceManifestSchema = z.strictObject({
  dataset_id: z.string(), revision_id: z.string(), source_sha256: digest,
  mapping_version: z.number().int().positive(), pipeline_id: z.string().nullable(), pipeline_version: z.number().int().positive().nullable(),
  engine_version: z.string().nullable(), output_sha256: digest.nullable(), snapshot_sha256: digest,
});
export const referenceSummarySchema = z.strictObject({
  manifest: referenceManifestSchema, dataset_name: z.string(), revision_number: row, row_count: z.number().int().nonnegative(),
  fields: z.array(z.string()), newer_revision_id: z.string().nullable(),
});
export const joinRunSchema = z.strictObject({
  reference: referenceManifestSchema, step_index: z.number().int().nonnegative(), field: z.string(), mode: joinModeSchema,
  matched_rows: z.array(row), unmatched_rows: z.array(row), outputs: z.record(z.string(), z.string()),
  derived_fields: z.record(z.string(), z.array(z.string())),
  matches: z.array(z.strictObject({ primary_row: row, reference_source_id: z.string(), reference_row: row, reference_locator: z.string() })),
});
export type JoinStep = z.infer<typeof joinStepSchema>;
export type ReferenceManifest = z.infer<typeof referenceManifestSchema>;
export type ReferenceSummary = z.infer<typeof referenceSummarySchema>;
export type JoinRun = z.infer<typeof joinRunSchema>;
export type JoinReference = z.infer<typeof joinReferenceSchema>;

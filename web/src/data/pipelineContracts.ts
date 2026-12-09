import { z } from "zod";
import { joinRunSchema, joinStepSchema, referenceManifestSchema } from "./joinContracts";

const field = z.string().min(1).max(200).regex(/\S/);
const count = z.number().int().nonnegative();
export const pipelineFilterValueSchema = z.union([z.string(), z.number().finite(), z.boolean(), z.null()]);
export const pipelineDigestSchema = z.string().regex(/^[0-9a-f]{64}$/);
export const pipelineOpSchema = z.enum(["trim", "uppercase", "lowercase", "lookup", "concat", "filter", "join"]);
export const pipelineStepSchema = z.discriminatedUnion("op", [
  joinStepSchema,
  z.strictObject({ op: z.literal("trim"), field, output: field }),
  z.strictObject({ op: z.literal("uppercase"), field, output: field }),
  z.strictObject({ op: z.literal("lowercase"), field, output: field }),
  z.strictObject({ op: z.literal("lookup"), field, output: field, values: z.record(z.string(), z.string()) }),
  z.strictObject({ op: z.literal("concat"), fields: z.array(field).min(1).max(100), separator: z.string(), output: field }),
  z.strictObject({ op: z.literal("filter"), field, mode: z.enum(["keep", "exclude"]),
    predicate: z.enum(["equals", "in", "missing", "null"]), value: pipelineFilterValueSchema.default(null), values: z.array(pipelineFilterValueSchema).default([]) }),
]);
export const pipelineStepsSchema = z.array(pipelineStepSchema).max(20)
  .refine(steps => steps.filter(step => step.op === "join").length <= 1, "Use at most one join per recipe.");
export const pipelineRefSchema = z.strictObject({ pipeline_id: z.string().min(1), version: z.number().int().positive() });
export const createPipelineSchema = z.strictObject({ name: z.string().trim().min(1).max(120), request_id: z.uuid() });
export const savePipelineVersionSchema = z.strictObject({ steps: pipelineStepsSchema, request_id: z.uuid() });
export const pipelineSchema = createPipelineSchema.extend({
  id: z.string(), created_by: z.string(), created_at: z.string(),
});
export const pipelineVersionSchema = savePipelineVersionSchema.extend({
  pipeline_id: z.string(), version: z.number().int().positive(), engine_version: z.enum(["1", "2"]),
  created_by: z.string(), created_at: z.string(),
});
export const pipelineRunSchema = z.strictObject({
  join: joinRunSchema.nullable().optional(),
  engine_version: z.string(), output_sha256: pipelineDigestSchema, input_rows: count, output_rows: count,
  fields: z.array(z.string()), steps: z.array(z.strictObject({
    index: count, op: pipelineOpSchema, input_rows: count, output_rows: count, changed_rows: count, excluded_rows: z.array(count),
  })), derivations: z.array(z.strictObject({ field: z.string(), input_fields: z.array(z.string()), step_indices: z.array(count) })),
  excluded_rows: z.array(count),
});
export const pipelineRevisionFields = {
  reference_manifest: referenceManifestSchema.nullable().default(null),
  pipeline: pipelineRefSchema.nullable().default(null), engine_version: z.string().nullable().default(null),
  output_sha256: pipelineDigestSchema.nullable().default(null),
};
export const pipelineSourceRowSchema = z.strictObject({ number: z.number().int(), locator: z.string(), values: z.record(z.string(), z.json()) });
export type Pipeline = z.infer<typeof pipelineSchema>;
export type PipelineVersion = z.infer<typeof pipelineVersionSchema>;
export type PipelineRef = z.infer<typeof pipelineRefSchema>;
export type PipelineStep = z.infer<typeof pipelineStepSchema>;
export type PipelineOp = z.infer<typeof pipelineOpSchema>;
export type PipelineFilterValue = z.infer<typeof pipelineFilterValueSchema>;

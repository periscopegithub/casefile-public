import { z } from "zod";
import { datasetSchema, revisionSchema } from "./datasetContracts";

export const dependencySchema = z.object({
  dataset_id: z.string(), dataset_name: z.string(), revision_id: z.string(), revision_number: z.number().int(),
  latest_revision_id: z.string().nullable(), latest_revision_number: z.number().int().nullable(), newer_available: z.boolean(),
});
export const consumerSchema = z.object({
  dataset_id: z.string(), dataset_name: z.string(), revision_id: z.string(), revision_number: z.number().int(),
});
export const summaryConsumerSchema = z.object({
  summary_id: z.string(), summary_name: z.string(), run_id: z.string(), definition_version: z.number().int().positive(),
  input_revision_id: z.string(), input_revision_number: z.number().int().positive(),
  latest_revision_id: z.string().nullable(), latest_revision_number: z.number().int().positive().nullable(), newer_available: z.boolean(),
});
export const datasetOperationSchema = z.object({
  dataset: datasetSchema, latest_published: revisionSchema.nullable(), latest_run: revisionSchema.nullable(),
  active_quality_version: z.number().int().positive().nullable(), upstream: dependencySchema.nullable(),
  downstream: z.array(consumerSchema),
  summary_consumers: z.array(summaryConsumerSchema).default([]),
});
export type DatasetOperation = z.infer<typeof datasetOperationSchema>;

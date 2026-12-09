import { z } from "zod";

export const publishedRunRefSchema = z.strictObject({ summary_id: z.string().min(1).max(80), run_id: z.string().min(1).max(80) });
export const analyticalContextSchema = z.strictObject({ runs: z.array(publishedRunRefSchema).max(2) }).superRefine((value, ctx) => {
  if (new Set(value.runs.map(run => run.run_id)).size !== value.runs.length)
    ctx.addIssue({ code: "custom", message: "Select distinct published runs." });
  if (value.runs.length === 2 && value.runs[0]?.summary_id !== value.runs[1]?.summary_id)
    ctx.addIssue({ code: "custom", message: "Comparison requires runs of the same summary." });
});
const count = z.number().int().nonnegative();
const exactValue = z.union([z.number().int(), z.string(), z.null()]);
const referenceUnits = { unit: z.enum(["count", "minor_units", "numeric"]).default("numeric"), currency: z.string().nullable().default(null) };
export const analyticalReferenceSchema = z.discriminatedUnion("kind", [
  z.strictObject({ kind: z.literal("evidence"), id: z.string(), evidence_id: z.string(), quote: z.string().min(1).max(1500), locator: z.string() }),
  z.strictObject({ kind: z.literal("source"), id: z.string(), dataset_id: z.string(), revision_id: z.string(), upload_id: z.string(),
    source_sha256: z.string(), row_number: z.number().int(), locator: z.string(), quote: z.string().min(1).max(1500) }),
  z.strictObject({ kind: z.literal("summary"), id: z.string(), summary_id: z.string(), run_id: z.string(), input_revision_id: z.string(),
    result_sha256: z.string(), group_index: count, group_key: z.string(), measure: z.string(), value: exactValue,
    contributing_count: count, missing_count: count, null_count: count, ...referenceUnits }),
  z.strictObject({ kind: z.literal("comparison"), id: z.string(), summary_id: z.string(), earlier_run_id: z.string(), later_run_id: z.string(),
    group_key: z.string(), measure: z.string(), earlier: exactValue, later: exactValue, difference: z.string().nullable(),
    change: z.enum(["added", "absent", "changed", "unchanged"]), ...referenceUnits }),
]);
// Loose like the server's NextStep: the client action registry checks the action and params when a step is clicked.
export const nextStepSchema = z.object({ label: z.string().min(1).max(80), action: z.string().min(1).max(64), params: z.record(z.string(), z.json()) });
export const analyticalResultSchema = z.strictObject({
  interpretation: z.string().max(3000),
  claims: z.array(z.strictObject({ interpretation: z.string().min(1).max(1800), reference_ids: z.array(z.string()).min(1).max(12) })).max(12),
  limitations: z.array(z.string()).max(8), abstained: z.boolean(),
  next_steps: z.array(nextStepSchema).max(3).default([]),
  label: z.literal("AI interpretation · not a reviewed finding"), references: z.array(analyticalReferenceSchema).max(96),
});
export type AnalyticalContext = z.infer<typeof analyticalContextSchema>;
export type AnalyticalReference = z.infer<typeof analyticalReferenceSchema>;
export type AnalyticalResult = z.infer<typeof analyticalResultSchema>;
export type NextStep = z.infer<typeof nextStepSchema>;

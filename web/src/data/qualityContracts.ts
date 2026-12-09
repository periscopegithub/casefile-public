import { z } from "zod";

const checkBase = { id: z.string().min(1), name: z.string().trim().min(1), severity: z.enum(["blocking", "warning"]) };
const bounds = { minimum: z.number().finite().nullable().default(null), maximum: z.number().finite().nullable().default(null) };
const orderedBounds = (value: { minimum: number | null; maximum: number | null }) =>
  (value.minimum !== null || value.maximum !== null) && (value.minimum === null || value.maximum === null || value.minimum <= value.maximum);
const scalar = z.union([z.string(), z.boolean(), z.number().finite(), z.null()]);
export const qualityCheckSchema = z.discriminatedUnion("kind", [
  z.object({ ...checkBase, kind: z.literal("required"), property_name: z.string().min(1) }),
  z.object({ ...checkBase, kind: z.literal("allowed_values"), property_name: z.string().min(1), values: z.array(scalar).min(1).max(100) }),
  z.object({ ...checkBase, kind: z.literal("numeric_range"), property_name: z.string().min(1), ...bounds }).refine(orderedBounds),
  z.object({ ...checkBase, kind: z.literal("row_count"), minimum: z.number().int().nonnegative().nullable(), maximum: z.number().int().nonnegative().nullable() }).refine(orderedBounds),
  z.object({ ...checkBase, kind: z.literal("join_match"), minimum_percent: z.number().min(0).max(100) }),
]);
export const qualityPolicySchema = z.object({
  dataset_id: z.string(), version: z.number().int().positive(),
  name: z.string(), checks: z.array(qualityCheckSchema).min(1).max(20), request_id: z.uuid(),
  created_by: z.string(), created_at: z.string(),
});
export const qualityActiveSchema = z.object({ active_version: z.number().int().positive().nullable() });
export const qualityResultSchema = z.object({
  check_id: z.string(), name: z.string(), severity: z.enum(["blocking", "warning"]),
  status: z.enum(["passed", "failed", "not_evaluable"]), message: z.string(), expected: z.json(), observed: z.json(),
  affected_rows: z.array(z.object({ row_number: z.number().int(), locator: z.string(), source_id: z.string().nullable(),
    present: z.boolean().nullable().default(null), value: z.json().default(null) })),
});
export const qualityReportSchema = z.object({
  policy_version: z.number().int().positive(), evaluator_version: z.string(),
  results: z.array(qualityResultSchema), digest: z.string().regex(/^[0-9a-f]{64}$/),
});
export type QualityCheck = z.infer<typeof qualityCheckSchema>;
export type QualityPolicy = z.infer<typeof qualityPolicySchema>;
export type QualityReport = z.infer<typeof qualityReportSchema>;

export function requiredWarningIds(report: QualityReport | null): string[] {
  return report?.results.filter(result => result.severity === "warning" && result.status !== "passed").map(result => result.check_id) ?? [];
}
export function blocksApproval(report: QualityReport | null): boolean {
  return report?.results.some(result => result.severity === "blocking" && result.status !== "passed") ?? false;
}

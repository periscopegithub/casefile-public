import { z } from "zod";

export const effortSchema = z.enum(["model_default", "none", "low", "medium", "high", "xhigh", "max"]);
export type Effort = z.infer<typeof effortSchema>;
export const effortLabels: Readonly<Record<Effort, string>> = {
  model_default: "Model default", none: "None", low: "Low", medium: "Medium",
  high: "High", xhigh: "Extra high", max: "Max",
};
export const reasoningSchema = z.strictObject({
  effort: effortSchema, capability_registry_version: z.string().min(1),
  time_budget_seconds: z.union([z.literal(120), z.literal(300)]),
});

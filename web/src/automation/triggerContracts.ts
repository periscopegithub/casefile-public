import { z } from "zod";
import { propertyFilterSchema } from "../objectSetContracts";

export const pauseReasonSchema = z.enum(["activator-lost", "flood", "definition-invalid", "effect-failed"]);
export const firingOutcomeSchema = z.enum(["proposed", "approved", "skipped", "refused"]);
export const triggerWatchSchema = z.object({
  kind: z.literal("base"),
  types: z.array(z.string()).default([]),
  q: z.string().default(""),
  filters: z.array(propertyFilterSchema).default([]),
  linked_to: z.array(z.object({ link_type: z.string(), object_id: z.string(), direction: z.enum(["out", "in", "either"]).optional() }))
    .default([]),
  violations: z.boolean().optional(),
});
export const triggerConditionSchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("enters_set") }),
  z.object({ kind: z.literal("property_changed"), properties: z.array(z.string()) }),
  z.object({ kind: z.literal("link_created"), link_type: z.string() }),
]);
export const triggerDefinitionSchema = z.object({
  id: z.string(),
  version: z.number().int(),
  label: z.string(),
  description: z.string().default(""),
  watch: triggerWatchSchema,
  condition: triggerConditionSchema,
  effect: z.object({
    action: z.string(), title: z.string(),
    parameters: z.record(z.string(), z.string()).default({}), cite_source: z.boolean().default(false),
  }),
  max_per_hour: z.number().int().default(100),
});
export const triggerEntrySchema = z.object({
  definition: triggerDefinitionSchema,
  draft: triggerDefinitionSchema.nullable().default(null),
  active_version: z.number().int().nullable(),
  latest_version: z.number().int(),
  status: z.enum(["inactive", "active", "paused"]),
  paused_reason: pauseReasonSchema.nullable().default(null),
  activated_by: z.string().nullable().default(null),
  revision: z.number().int(),
  last_fired_at: z.string().nullable().default(null),
});
export const triggerListSchema = z.array(triggerEntrySchema);
export const triggerFiringSchema = z.object({
  id: z.string(),
  trigger_id: z.string(),
  version: z.number().int(),
  at: z.string(),
  object_id: z.string().nullable().default(null),
  link_id: z.string().nullable().default(null),
  outcome: firingOutcomeSchema,
  detail: z.string().default(""),
  proposal_id: z.string().nullable().default(null),
});
export const triggerFiringListSchema = z.array(triggerFiringSchema);

export type PauseReason = z.infer<typeof pauseReasonSchema>;
export type FiringOutcome = z.infer<typeof firingOutcomeSchema>;
export type TriggerCondition = z.infer<typeof triggerConditionSchema>;
export type TriggerDefinition = z.infer<typeof triggerDefinitionSchema>;
export type TriggerEntry = z.infer<typeof triggerEntrySchema>;
export type TriggerFiring = z.infer<typeof triggerFiringSchema>;

export const PAUSE_TEXT: Readonly<Record<PauseReason, string>> = {
  "activator-lost": "Paused: the approver who activated it lost access",
  flood: "Paused: too many firings",
  "definition-invalid": "Paused: the definition no longer fits the schema",
  "effect-failed": "Paused: the action refused three times in a row",
};
export const OUTCOME_LABELS: Readonly<Record<FiringOutcome, string>> = {
  proposed: "Proposed", approved: "Approved", skipped: "Skipped", refused: "Refused",
};

export function triggerStatusText(entry: TriggerEntry): string {
  if (entry.status === "paused") return entry.paused_reason ? PAUSE_TEXT[entry.paused_reason] : "Paused";
  return entry.status === "active" ? "Active" : "Inactive";
}

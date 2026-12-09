import { z } from "zod";
import { graphStateSchema } from "../graphContracts";
import { summaryRunSchema, summaryVersionSchema } from "./summaryContracts";

const title = z.string().min(1).max(120).regex(/\S/);
const base = { id: z.uuid(), title };
const summary = { summary_id: z.string().min(1).max(80), run_id: z.string().min(1).max(80) };
export const dashboardPanelSchema = z.discriminatedUnion("kind", [
  z.strictObject({ ...base, kind: z.literal("summary_table"), ...summary }),
  z.strictObject({ ...base, kind: z.literal("summary_bar"), ...summary, measure: z.string().min(1).max(200).regex(/\S/),
    currency: z.string().min(1).max(200).regex(/\S/).nullable() }),
  z.strictObject({ ...base, kind: z.literal("graph_link"), state: graphStateSchema }),
]);
const panels = z.array(dashboardPanelSchema).max(12)
  .refine(items => new Set(items.map(item => item.id)).size === items.length, "Panel IDs must be unique.");
export const dashboardDraftSchema = z.object({ title, panels });
export const dashboardVersionSchema = dashboardDraftSchema.extend({
  dashboard_id: z.string(), version: z.number().int().positive(), request_id: z.uuid(),
  expected_version: z.number().int().positive().nullable(), created_by: z.string(), created_at: z.string(),
});
export const dashboardEntrySchema = z.object({
  id: z.string(), title, version: z.number().int().positive(), created_by: z.string(), created_at: z.string(),
  updated_at: z.string(), data_source_id: z.string().default(""),
});
export const resolvedPanelSchema = z.object({
  panel_id: z.uuid(), status: z.enum(["available", "unavailable"]), message: z.string().nullable().default(null),
  run: summaryRunSchema.nullable(), definition: summaryVersionSchema.nullable(), newer_run_id: z.string().nullable(),
  graph: graphStateSchema.nullable(),
});
export type DashboardPanel = z.infer<typeof dashboardPanelSchema>;
export type DashboardDraft = z.infer<typeof dashboardDraftSchema>;
export type DashboardVersion = z.infer<typeof dashboardVersionSchema>;
export type DashboardEntry = z.infer<typeof dashboardEntrySchema>;
export type ResolvedPanel = z.infer<typeof resolvedPanelSchema>;

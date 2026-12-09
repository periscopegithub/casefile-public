import { z } from "zod";
import { reasoningSchema } from "../personalReasoning";
import { analyticalContextSchema, analyticalResultSchema } from "./analyticalContracts";

export const citationSchema = z.object({
  evidence_id: z.string(),
  quote: z.string(),
  locator: z.string(),
});
export const investigationSchema = z.object({
  summary: z.string(),
  findings: z.array(
    z.object({
      statement: z.string(),
      kind: z.enum(["source_assertion", "hypothesis"]),
      citations: z.array(citationSchema),
    }),
  ),
  alternatives: z.array(z.string()),
  gaps: z.array(z.string()),
  next_steps: z.array(z.string()),
  abstained: z.boolean(),
});
export const toolStepSchema = z.object({
  tool: z.string(),
  summary: z.string(),
  evidence_ids: z.array(z.string()),
});
export const runSchema = z.object({
  id: z.string(),
  question: z.string(),
  status: z.enum(["queued", "running", "completed", "failed", "cancelled"]),
  mode: z.enum(["live", "evidence_search", "personal"]),
  created_at: z.string(),
  result: investigationSchema.nullable(),
  analytical_context: analyticalContextSchema.nullable().optional(),
  analytical_result: analyticalResultSchema.nullable().optional(),
  reasoning: reasoningSchema.nullable().optional(),
  steps: z.array(toolStepSchema),
  error: z.string().nullable(),
  model: z.string(),
  prompt_version: z.string().default(""),
  attempts: z.number(),
});
export type Citation = z.infer<typeof citationSchema>;
export type Investigation = z.infer<typeof investigationSchema>;
export type Run = z.infer<typeof runSchema>;

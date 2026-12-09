import type { KyInstance } from "ky";
import { z } from "zod";
import { viewContextSchema } from "../copilot/viewContextContract";
import { reasoningSchema } from "../personalReasoning";
import { analyticalContextSchema } from "./analyticalContracts";

const tokenCount = z.number().int().nonnegative();
export const analyticalTraceSchema = z.strictObject({
  run_id: z.string(), user_id: z.string(), model: z.string(), context: analyticalContextSchema,
  prompt_version: z.string(), connection_generation: z.string(), dispatches: tokenCount.max(4),
  reasoning: reasoningSchema.nullable().default(null),
  outcome: z.enum(["queued", "running", "completed", "failed", "cancelled", "interrupted"]),
  provider: z.string().max(128).nullable().default(null),
  view: viewContextSchema.optional(),
  dropped_next_steps: z.number().int().min(0).max(3).default(0),
  tools: z.array(z.strictObject({
    sequence: z.number().int(), output_sha256: z.string(), reference_ids: z.array(z.string()), tool_version: z.string(),
    outcome: z.enum(["started", "completed", "failed"]),
    plugin: z.string().max(128).nullable().default(null), refusal: z.string().max(200).nullable().default(null),
    call: z.strictObject({
      tool: z.string().min(1).max(64).regex(/^[a-z][a-z0-9_]*$/),
      query: z.string().max(500), object_id: z.string().max(80), summary_id: z.string().max(80), run_id: z.string().max(80),
      other_run_id: z.string().max(80), group_index: tokenCount.max(999), measure: z.string().max(200), offset: tokenCount.max(2000),
      object_set: z.string().max(4000).default(""),
      other_object_id: z.string().max(80).default(""), max_hops: z.number().int().min(0).max(99).default(0),
      follow_direction: z.boolean().default(false), object_ids: z.array(z.string().min(1).max(80)).max(50).default([]),
    }),
  })),
  usage: z.array(z.strictObject({ request: z.number().int(), input_tokens: tokenCount, output_tokens: tokenCount, total_tokens: tokenCount })),
});
export type AnalyticalTrace = z.infer<typeof analyticalTraceSchema>;
export type TraceScope = { readonly conversationId: string; readonly turnId: string; readonly runId: string };

export async function loadAnalyticalTrace(api: KyInstance, scope: TraceScope, signal: AbortSignal): Promise<AnalyticalTrace> {
  const path = `conversations/${encodeURIComponent(scope.conversationId)}/turns/${encodeURIComponent(scope.turnId)}/trace`;
  const trace = analyticalTraceSchema.parse(await api.get(path, { signal }).json());
  if (trace.run_id !== scope.runId) throw new TypeError("Trace response does not match this turn.");
  return trace;
}

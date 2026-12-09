import { runSchema } from "./runContracts";

export const controlRun = runSchema.parse({ id: "synthetic-run", question: "Find synthetic sources", mode: "personal", status: "running",
  created_at: "2026-10-11T00:00:00Z", result: null, steps: [], error: null, model: "synthetic-model", attempts: 0,
  reasoning: { effort: "high", capability_registry_version: "synthetic-v1", time_budget_seconds: 300 } });
export const rejectedCitation = 'Answer contains a reference that was not retrieved: "[[summary:abc123]]"';

import { describe, expect, it } from "vitest";
import { runSchema } from "./runContracts";
import { turnPayloadKey, turnRequestSchema } from "./chatContracts";
import { analyticalContextSchema, analyticalReferenceSchema, analyticalResultSchema } from "./analyticalContracts";
import { analyticalResult } from "./analyticalTestFixtures";

const context = { runs: [{ summary_id: "balances", run_id: "published-1" }] };
const payload = { question: "Explain this result", mode: "personal", selected_ids: [], analytical_context: context } as const;
describe("personal analytical contracts", () => {
  it("accepts server units and defaults older references to numeric with no currency", () => {
    for (const reference of analyticalResult.references) {
      if (reference.kind !== "summary" && reference.kind !== "comparison") continue;
      const { unit, currency, ...older } = reference;
      expect(analyticalReferenceSchema.parse(older)).toMatchObject({ unit: "numeric", currency: null });
      expect(analyticalReferenceSchema.parse(reference)).toMatchObject({ unit, currency });
      expect(analyticalReferenceSchema.safeParse({ ...reference, unit: "dollars" }).success).toBe(false);
    }
  });
  it("rejects duplicate, unrelated, or more than two runs", () => {
    const first = { summary_id: "balances", run_id: "one" };
    const second = { summary_id: "balances", run_id: "two" };
    expect(analyticalContextSchema.safeParse({ runs: [first, second] }).success).toBe(true);
    for (const runs of [[first, first], [first, { ...second, summary_id: "unrelated" }], [first, second, { ...first, run_id: "three" }]])
      expect(analyticalContextSchema.safeParse({ runs }).success).toBe(false);
  });
  it("preserves personal mode and exact pinned context through request parsing", () => {
    const request = turnRequestSchema.safeParse({ ...payload, request_id: crypto.randomUUID() });
    expect(request.success && request.data).toMatchObject(payload);
  });
  it("includes analytical context in uncertain request identity", () => {
    const base = { question: "Explain this result", mode: "evidence_search" as const, selected_ids: [], analytical_context: null };
    expect(turnPayloadKey({ ...base, ...{ analytical_context: context } })).not.toBe(turnPayloadKey(base));
  });
  it("retains server analytical results without decimal conversion", () => {
    const result = { interpretation: "Value [[ref-1]]", claims: [], limitations: [], abstained: false,
      label: "AI interpretation · not a reviewed finding", references: [{ kind: "summary", id: "ref-1", summary_id: "balances",
        run_id: "published-1", input_revision_id: "input-1", result_sha256: "a".repeat(64), group_index: 0,
        group_key: "[]", measure: "Balance", value: "9007199254740993.0100", contributing_count: 2, missing_count: 1, null_count: 0 }] };
    const parsed = runSchema.safeParse({ id: "r1", question: "Explain", mode: "personal", status: "completed", created_at: "now",
      result: null, steps: [], error: null, model: "chosen", attempts: 1, analytical_context: context, analytical_result: result });
    expect(parsed.success && parsed.data).toMatchObject({ analytical_context: context, analytical_result: result });
  });
  it("keeps an answer's next steps as sent and defaults them to none", () => {
    // Given an answer with two next steps and one without any, when parsed, then the steps are kept loosely and default to [].
    const steps = [{ label: "Find shortest path between these two", action: "graph_find_path", params: { from_id: "tan", to_id: "som" } },
      { label: "A step from a later catalog", action: "a_later_action", params: { nested: { depth: [1, 2] } } }];
    expect(analyticalResultSchema.parse({ ...analyticalResult, next_steps: steps }).next_steps).toEqual(steps);
    const { next_steps: _unused, ...older } = analyticalResult;
    expect(analyticalResultSchema.parse(older).next_steps).toEqual([]);
  });
  it("refuses more than three next steps or a step over the server's bounds", () => {
    // Given steps outside the server's NextStep bounds, when parsed, then the answer is refused.
    const step = { label: "Open the graph", action: "open_graph", params: { object_ids: ["tan"] } };
    for (const next_steps of [[step, step, step, step], [{ ...step, label: "" }], [{ ...step, label: "x".repeat(81) }],
      [{ ...step, action: "a".repeat(65) }]])
      expect(analyticalResultSchema.safeParse({ ...analyticalResult, next_steps }).success).toBe(false);
  });
  it("defaults the prompt version an older run leaves out", () => {
    // Given a run without prompt_version, when parsed, then it is empty; a recorded one is kept.
    const run = { id: "r1", question: "Explain", mode: "personal", status: "completed", created_at: "now", result: null, steps: [],
      error: null, model: "chosen", attempts: 1 };
    expect(runSchema.parse(run).prompt_version).toBe("");
    expect(runSchema.parse({ ...run, prompt_version: "ontograph-copilot-v1" }).prompt_version).toBe("ontograph-copilot-v1");
  });
});

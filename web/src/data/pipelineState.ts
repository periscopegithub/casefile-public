import type { PipelineOp, PipelineRef, PipelineStep, PipelineVersion } from "./pipelineContracts";

export function pinnedPipelineVersion(versions: readonly PipelineVersion[], pinned: PipelineRef): PipelineVersion | null {
  return versions.find(item => item.pipeline_id === pinned.pipeline_id && item.version === pinned.version) ?? null;
}

export function pipelineInputs(step: PipelineStep): readonly string[] {
  switch (step.op) {
    case "concat": return step.fields;
    case "trim": case "uppercase": case "lowercase": case "lookup": case "filter": case "join": return [step.field];
    default: return step satisfies never;
  }
}
export function newPipelineStep(op: PipelineOp, field: string): PipelineStep {
  switch (op) {
    case "trim": case "uppercase": case "lowercase": return { op, field, output: "" };
    case "lookup": return { op, field, output: "", values: {} };
    case "concat": return { op, fields: field ? [field] : [], output: "", separator: " " };
    case "filter": return { op, field, mode: "keep", predicate: "equals", value: "", values: [] };
    case "join": return { op, field, mode: "left", reference: { dataset_id: "", revision_id: "" }, outputs: {} };
    default: return op satisfies never;
  }
}
export function inspectPipeline(rawFields: readonly string[], steps: readonly PipelineStep[], targetKind: "object" | "relationship" = "object") {
  const available = new Set(rawFields);
  const consumed = new Set<string>();
  const outputs = new Set<string>();
  const problems: string[] = [];
  const fieldsBefore: string[][] = [];
  if (steps.length > 20) problems.push("Use at most 20 steps.");
  if (steps.filter(step => step.op === "join").length > 1) problems.push("Use at most one join per recipe.");
  if (targetKind === "relationship" && steps.some(step => step.op === "join")) problems.push("Join recipes require an object target dataset.");
  steps.forEach((step, index) => {
    fieldsBefore.push([...available]);
    for (const input of pipelineInputs(step)) {
      if (!available.has(input)) problems.push(`Step ${index + 1}: ${input || "an input field"} is unavailable. Move its producing step earlier or choose an existing field.`);
      consumed.add(input);
    }
    if (step.op === "join" && !rawFields.includes(step.field)) problems.push(`Step ${index + 1}: a join key must be an original raw field.`);
    const produced = step.op === "join" ? Object.values(step.outputs) : "output" in step ? [step.output] : [];
    for (const output of produced) {
      if (!output.trim()) problems.push(`Step ${index + 1}: name the output field.`);
      else if (available.has(output)) problems.push(`Step ${index + 1}: output ${output} already exists. Choose a new field name.`);
      else {
        available.add(output); outputs.add(output);
        if (available.size > 100) problems.push(`Step ${index + 1}: use at most 100 working fields, including outputs.`);
      }
    }
  });
  return { fields: [...available], consumed: [...consumed], finalOutputs: [...outputs].filter(field => !consumed.has(field)), fieldsBefore, problems };
}
export type PipelineEditorState = {
  readonly pipelineId: string; readonly version: PipelineVersion | null; readonly steps: readonly PipelineStep[];
};
export const emptyPipelineState: PipelineEditorState = { pipelineId: "", version: null, steps: [] };
export type PipelineEditorAction =
  | { readonly type: "pipeline"; readonly id: string }
  | { readonly type: "version"; readonly version: PipelineVersion | null }
  | { readonly type: "edit"; readonly steps: readonly PipelineStep[] };
export function pipelineEditorReducer(state: PipelineEditorState, action: PipelineEditorAction): PipelineEditorState {
  switch (action.type) {
    case "pipeline": return { pipelineId: action.id, version: null, steps: [] };
    case "version": return action.version ? { pipelineId: action.version.pipeline_id, version: action.version, steps: action.version.steps } : { ...state, version: null, steps: [] };
    case "edit": return { ...state, version: null, steps: action.steps };
    default: return action satisfies never;
  }
}
export function movePipelineStep(steps: readonly PipelineStep[], index: number, direction: -1 | 1): readonly PipelineStep[] {
  const target = index + direction;
  const item = steps[index];
  if (!item || target < 0 || target >= steps.length) return steps;
  const result = [...steps];
  result.splice(index, 1); result.splice(target, 0, item);
  return result;
}

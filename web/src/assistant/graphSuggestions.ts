import type {AnalyticalTrace} from './analyticalTrace';
import {showOnGraphSchema, type ShowOnGraph} from './showOnGraph';
import type {ToolStep} from './toolCardContract';

const DEFAULT_HOPS = 4;

function proposed(call: ToolStep['call']): unknown {
  switch (call.tool) {
    case 'analyze_path': return {kind: 'path', source: call.object_id, target: call.other_object_id,
      maxHops: call.max_hops || DEFAULT_HOPS, followDirection: call.follow_direction};
    case 'compare_objects': return {kind: 'compare', left: call.object_id, right: call.other_object_id};
    case 'suggest_graph_view': return {kind: 'objects', ids: call.object_ids};
    default: return null;
  }
}

export function graphSuggestion(step: ToolStep): ShowOnGraph | null {
  if (step.outcome !== 'completed' || step.refusal !== null || !step.reference_ids.length) return null;
  const parsed = showOnGraphSchema.safeParse(proposed(step.call));
  return parsed.success ? parsed.data : null;
}

export function graphSuggestions(trace: AnalyticalTrace | null): ShowOnGraph[] {
  const views = new Map<string, ShowOnGraph>();
  for (const step of trace?.tools ?? []) {
    const view = graphSuggestion(step);
    if (view && !views.has(JSON.stringify(view))) views.set(JSON.stringify(view), view);
  }
  return [...views.values()];
}

export function graphViewLabel(view: ShowOnGraph): string {
  switch (view.kind) {
    case 'path': return 'Find path on graph';
    case 'compare': return 'Compare these two on graph';
    case 'objects': return `Show ${view.ids.length} ${view.ids.length === 1 ? 'object' : 'objects'} on graph`;
    default: {const exhaustive: never = view; return exhaustive;}
  }
}

import {z} from 'zod';
import type {AnalyticalReference} from './analyticalContracts';
import {showOnGraphSchema, type ShowOnGraph} from './showOnGraph';
import type {RecordedStep, ToolCardModule, ToolStep} from './toolCardContract';

const entries = [
  ['search_evidence','harbor/tool-search-evidence','tool-search-evidence','Searched evidence'],
  ['inspect_object','harbor/tool-inspect-object','tool-inspect-object','Inspected objects'],
  ['list_summaries','harbor/tool-list-summaries','tool-list-summaries','Listed summaries'],
  ['inspect_summary','harbor/tool-inspect-summary','tool-inspect-summary','Read summaries'],
  ['compare_summaries','harbor/tool-compare-summaries','tool-compare-summaries','Compared summaries'],
  ['contributions','harbor/tool-contributions','tool-contributions','Read contributing rows'],
  ['case_timeline','harbor/tool-case-timeline','tool-case-timeline','Read timeline'],
  ['query_objects','harbor/tool-query-objects','tool-query-objects','Queried objects'],
  ['analyze_path','harbor/tool-analyze-path','tool-analyze-path','Found a path'],
  ['compare_objects','harbor/tool-compare-objects','tool-compare-objects','Compared two objects'],
  ['suggest_graph_view','harbor/tool-suggest-graph-view','tool-suggest-graph-view','Suggested a graph view'],
] as const;
type StepRegistration={readonly plugin:string;readonly route:string;readonly label:string};
export const stepRegistry = new Map<string,StepRegistration>(entries.map(([tool,plugin,route,label])=>[tool,{plugin,route,label}]));
export function cardRequest(step: ToolStep): string | null {
  const entry = stepRegistry.get(step.call.tool);
  return entry && entry.plugin===step.plugin ? `/api/assistant/cards/${encodeURIComponent(entry.route)}` : null;
}
export function recordedStep(step: ToolStep, references: readonly AnalyticalReference[], numbers?: ReadonlyMap<number,number>): RecordedStep {
  const ids=new Set(step.reference_ids);
  const resolved=references.flatMap((reference,index)=>ids.has(reference.id)?[{number:numbers?.get(index)??index+1,reference}]:[])
    .sort((a,b)=>a.number-b.number);
  const found=new Set(resolved.map(item=>item.reference.id));
  return {input:step.call,references:resolved,unresolvedCount:[...ids].filter(id=>!found.has(id)).length,
    outcome:step.outcome,refusal:step.refusal};
}
export function stepSummary(steps: readonly ToolStep[], active=false): string {
  if (!steps.length) return 'No tool calls recorded';
  const counts=new Map<string,number>();
  for (const step of steps) {
    const label=stepRegistry.get(step.call.tool)?.label ?? step.call.tool;
    counts.set(label,(counts.get(label)??0)+1);
  }
  const refused=steps.filter(step=>step.refusal).length;
  const failed=steps.filter(step=>step.outcome==='failed'&&!step.refusal).length;
  const unfinished=active?0:steps.filter(step=>step.outcome==='started'&&!step.refusal).length;
  return [...counts].map(([label,count])=>`${label} ${count}×`).join(', ')+
    (refused?` · ${refused} refused`:'')+(failed?` · ${failed} failed`:'')+(unfinished?` · ${unfinished} not finished`:'');
}
const moduleSchema=z.object({plugin:z.string(),supportedToolVersions:z.array(z.string()),
  Card:z.custom<ToolCardModule['Card']>(value=>typeof value==='function')});
export function parseCardModule(value: unknown, step: ToolStep): ToolCardModule | null {
  const parsed=moduleSchema.safeParse(value);
  return parsed.success && parsed.data.plugin===step.plugin && parsed.data.supportedToolVersions.includes(step.tool_version)
    ? parsed.data : null;
}
export async function loadToolCard(step: ToolStep): Promise<ToolCardModule | null> {
  const path=cardRequest(step);
  if (!path) return null;
  const module: unknown=await import(/* @vite-ignore */ path);
  return parseCardModule(module,step);
}
// A card builds its view from recorded input, so the host checks it before anything reaches the graph.
export function cardGraphView(view: unknown, show: (view: ShowOnGraph) => void): boolean {
  const parsed=showOnGraphSchema.safeParse(view);
  if (parsed.success) show(parsed.data);
  return parsed.success;
}
// Fields at their default are left out, so steps recorded before a field existed read as before.
const defaults: Readonly<Record<string,unknown>>={group_index:0,offset:0,max_hops:0,follow_direction:false};
export function readableInput(input: ToolStep['call']): string {
  // Contributions requires group_index, so its 0 is the chosen first group rather than a default.
  const required=(key:string)=>key==='group_index'&&input.tool==='contributions';
  return JSON.stringify(Object.fromEntries(Object.entries(input).filter(([key,value])=>
    value!==''&&value!==null&&!(Array.isArray(value)&&!value.length)&&!(defaults[key]===value&&!required(key)))),null,2);
}

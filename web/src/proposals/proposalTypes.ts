import type { Presentation } from "../api/contracts";
import type { ActionParameter, ActionType, ActionTypeEntry, TypeRegistry } from "./proposalContracts";
import type { DraftObject, ProposalDraft, ProposalEntry } from "./proposalDraft";

export type DraftFilter = {
  readonly entry?: ProposalEntry | undefined;
  readonly objects?: readonly DraftObject[] | undefined;
};

export type TypeOption = { readonly id: string; readonly label: string };

const GRAPH_OPS = new Set(["create_object", "create_link", "retire_link"]);

function fits(parameter: ActionParameter, typeId: string | undefined): boolean {
  return !parameter.object_types.length || (typeId !== undefined && parameter.object_types.includes(typeId));
}

// Every drafted entity needs its own object slot; a typed slot takes only its types.
function placesAll(definition: ActionType, objects: readonly DraftObject[]): boolean {
  const slots = definition.parameters.filter(parameter => parameter.kind === "object");
  const used = new Set<number>();
  const place = (index: number): boolean => {
    const object = objects[index];
    if (!object) return true;
    for (let slot = 0; slot < slots.length; slot += 1) {
      const parameter = slots[slot];
      if (!parameter || used.has(slot) || !fits(parameter, object.type_id)) continue;
      used.add(slot);
      if (place(index + 1)) return true;
      used.delete(slot);
    }
    return false;
  };
  return place(0);
}

export function proposableTypes(entries: readonly ActionTypeEntry[], filter: DraftFilter = {}): ActionTypeEntry[] {
  const objects = filter.objects ?? [];
  return entries.filter(item => item.active_version !== null
    && item.definition.entry !== "property_panel" && item.definition.entry !== "types"
    && item.definition.evidence.min_sources <= 1
    && (!filter.entry || item.definition.entry === filter.entry)
    && (!objects.length || placesAll(item.definition, objects)));
}

export function prefill(definition: ActionType, draft: ProposalDraft,
  typeOf: (id: string) => string | undefined = () => undefined): Record<string, string> {
  const values: Record<string, string> = { ...draft.parameters };
  const objects = [...(draft.objects ?? [])];
  const links = [...(draft.links ?? [])];
  for (const parameter of definition.parameters) {
    if (values[parameter.name]) continue;
    let next: string | undefined;
    if (parameter.kind === "object") {
      const index = objects.findIndex(object => fits(parameter, object.type_id ?? typeOf(object.id)));
      next = index >= 0 ? objects.splice(index, 1)[0]?.id : undefined;
    } else if (parameter.kind === "link") next = links.shift()?.id;
    if (next) values[parameter.name] = next;
  }
  return values;
}

export function changesGraph(definition: ActionType): boolean {
  return definition.edits.some(edit => GRAPH_OPS.has(edit.op));
}

export function needsProof(definition: ActionType): boolean {
  return definition.evidence.min_sources >= 1 || definition.evidence.quote_required;
}

const parameterName = (raw: unknown) => typeof raw === "string" && raw.startsWith("$") ? raw.slice(1) : "";

export function linkEndpoints(definition: ActionType, name: string, values: Readonly<Record<string, string>>,
  typeOf: (id: string) => string | undefined): readonly [string, string] | null {
  const edit = definition.edits.find(item => item.op === "create_link" && item["type"] === `$${name}`);
  const source = values[parameterName(edit?.["source"])];
  const target = values[parameterName(edit?.["target"])];
  const sourceType = source ? typeOf(source) : undefined;
  const targetType = target ? typeOf(target) : undefined;
  return sourceType && targetType ? [sourceType, targetType] : null;
}

function endpointParameters(definition: ActionType): readonly [ActionParameter, ActionParameter] | null {
  const edit = definition.edits.find(item => item.op === "create_link");
  const source = definition.parameters.find(item => item.kind === "object" && item.name === parameterName(edit?.["source"]));
  const target = definition.parameters.find(item => item.kind === "object" && item.name === parameterName(edit?.["target"]));
  return source && target ? [source, target] : null;
}

export function swappable(definition: ActionType): string {
  const pair = endpointParameters(definition);
  return pair && !pair[0].object_types.length && !pair[1].object_types.length
    ? `${pair[0].label} and ${pair[1].label}` : "";
}

export function swap(definition: ActionType, values: Readonly<Record<string, string>>): Record<string, string> {
  const pair = endpointParameters(definition);
  if (!pair) return { ...values };
  const [source, target] = pair;
  return { ...values, [source.name]: values[target.name] ?? "", [target.name]: values[source.name] ?? "" };
}

const allowed = (filter: readonly string[], id: string) => !filter.length || filter.includes(id);

export function objectTypeOptions(registry: TypeRegistry | null, presentation: Presentation | null,
  parameter: ActionParameter): TypeOption[] {
  return (registry?.object_types ?? [])
    .filter(item => item.status === "active" && allowed(parameter.object_types, item.id))
    .map(item => ({ id: item.id, label: presentation?.object_types[item.id]?.label ?? item.label }));
}

export function linkTypeOptions(registry: TypeRegistry | null, presentation: Presentation | null,
  parameter: ActionParameter, endpoints: readonly [string, string] | null): TypeOption[] {
  return (registry?.link_types ?? [])
    .filter(item => item.status === "active" && allowed(parameter.link_types, item.id))
    .filter(item => !endpoints || item.definition.allowed_pairs
      .some(pair => pair.source === endpoints[0] && pair.target === endpoints[1]))
    .map(item => ({ id: item.id, label: presentation?.link_types[item.id]?.label ?? item.label }));
}

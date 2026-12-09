import type { ActionParameter, ActionTypeEntry } from "../proposals/proposalContracts";
import type { FilterOp, PropertyFilter, PropertyKind } from "../objectSetContracts";
import { resolvePath, slug } from "../schema/fieldPaths";
import { entriesOf } from "../typeContracts";
import type { TypeRegistry } from "../typeContracts";
import type { TriggerCondition, TriggerDefinition, TriggerEntry } from "./triggerContracts";

export type FilterDraft = {
  readonly key: number; readonly property: string; readonly op: FilterOp; readonly first: string; readonly second: string;
};
type Draft = FilterDraft;
let nextKey = 0;
const key = () => ++nextKey;

function operand(kind: PropertyKind, text: string): string | number | boolean {
  if (kind === "boolean") return text === "true";
  if (kind === "integer" || kind === "number") {
    const value = Number(text);
    return text.trim() === "" || Number.isNaN(value) ? text : value;
  }
  return text;
}

export function toFilter(draft: Draft, kind: PropertyKind): PropertyFilter {
  switch (draft.op) {
    case "missing": return { property: draft.property, op: "missing" };
    case "in": return { property: draft.property, op: "in",
      values: draft.first.split(",").map(part => part.trim()).filter(Boolean).map(part => operand(kind, part)) };
    case "range": {
      const bounds: { gte?: string | number; lte?: string | number } = {};
      if (draft.first.trim()) bounds.gte = operand(kind, draft.first) as string | number;
      if (draft.second.trim()) bounds.lte = operand(kind, draft.second) as string | number;
      return { property: draft.property, op: "range", ...bounds };
    }
    case "equals": return { property: draft.property, op: "equals", value: operand(kind, draft.first) };
  }
}

export function toDraft(filter: PropertyFilter): Draft {
  const text = (value: unknown) => value === null || value === undefined ? "" : String(value);
  return { key: key(), property: filter.property, op: filter.op,
    first: filter.op === "in" ? (filter.values ?? []).map(String).join(", ") : text(filter.op === "range" ? filter.gte : filter.value),
    second: filter.op === "range" ? text(filter.lte) : "" };
}

export const TRIGGER_ID = /^[a-z][a-z0-9_]{1,59}$/;
export const PROPOSABLE: ReadonlySet<string> = new Set(["create_task", "create_object", "create_link", "retire_link"]);
const LITERAL_KINDS: ReadonlySet<string> = new Set(["text", "object_type", "link_type"]);
export const MAX_WATCHED = 5;

export type Choice = "object" | "link" | "literal";
export type Binding = { readonly mode: Choice | ""; readonly text: string };
export const CHOICE_LABELS: Readonly<Record<Choice, string>> = { object: "The object", link: "The link", literal: "Literal text" };
export const CONDITIONS: readonly { readonly kind: TriggerCondition["kind"]; readonly label: string }[] = [
  { kind: "enters_set", label: "Enters this set" },
  { kind: "property_changed", label: "A watched property changes" },
  { kind: "link_created", label: "A new link of type" },
];

export type TriggerDraft = {
  readonly id: string; readonly idEdited: boolean; readonly label: string; readonly description: string;
  readonly type: string; readonly filters: readonly FilterDraft[]; readonly condition: TriggerCondition["kind"];
  readonly properties: readonly string[]; readonly linkType: string; readonly action: string; readonly title: string;
  readonly bindings: Readonly<Record<string, Binding>>; readonly cite: boolean; readonly perHour: string;
  readonly kept: Pick<TriggerDefinition["watch"], "q" | "linked_to" | "violations">;
};

export function effectActions(entries: readonly ActionTypeEntry[]): readonly ActionTypeEntry[] {
  return entries.filter(entry => entry.active_version !== null
    && entry.definition.edits.every(edit => PROPOSABLE.has(edit.op)));
}

export function bindingChoices(parameter: ActionParameter, watched: string, link: boolean): readonly Choice[] {
  const choices: Choice[] = [];
  if (parameter.kind === "object" && (!parameter.object_types.length || parameter.object_types.includes(watched))) choices.push("object");
  if (parameter.kind === "link" && link) choices.push("link");
  if (LITERAL_KINDS.has(parameter.kind)) choices.push("literal");
  return choices;
}

export function bindingHint(parameter: ActionParameter, watched: string): string {
  if (parameter.kind === "link") return `${parameter.label} can be bound only by a link trigger`;
  if (parameter.kind === "object") return `${parameter.label} does not accept ${watched || "the watched type"}`;
  return `${parameter.label} cannot be filled by a trigger`;
}

export function propertiesOf(registry: TypeRegistry | null, type: string) {
  const entry = entriesOf(registry, "object").find(item => item.id === type);
  return entry?.kind === "object" ? entry.definition.properties.filter(property => !property.deprecated) : [];
}

export function linkTypesFor(registry: TypeRegistry | null, type: string) {
  return entriesOf(registry, "link").flatMap(entry => entry.kind === "link" && entry.status !== "deprecated"
    && entry.definition.allowed_pairs.some(pair => pair.source === type || pair.target === type) ? [entry] : []);
}

export function actionOf(entries: readonly ActionTypeEntry[], id: string) {
  return effectActions(entries).find(entry => entry.definition.id === id)?.definition;
}

export function defaultBindings(entries: readonly ActionTypeEntry[], action: string, type: string, link: boolean): Record<string, Binding> {
  return Object.fromEntries((actionOf(entries, action)?.parameters ?? []).map(parameter => {
    const choices = bindingChoices(parameter, type, link);
    const mode = choices.find(choice => choice !== "literal") ?? "";
    return [parameter.name, { mode, text: "" }];
  }));
}

export function draftFrom(entry: TriggerEntry | null): TriggerDraft {
  const definition = entry ? entry.draft ?? entry.definition : null;
  const condition = definition?.condition;
  return {
    id: definition?.id ?? "", idEdited: false, label: definition?.label ?? "", description: definition?.description ?? "",
    type: definition?.watch.types[0] ?? "", filters: (definition?.watch.filters ?? []).map(toDraft),
    condition: condition?.kind ?? "enters_set",
    properties: condition?.kind === "property_changed" ? condition.properties : [],
    linkType: condition?.kind === "link_created" ? condition.link_type : "",
    action: definition?.effect.action ?? "", title: definition?.effect.title ?? "",
    bindings: Object.fromEntries(Object.entries(definition?.effect.parameters ?? {}).map(([name, value]) =>
      [name, value === "$object" ? { mode: "object", text: "" } : value === "$link" ? { mode: "link", text: "" } : { mode: "literal", text: value }])),
    cite: definition?.effect.cite_source ?? false, perHour: String(definition?.max_per_hour ?? 100),
    kept: { q: definition?.watch.q ?? "", linked_to: definition?.watch.linked_to ?? [],
      ...(definition?.watch.violations !== undefined ? { violations: definition.watch.violations } : {}) },
  };
}

function conditionFrom(draft: TriggerDraft): TriggerCondition {
  if (draft.condition === "property_changed") return { kind: "property_changed", properties: [...draft.properties] };
  if (draft.condition === "link_created") return { kind: "link_created", link_type: draft.linkType };
  return { kind: "enters_set" };
}

function bindingValue(binding: Binding | undefined): string | null {
  if (binding?.mode === "object") return "$object";
  if (binding?.mode === "link") return "$link";
  return binding?.mode === "literal" && binding.text ? binding.text : null;
}

export function definitionFrom(draft: TriggerDraft, id: string, version: number, registry: TypeRegistry | null): TriggerDefinition {
  const properties = propertiesOf(registry, draft.type);
  const kindOf = (name: string) => (properties.find(property => property.name === name)?.kind ?? "text") as PropertyKind;
  const parameters = Object.fromEntries(Object.entries(draft.bindings).flatMap(([name, binding]) => {
    const value = bindingValue(binding);
    return value === null ? [] : [[name, value]];
  }));
  return {
    id, version, label: draft.label, description: draft.description,
    watch: { kind: "base", types: draft.type ? [draft.type] : [], q: draft.kept.q,
      filters: draft.filters.filter(filter => filter.property).map(filter => {
        const { values, ...rest } = toFilter(filter, kindOf(filter.property));
        return values ? { ...rest, values: [...values] } : rest;
      }),
      linked_to: draft.kept.linked_to, ...(draft.kept.violations !== undefined ? { violations: draft.kept.violations } : {}) },
    condition: conditionFrom(draft),
    effect: { action: draft.action, title: draft.title, parameters, cite_source: draft.cite },
    max_per_hour: Number(draft.perHour),
  };
}

export function localProblems(draft: TriggerDraft, registry: TypeRegistry | null, entries: readonly ActionTypeEntry[],
  isNew: boolean): ReadonlyMap<string, string> {
  const problems = new Map<string, string>();
  if (!draft.label.trim()) problems.set("label", "Give the trigger a label");
  const id = draft.idEdited ? draft.id : slug(draft.label, 60);
  if (isNew && !TRIGGER_ID.test(id)) problems.set("id", "Use 2 to 60 lowercase letters, digits or underscores, starting with a letter");
  if (!draft.type) problems.set("watch.types.0", "Choose an object type to watch");
  if (draft.condition === "property_changed" && !draft.properties.length) problems.set("condition.properties", "Choose at least one property");
  if (draft.condition === "link_created" && !draft.linkType) problems.set("condition.link_type", "Choose a link type");
  const action = actionOf(entries, draft.action);
  if (!action) problems.set("effect.action", "Choose an action");
  if (!draft.title.trim()) problems.set("effect.title", "Give the proposal a title");
  for (const parameter of action?.parameters ?? []) {
    const choices = bindingChoices(parameter, draft.type, draft.condition === "link_created");
    const binding = draft.bindings[parameter.name];
    const bound = binding?.mode && choices.includes(binding.mode) && bindingValue(binding) !== null;
    if (binding?.mode && !choices.includes(binding.mode)) problems.set(`effect.parameters.${parameter.name}`, bindingHint(parameter, draft.type));
    else if (parameter.required && !bound)
      problems.set(`effect.parameters.${parameter.name}`, choices.length ? "This parameter needs a value" : bindingHint(parameter, draft.type));
  }
  if (action && action.evidence.min_sources > 0 && !draft.cite)
    problems.set("effect.cite_source", "This action needs evidence; cite the change's source");
  const rate = Number(draft.perHour);
  if (!Number.isInteger(rate) || rate < 1 || rate > 100) problems.set("max_per_hour", "Choose 1 to 100 per hour");
  return problems;
}

export const fieldId = (path: string) => `trigger-${path.replaceAll(".", "-")}`;

export function knownPaths(draft: TriggerDraft, parameters: readonly ActionParameter[], isNew: boolean): ReadonlySet<string> {
  return new Set(["label", "description", "watch", "watch.types", "watch.types.0", "condition", "condition.kind",
    "condition.properties", "condition.link_type", "effect", "effect.action", "effect.title", "effect.cite_source", "max_per_hour",
    ...(isNew ? ["id"] : []), ...parameters.map(parameter => `effect.parameters.${parameter.name}`),
    ...draft.filters.flatMap((_, index) => ["", ".property", ".op", ".value", ".lte"].map(part => `watch.filters.${index}${part}`))]);
}

const ALIASES: Readonly<Record<string, string>> = {
  watch: "watch.types.0", "watch.types": "watch.types.0", condition: "condition.kind", effect: "effect.action",
};

export function locate(path: string, known: ReadonlySet<string>): string {
  const found = resolvePath(path.replace(/\.(values|gte)$/, ".value"), known);
  if (/^watch\.filters\.\d+$/.test(found)) return `${found}.property`;
  return ALIASES[found] ?? found;
}

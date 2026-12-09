import { entriesOf } from "../typeContracts";
import type {
  Cardinality, LinkTypeDefinition, PropertyKind, TypeDefinition, TypeEntry, TypeKind, TypeRef, TypeRegistry,
} from "../typeContracts";

export const KINDS: readonly PropertyKind[] = ["text", "integer", "number", "boolean", "date", "timestamp", "json"];
export const RANGE_BASES: ReadonlySet<string> = new Set(["integer", "number", "date", "timestamp"]);
const PROPERTY_NAME = /^[a-z][a-z0-9_]{0,39}$/;
const TYPE_ID = /^[a-z][a-z0-9_]{1,59}$/;

export function valueTypeOptions(registry: TypeRegistry | null, kind: string, current: TypeRef | null):
  readonly { readonly value: string; readonly label: string; readonly ref: TypeRef }[] {
  const options = entriesOf(registry, "value").flatMap(entry => entry.kind === "value" && entry.definition.base === kind
    && (entry.status !== "deprecated" || entry.id === current?.id)
    ? entry.versions.map(version => ({ value: `${entry.id}@${version}`, label: `${entry.label} · v${version}`,
      ref: { id: entry.id, version } }))
    : []);
  if (current && !options.some(option => option.ref.id === current.id && option.ref.version === current.version)) {
    return [...options, { value: `${current.id}@${current.version}`, label: `${current.id} · v${current.version}`,
      ref: current }];
  }
  return options;
}

export type Row = {
  readonly key: string; readonly existing: boolean; readonly named: boolean; readonly name: string; readonly label: string;
  readonly kind: string; readonly nullable: boolean; readonly description: string; readonly value_type: TypeRef | null;
  readonly deprecated: boolean;
};
export type Pair = { readonly key: string; readonly source: string; readonly target: string };
export type Draft = {
  readonly id: string; readonly idEdited: boolean; readonly label: string; readonly description: string;
  readonly properties: readonly Row[]; readonly implements: readonly TypeRef[];
  readonly directional: boolean; readonly source_label: string; readonly target_label: string;
  readonly cardinality: Cardinality; readonly allowed_pairs: readonly Pair[];
  readonly metadata: LinkTypeDefinition["metadata"];
  readonly base: PropertyKind; readonly enum_values: readonly string[]; readonly pattern: string; readonly minimum: string;
  readonly maximum: string; readonly min_length: string; readonly max_length: string; readonly unit: string;
};
const EMPTY: Draft = {
  id: "", idEdited: false, label: "", description: "", properties: [], implements: [], directional: false, source_label: "",
  target_label: "", cardinality: "many_to_many", allowed_pairs: [], metadata: {}, base: "text", enum_values: [], pattern: "",
  minimum: "", maximum: "", min_length: "", max_length: "", unit: "",
};
const text = (value: number | string | null) => value === null ? "" : String(value);

export function draftFrom(entry: TypeEntry | null): Draft {
  if (!entry) return EMPTY;
  const rows = (properties: readonly Omit<Row, "key" | "existing" | "named">[]) => properties.map(property => ({
    key: property.name, existing: true, named: true, name: property.name, label: property.label, kind: property.kind,
    nullable: property.nullable, description: property.description, value_type: property.value_type,
    deprecated: property.deprecated,
  }));
  const common = { ...EMPTY, id: entry.id, idEdited: true, label: entry.definition.label,
    description: entry.definition.description };
  switch (entry.kind) {
    case "object": return { ...common, properties: rows(entry.definition.properties), implements: entry.definition.implements };
    case "interface": return { ...common, properties: rows(entry.definition.properties) };
    case "link": {
      const link = entry.definition;
      return { ...common, properties: rows(link.properties), directional: link.directional, source_label: link.source_label,
        target_label: link.target_label, cardinality: link.cardinality, metadata: link.metadata,
        allowed_pairs: link.allowed_pairs.map((pair, index) => ({ key: `existing-${index}`, ...pair })) };
    }
    case "value": {
      const value = entry.definition;
      return { ...common, base: value.base, enum_values: value.enum_values ?? [], pattern: value.pattern ?? "",
        minimum: text(value.minimum), maximum: text(value.maximum), min_length: text(value.min_length),
        max_length: text(value.max_length), unit: value.unit };
    }
  }
}

function bound(base: PropertyKind, value: string): number | string | null {
  if (!value.trim()) return null;
  if (base === "date" || base === "timestamp") return value.trim();
  const parsed = Number(value);
  return Number.isNaN(parsed) ? value : parsed;
}

function count(value: string): number | null {
  return value.trim() ? Number.parseInt(value, 10) : null;
}

export function definitionFrom(kind: TypeKind, draft: Draft, id: string, version: number): TypeDefinition {
  const properties = draft.properties.map(row => ({ name: row.name, label: row.label, kind: row.kind, nullable: row.nullable,
    description: row.description, value_type: row.value_type, deprecated: row.deprecated }));
  const common = { id, version, label: draft.label, description: draft.description };
  switch (kind) {
    case "object": return { ...common, properties, implements: [...draft.implements] };
    case "interface": return { ...common, properties };
    case "link": return { ...common, properties, directional: draft.directional, metadata: { ...draft.metadata },
      allowed_pairs: draft.allowed_pairs.map(pair => ({ source: pair.source, target: pair.target })),
      source_label: draft.source_label, target_label: draft.target_label, cardinality: draft.cardinality };
    case "value": {
      const isText = draft.base === "text", ranged = RANGE_BASES.has(draft.base);
      return { ...common, base: draft.base,
        enum_values: isText && draft.enum_values.length ? [...draft.enum_values] : null,
        pattern: isText && draft.pattern ? draft.pattern : null,
        min_length: isText ? count(draft.min_length) : null, max_length: isText ? count(draft.max_length) : null,
        minimum: ranged ? bound(draft.base, draft.minimum) : null, maximum: ranged ? bound(draft.base, draft.maximum) : null,
        unit: draft.base === "integer" || draft.base === "number" ? draft.unit : "" };
    }
  }
}

export function knownPaths(kind: TypeKind, draft: Draft, isNew: boolean): ReadonlySet<string> {
  const paths = ["label", "description", ...(isNew ? ["id"] : [])];
  if (kind !== "value") {
    paths.push("properties");
    const columns = kind === "interface" ? ["name", "label", "kind", "nullable"]
      : ["name", "label", "kind", "nullable", "value_type", "deprecated"];
    draft.properties.forEach((_, index) => paths.push(...columns.map(column => `properties.${index}.${column}`)));
  }
  if (kind === "object") paths.push("implements", ...draft.implements.map((_, index) => `implements.${index}`));
  if (kind === "link") {
    paths.push("source_label", "target_label", "cardinality", "directional", "allowed_pairs");
    draft.allowed_pairs.forEach((_, index) => paths.push(`allowed_pairs.${index}.source`, `allowed_pairs.${index}.target`));
  }
  if (kind === "value") {
    paths.push("base");
    if (draft.base === "text") paths.push("enum_values", "pattern", "min_length", "max_length");
    if (RANGE_BASES.has(draft.base)) paths.push("minimum", "maximum");
    if (draft.base === "integer" || draft.base === "number") paths.push("unit");
  }
  return new Set(paths);
}

export function localProblems(kind: TypeKind, draft: Draft, registry: TypeRegistry | null, isNew: boolean):
  ReadonlyMap<string, string> {
  const problems = new Map<string, string>();
  if (isNew && draft.id && !TYPE_ID.test(draft.id)) {
    problems.set("id", "Use 2–60 lowercase letters, digits or underscores, starting with a letter");
  } else if (isNew && entriesOf(registry, kind).some(entry => entry.id === draft.id)) {
    problems.set("id", "That id is taken");
  }
  draft.properties.forEach((row, index) => {
    if (row.existing) return;
    const path = `properties.${index}.name`;
    if (!row.name && row.label) problems.set(path, "Give the property a name");
    else if (row.name && !PROPERTY_NAME.test(row.name)) {
      problems.set(path, "Use up to 40 lowercase letters, digits or underscores, starting with a letter");
    } else if (row.name && draft.properties.some((other, at) => at !== index && other.name === row.name)) {
      problems.set(path, "Another property already uses this name");
    }
  });
  return problems;
}

export function missing(kind: TypeKind, draft: Draft): string {
  if (!draft.id) return "Give the type an id.";
  if (!draft.label.trim()) return "Give the type a label.";
  if (draft.properties.some(row => !row.name || !row.label.trim())) return "Give every property a name and a label.";
  if (kind === "interface" && !draft.properties.length) return "An interface needs at least one property.";
  if (kind === "link" && (!draft.allowed_pairs.length || draft.allowed_pairs.some(pair => !pair.source || !pair.target))) {
    return "Choose the object types each allowed pair connects.";
  }
  return "";
}

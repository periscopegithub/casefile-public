import { z } from "zod";

// Stored definitions omit fields that hold their default, so every field added for schema evolution defaults here.
export const propertyKindSchema = z.enum(["text", "integer", "number", "boolean", "date", "timestamp", "json"]);
export const typeStatusSchema = z.enum(["experimental", "active", "deprecated"]);
export const typeKindSchema = z.enum(["object", "link", "value", "interface"]);
export const typeRefSchema = z.object({ id: z.string(), version: z.number().int() });
export const propertyDefinitionSchema = z.object({
  name: z.string(), label: z.string(), kind: z.string(), nullable: z.boolean().default(false),
  description: z.string().default(""), value_type: typeRefSchema.nullable().default(null),
  deprecated: z.boolean().default(false),
});
export const cardinalitySchema = z.enum(["many_to_many", "one_to_many", "many_to_one", "one_to_one"]);
export const pairSchema = z.object({ source: z.string(), target: z.string() });
export const objectTypeSchema = z.object({
  id: z.string(), version: z.number().int(), label: z.string(), properties: z.array(propertyDefinitionSchema),
  description: z.string().default(""), implements: z.array(typeRefSchema).default([]),
});
export const linkTypeSchema = z.object({
  id: z.string(), version: z.number().int(), label: z.string(), directional: z.boolean().default(false),
  allowed_pairs: z.array(pairSchema), metadata: z.record(z.string(), z.json()).default({}),
  description: z.string().default(""), source_label: z.string().default(""), target_label: z.string().default(""),
  cardinality: cardinalitySchema.default("many_to_many"), properties: z.array(propertyDefinitionSchema).default([]),
});
const bound = z.union([z.number(), z.string()]).nullable().default(null);
export const valueTypeSchema = z.object({
  id: z.string(), version: z.number().int(), label: z.string(), description: z.string().default(""),
  base: propertyKindSchema, enum_values: z.array(z.string()).nullable().default(null), pattern: z.string().nullable().default(null),
  minimum: bound, maximum: bound, min_length: z.number().int().nullable().default(null),
  max_length: z.number().int().nullable().default(null), unit: z.string().default(""),
});
export const interfaceSchema = z.object({
  id: z.string(), version: z.number().int(), label: z.string(), description: z.string().default(""),
  properties: z.array(propertyDefinitionSchema),
});
export const violationSchema = z.object({ property: z.string(), rule: z.string(), message: z.string() });

const entryBase = {
  id: z.string(), label: z.string(), status: typeStatusSchema, latest_version: z.number().int(),
  versions: z.array(z.number().int()), implementers: z.array(z.string()).default([]), used_by: z.array(z.string()).default([]),
};
export const typeEntrySchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("object"), ...entryBase, definition: objectTypeSchema }),
  z.object({ kind: z.literal("link"), ...entryBase, definition: linkTypeSchema }),
  z.object({ kind: z.literal("value"), ...entryBase, definition: valueTypeSchema }),
  z.object({ kind: z.literal("interface"), ...entryBase, definition: interfaceSchema }),
]);
export const typeRegistrySchema = z.object({
  object_types: z.array(typeEntrySchema), link_types: z.array(typeEntrySchema),
  value_types: z.array(typeEntrySchema), interfaces: z.array(typeEntrySchema),
});

export const changeKindSchema = z.enum(["compatible", "constraining", "refused"]);
export const classificationSchema = z.object({
  kind: changeKindSchema,
  reasons: z.array(z.object({ path: z.string(), rule: z.string(), message: z.string(), kind: changeKindSchema })).default([]),
});
export const typePreviewSchema = z.object({
  classification: classificationSchema, records_to_migrate: z.number().int(),
  records_flagged: z.number().int().nullable().default(null),
  violations: z.array(z.object({ rule: z.string(), count: z.number().int(),
    records: z.array(z.object({ id: z.string(), name: z.string() })).default([]) })),
  stale_proposals: z.array(z.string()).default([]),
  references: z.object({ action_types: z.array(z.string()).default([]), datasets: z.array(z.string()).default([]),
    saved_sets: z.array(z.string()).default([]) }),
});
export const typeSubjectSchema = z.enum(["object_type", "link_type", "value_type", "interface", "status"]);
const changeBase = {
  subject: typeSubjectSchema, type_id: z.string(), base_version: z.number().int(),
  status_before: typeStatusSchema.nullable().default(null), status_after: typeStatusSchema.nullable().default(null),
  classification: classificationSchema, reason: z.string(),
  impact_at_proposal: z.record(z.string(), z.json()).nullable().default(null),
};
const changeOf = <K extends string, T extends z.ZodType>(kind: K, definition: T) => z.object({
  type_kind: z.literal(kind), ...changeBase,
  before: definition.nullable().default(null), after: definition.nullable().default(null),
});
export const typeChangeSchema = z.discriminatedUnion("type_kind", [
  changeOf("object", objectTypeSchema), changeOf("link", linkTypeSchema),
  changeOf("value", valueTypeSchema), changeOf("interface", interfaceSchema),
]);

export type PropertyKind = z.infer<typeof propertyKindSchema>;
export type TypeStatus = z.infer<typeof typeStatusSchema>;
export type TypeKind = z.infer<typeof typeKindSchema>;
export type TypeRef = z.infer<typeof typeRefSchema>;
export type Cardinality = z.infer<typeof cardinalitySchema>;
export type ObjectTypeDefinition = z.infer<typeof objectTypeSchema>;
export type LinkTypeDefinition = z.infer<typeof linkTypeSchema>;
export type ValueType = z.infer<typeof valueTypeSchema>;
export type InterfaceDefinition = z.infer<typeof interfaceSchema>;
export type TypeDefinition = ObjectTypeDefinition | LinkTypeDefinition | ValueType | InterfaceDefinition;
export type Violation = z.infer<typeof violationSchema>;
export type TypeEntry = z.infer<typeof typeEntrySchema>;
export type TypeRegistry = z.infer<typeof typeRegistrySchema>;
export type Classification = z.infer<typeof classificationSchema>;
export type TypePreview = z.infer<typeof typePreviewSchema>;
export type TypeSubject = z.infer<typeof typeSubjectSchema>;
export type TypeChange = z.infer<typeof typeChangeSchema>;
export type TypeChangeRequest = {
  readonly subject: TypeSubject; readonly type_kind: TypeKind; readonly type_id: string; readonly base_version: number;
  readonly definition: TypeDefinition | null; readonly status: TypeStatus | null; readonly reason: string;
};

export const GROUPS = [
  { kind: "object", key: "object_types", label: "Object types", noun: "object type", subject: "object_type" },
  { kind: "link", key: "link_types", label: "Link types", noun: "link type", subject: "link_type" },
  { kind: "value", key: "value_types", label: "Value types", noun: "value type", subject: "value_type" },
  { kind: "interface", key: "interfaces", label: "Interfaces", noun: "interface", subject: "interface" },
] as const;
export const STATUS_LABELS: Readonly<Record<TypeStatus, string>> = {
  experimental: "Experimental", active: "Active", deprecated: "Deprecated",
};
export const CARDINALITY_LABELS: Readonly<Record<Cardinality, string>> = {
  many_to_many: "Many to many: any number on each side",
  one_to_many: "One to many: each target has at most one source",
  many_to_one: "Many to one: each source has at most one target",
  one_to_one: "One to one: each source and each target has at most one partner",
};

export function entriesOf(registry: TypeRegistry | null, kind: TypeKind): readonly TypeEntry[] {
  const group = GROUPS.find(item => item.kind === kind);
  return registry && group ? registry[group.key] : [];
}

export function deprecatedIds(registry: TypeRegistry | null, kind: TypeKind): ReadonlySet<string> {
  return new Set(entriesOf(registry, kind).filter(entry => entry.status === "deprecated").map(entry => entry.id));
}

export function valueTypeOf(registry: TypeRegistry | null, ref: TypeRef | null): ValueType | undefined {
  if (!ref) return undefined;
  const entry = entriesOf(registry, "value").find(item => item.id === ref.id);
  return entry?.kind === "value" && entry.definition.version === ref.version ? entry.definition : undefined;
}

const number = (value: number | string) => typeof value === "number" ? String(value) : value;

export function facetText(value: ValueType): string {
  const parts: string[] = [];
  if (value.enum_values?.length) parts.push(`one of ${value.enum_values.join(", ")}`);
  if (value.minimum !== null && value.maximum !== null) parts.push(`${number(value.minimum)}–${number(value.maximum)}`);
  else if (value.minimum !== null) parts.push(`at least ${number(value.minimum)}`);
  else if (value.maximum !== null) parts.push(`at most ${number(value.maximum)}`);
  if (value.min_length !== null && value.max_length !== null) parts.push(`${value.min_length}–${value.max_length} characters`);
  else if (value.min_length !== null) parts.push(`at least ${value.min_length} characters`);
  else if (value.max_length !== null) parts.push(`at most ${value.max_length} characters`);
  if (value.pattern) parts.push(`matching ${value.pattern}`);
  return parts.join(", ");
}

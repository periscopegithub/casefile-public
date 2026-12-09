import { z } from "zod";
import { objectSchema } from "./objectContracts";
import { typeStatusSchema } from "./typeContracts";

export type PropertyKind = "text" | "integer" | "number" | "boolean" | "date" | "timestamp" | "json";
export type FilterOp = "equals" | "in" | "missing" | "range";
type Scalar = string | number | boolean;
export type PropertyFilter = {
  readonly property: string; readonly op: FilterOp; readonly value?: Scalar | null | undefined;
  readonly values?: readonly Scalar[] | undefined;
  readonly gte?: string | number | null | undefined; readonly lte?: string | number | null | undefined;
};
export type Direction = "out" | "in" | "either";
export type LinkedTo = {
  readonly link_type: string; readonly object_id: string; readonly direction?: Direction | undefined;
};
export type BaseSet = {
  readonly kind: "base"; readonly types?: readonly string[] | undefined; readonly q?: string | undefined;
  readonly filters?: readonly PropertyFilter[] | undefined; readonly linked_to?: readonly LinkedTo[] | undefined;
  readonly violations?: boolean | undefined;
};
export type AroundSet = {
  readonly kind: "around"; readonly of: ObjectSet; readonly link_type?: string | null | undefined;
  readonly direction?: Direction | undefined; readonly types?: readonly string[] | undefined;
};
export type CombinedSet = { readonly kind: "union" | "intersect" | "subtract"; readonly sets: readonly ObjectSet[] };
export type ObjectSet = BaseSet | AroundSet | CombinedSet;

const scalar = z.union([z.string(), z.number(), z.boolean()]);
const bound = z.union([z.string(), z.number()]).nullable().optional();
const direction = z.enum(["out", "in", "either"]);
export const propertyFilterSchema = z.object({
  property: z.string(), op: z.enum(["equals", "in", "missing", "range"]),
  value: scalar.nullable().optional(), values: z.array(scalar).optional(), gte: bound, lte: bound,
});
const linkedToSchema = z.object({ link_type: z.string(), object_id: z.string(), direction: direction.optional() });
export const objectSetSchema: z.ZodType<ObjectSet> = z.lazy(() => z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("base"), types: z.array(z.string()).optional(), q: z.string().optional(),
    filters: z.array(propertyFilterSchema).optional(), linked_to: z.array(linkedToSchema).optional(),
    violations: z.boolean().optional() }),
  z.object({ kind: z.literal("around"), of: objectSetSchema, link_type: z.string().nullable().optional(),
    direction: direction.optional(), types: z.array(z.string()).optional() }),
  z.object({ kind: z.enum(["union", "intersect", "subtract"]), sets: z.array(objectSetSchema) }),
]));
export const objectQueryPageSchema = z.object({
  items: z.array(objectSchema), total: z.number().int(), counts: z.record(z.string(), z.number().int()),
  next_cursor: z.string().nullable(),
});
export type ObjectQueryPage = z.infer<typeof objectQueryPageSchema>;
const kind = z.enum(["text", "integer", "number", "boolean", "date", "timestamp", "json"]);
export const queryFieldsSchema = z.object({
  object_types: z.array(z.object({ id: z.string(), label: z.string(), status: typeStatusSchema.default("active"),
    properties: z.array(z.object({ name: z.string(), label: z.string(), kind, deprecated: z.boolean().default(false) })) })),
  link_types: z.array(z.object({ id: z.string(), label: z.string(), directional: z.boolean(),
    status: typeStatusSchema.default("active"), source_label: z.string().default(""), target_label: z.string().default("") })),
});
export type QueryFields = z.infer<typeof queryFieldsSchema>;
export const savedObjectSetSchema = z.object({
  id: z.string(), name: z.string(), version: z.number().int(), set: objectSetSchema,
  stale: z.boolean(), stale_reason: z.string(),
});
export type SavedObjectSet = z.infer<typeof savedObjectSetSchema>;
export const savedObjectSetListSchema = z.array(savedObjectSetSchema);

const OPERATORS: Readonly<Record<PropertyKind, readonly FilterOp[]>> = {
  text: ["equals", "in", "missing", "range"], integer: ["equals", "in", "missing", "range"],
  number: ["equals", "in", "missing", "range"], date: ["equals", "in", "missing", "range"],
  timestamp: ["equals", "in", "missing", "range"], boolean: ["equals", "missing"], json: ["missing"],
};
export const OPERATOR_LABELS: Readonly<Record<FilterOp, string>> = {
  equals: "is", in: "is one of", missing: "is missing", range: "between",
};

export function operatorsFor(kind: PropertyKind): readonly FilterOp[] {
  return OPERATORS[kind];
}

export function toBaseSet(fields: { readonly types: readonly string[]; readonly q: string;
  readonly filters: readonly PropertyFilter[]; readonly linked: readonly LinkedTo[]; readonly violations?: boolean }): BaseSet {
  return { kind: "base", types: fields.types, q: fields.q, filters: fields.filters, linked_to: fields.linked,
    ...(fields.violations ? { violations: true } : {}) };
}

export function isCatalogEditable(set: ObjectSet): set is BaseSet {
  return set.kind === "base" && (set.types?.length ?? 0) <= 1;
}

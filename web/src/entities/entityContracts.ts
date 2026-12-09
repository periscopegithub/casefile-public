import { z } from "zod";

const jsonValue = z.json();
export type JsonValue = z.infer<typeof jsonValue>;

export const entityCellSchema = z.object({ value: jsonValue, source_label: z.string() });
export const entityRowSchema = z.object({
  id: z.string(),
  type_id: z.string(),
  name: z.string(),
  cells: z.record(z.string(), entityCellSchema),
});
export const entityPageSchema = z.object({
  items: z.array(entityRowSchema),
  total: z.number().int().min(0),
  page: z.number().int().min(1),
  per_page: z.number().int().min(1),
});
export type EntityCell = z.infer<typeof entityCellSchema>;
export type EntityRow = z.infer<typeof entityRowSchema>;
export type EntityPage = z.infer<typeof entityPageSchema>;
export type EntityQueryBody = {
  readonly type_id: string;
  readonly q: string;
  readonly sort: string | null;
  readonly order: "asc" | "desc";
  readonly page: number;
  readonly per_page: 25;
};

export const compareEntitySchema = z.object({ id: z.string(), type_id: z.string(), name: z.string() });
export const compareValueSchema = z.object({
  object_id: z.string(),
  value: jsonValue,
  source_label: z.string(),
  source_date: z.string().nullable(),
});
export const compareRowSchema = z.object({
  property: z.string(),
  label: z.string(),
  values: z.array(compareValueSchema.nullable()),
});
export const comparePathSchema = z.object({ objects: z.array(compareEntitySchema), link_ids: z.array(z.string()) });
export const comparePairSchema = z.object({
  status: z.enum(["found", "no_path", "limit_reached"]),
  paths: z.array(comparePathSchema),
  common_neighbours: z.array(compareEntitySchema).max(100),
  common_truncated: z.boolean(),
});
export const compareManySchema = z.object({
  objects: z.array(compareEntitySchema),
  rows: z.array(compareRowSchema),
  pair: comparePairSchema.optional(),
});
export type CompareEntity = z.infer<typeof compareEntitySchema>;
export type CompareValue = z.infer<typeof compareValueSchema>;
export type CompareRow = z.infer<typeof compareRowSchema>;
export type ComparePair = z.infer<typeof comparePairSchema>;
export type CompareMany = z.infer<typeof compareManySchema>;

export const entityCardSchema = z.object({
  object: z.object({
    id: z.string(),
    type_id: z.string(),
    name: z.string(),
    properties: z.record(z.string(), jsonValue),
    name_source_id: z.string().default(""),
    property_sources: z.record(z.string(), z.string()).default({}),
  }),
  definition: z.object({ properties: z.array(z.object({ name: z.string(), label: z.string() })) }),
  links: z.array(z.object({ id: z.string(), type_id: z.string(), source_id: z.string(), target_id: z.string() })),
  link_types: z.array(z.object({ id: z.string(), label: z.string() })),
  source_labels: z.record(z.string(), z.string()).default({}),
});
export type EntityCard = z.infer<typeof entityCardSchema>;

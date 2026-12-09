import { z } from "zod";
import { cardinalitySchema, propertyDefinitionSchema, typeRefSchema, typeStatusSchema, valueTypeSchema, violationSchema } from "./typeContracts";
export { catalogSourceSchema };
export { cardinalitySchema, propertyDefinitionSchema, typeRefSchema } from "./typeContracts";

const catalogSourceSchema = z.object({
  evidence_id: z.string(), version: z.number().int(), sha256: z.string(), locator: z.string(), quote: z.string(),
});
const propertyAssertionSchema = z.object({
  id: z.string(), object_id: z.string(), property_name: z.string(), value: z.json(),
  state: z.literal("source_assertion"), source: catalogSourceSchema,
  metadata: z.record(z.string(), z.json()).default({}),
});
const propertySelectionSchema = z.object({
  assertion_id: z.string().min(1).max(500), expected_object_version: z.number().int().min(1),
  reason: z.string().trim().min(3).max(2000),
});
const propertyChangeSchema = z.object({
  object_name: z.string(), previous: z.object({ present: z.boolean(), value: z.json() }),
  assertion: propertyAssertionSchema,
});
const propertyDecisionSchema = z.object({
  proposal_id: z.string(), selection: propertySelectionSchema, change: propertyChangeSchema,
  status: z.enum(["pending", "approved", "rejected"]), proposed_by: z.string(), reviewed_by: z.string().nullable(),
  proposed_at: z.string().nullable(), reviewed_at: z.string().nullable(),
});
const value = z.json();
const metadata = z.record(z.string(), value).default({});
export const linkTypeSummarySchema = z.object({
  id: z.string(), version: z.number().int(), label: z.string(), directional: z.boolean(),
  source_label: z.string().default(""), target_label: z.string().default(""),
  cardinality: cardinalitySchema.default("many_to_many"),
  properties: z.array(propertyDefinitionSchema).default([]),
});
export const objectSchema = z.object({
  id: z.string(), type_id: z.string(), type_version: z.number().int(),
  name: z.string(), description: z.string(), version: z.number().int(),
  properties: z.record(z.string(), value),
  source: catalogSourceSchema.nullable().default(null).optional(),
});
export const objectPageSchema = z.object({
  items: z.array(objectSchema), total: z.number().int(), offset: z.number().int(), limit: z.number().int(),
});
export const objectDetailSchema = z.object({
  object: objectSchema,
  definition: z.object({id: z.string(), version: z.number().int(), label: z.string(),
    properties: z.array(propertyDefinitionSchema),
    description: z.string().default(""), implements: z.array(typeRefSchema).default([]),
  }),
  assertions: z.array(propertyAssertionSchema),
  property_decisions: z.array(propertyDecisionSchema).default([]),
  links: z.array(z.object({id: z.string(), type_id: z.string(), type_version: z.number().int(),
    source_id: z.string(), target_id: z.string(), evidence_ids: z.array(z.string()),
    source: catalogSourceSchema.nullable().default(null).optional(), metadata,
    properties: z.record(z.string(), value).default({}),
  })),
  link_types: z.array(linkTypeSummarySchema),
  restricted_assertions: z.number().int().default(0),
  violations: z.array(violationSchema).default([]),
  link_violations: z.record(z.string(), z.array(violationSchema)).default({}),
  type_status: typeStatusSchema.default("active"),
  value_types: z.array(valueTypeSchema).default([]),
});
export type ObjectPage = z.infer<typeof objectPageSchema>;
export type ObjectRecord = z.infer<typeof objectSchema>;
export type ObjectDetail = z.infer<typeof objectDetailSchema>;
export type CatalogSource = z.infer<typeof catalogSourceSchema>;
export type JsonValue = z.infer<typeof value>;
export type PropertyDefinition = z.infer<typeof propertyDefinitionSchema>;
export type LinkTypeSummary = z.infer<typeof linkTypeSummarySchema>;

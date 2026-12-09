import { z } from "zod";

const json = z.json();

export const detailProofSchema = z.object({
  evidence_id: z.string(),
  version: z.number().int(),
  locator: z.string(),
  quote: z.string(),
});

export const candidateSchema = z.object({
  id: z.string(),
  object_id: z.string(),
  property_name: z.string(),
  value: json,
  source: detailProofSchema.nullable().default(null),
  data_source_id: z.string().default(""),
  source_date: z.string().nullable().default(null),
  security_level: z.number().int().nullable().default(null),
  reference: z.string().nullable().default(null),
});

export const entityDetailSchema = z.object({
  object: z.object({
    id: z.string(),
    type_id: z.string(),
    name: z.string(),
    version: z.number().int().min(1),
    description: z.string().default(""),
    properties: z.record(z.string(), json).default({}),
    name_source_id: z.string().default(""),
    description_source_id: z.string().default(""),
    property_sources: z.record(z.string(), z.string()).default({}),
    pinned: z.record(z.string(), z.string()).default({}),
  }),
  definition: z.object({
    id: z.string(),
    label: z.string(),
    properties: z.array(z.object({
      name: z.string(),
      label: z.string(),
      kind: z.string(),
      deprecated: z.boolean().default(false),
    })),
  }),
  assertions: z.array(candidateSchema).default([]),
  type_status: z.string().default("active"),
  source_labels: z.record(z.string(), z.string()).default({}),
});

export const timelineItemSchema = z.object({
  link_id: z.string(),
  type_id: z.string(),
  label: z.string(),
  direction: z.enum(["outgoing", "incoming", "undirected"]),
  other: z.object({ id: z.string(), type_id: z.string(), name: z.string() }),
  date: z.string().nullable(),
  source_label: z.string(),
});

export const timelineSchema = z.object({ items: z.array(timelineItemSchema).max(500), truncated: z.boolean() });

export type DetailProof = z.infer<typeof detailProofSchema>;
export type Candidate = z.infer<typeof candidateSchema>;
export type EntityDetail = z.infer<typeof entityDetailSchema>;
export type TimelineItem = z.infer<typeof timelineItemSchema>;
export type Timeline = z.infer<typeof timelineSchema>;

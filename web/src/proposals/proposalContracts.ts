import { z } from "zod";

export const actionParameterSchema = z.object({
  name: z.string(),
  label: z.string(),
  kind: z.enum(["text", "object", "link", "task", "object_type", "link_type"]),
  required: z.boolean(),
  max_length: z.number().int(),
  object_types: z.array(z.string()),
  link_types: z.array(z.string()),
});

export const actionTypeSchema = z.object({
  id: z.string(),
  version: z.number().int(),
  label: z.string(),
  description: z.string(),
  parameters: z.array(actionParameterSchema),
  edits: z.array(z.object({ op: z.string() }).passthrough()),
  review: z.enum(["approver", "automatic"]),
  evidence: z.object({ min_sources: z.number().int(), quote_required: z.boolean() }),
  entry: z.enum(["dialog", "property_panel", "graph_pair", "graph_link", "evidence", "types"]),
});

export const actionTypeEntrySchema = z.object({
  definition: actionTypeSchema,
  draft: actionTypeSchema.nullable().default(null),
  builtin: z.boolean(),
  active_version: z.number().int().nullable(),
  latest_version: z.number().int(),
});
export const actionTypeListSchema = z.array(actionTypeEntrySchema);

export const workspaceVersionSchema = z.object({
  meta: z.object({ version: z.number().int().min(1) }),
  tasks: z.array(z.object({ id: z.string(), title: z.string(), status: z.enum(["open", "done"]) })).default([]),
});

const typeEntry = <D extends z.ZodTypeAny>(definition: D) =>
  z.object({ id: z.string(), label: z.string(), status: z.string(), definition });

export const typeRegistrySchema = z.object({
  object_types: z.array(typeEntry(z.object({ id: z.string(), label: z.string() }))),
  link_types: z.array(typeEntry(z.object({
    id: z.string(),
    label: z.string(),
    directional: z.boolean().default(false),
    allowed_pairs: z.array(z.object({ source: z.string(), target: z.string() })),
  }))),
});

const sourceKind = z.enum(["text", "csv", "pdf"]);

export const sourceItemSchema = z.object({
  id: z.string(),
  title: z.string(),
  kind: sourceKind,
  occurred_at: z.string(),
  source_label: z.string(),
});
export const sourcePageSchema = z.object({
  items: z.array(sourceItemSchema),
  total: z.number().int().min(0),
  page: z.number().int().min(1),
  per_page: z.number().int().min(1),
});
export const sourceDocumentSchema = z.object({
  id: z.string(),
  title: z.string(),
  kind: sourceKind,
  content: z.string(),
  occurred_at: z.string(),
  locator: z.string(),
  version: z.number().int(),
  source_label: z.string(),
});

export const proposalReceiptSchema = z.object({
  id: z.string(),
  status: z.enum(["pending", "approved", "rejected"]),
  source_date: z.string().optional(),
});

const changedLink = z.object({ id: z.string(), type_id: z.string(), source_id: z.string(), target_id: z.string() });

export const proposedChangesSchema = z.object({
  objects: z.array(z.object({ id: z.string(), type_id: z.string(), name: z.string() })).default([]),
  links: z.array(changedLink).default([]),
  retire: z.array(changedLink).default([]),
  tasks: z.array(z.string()).default([]),
  type_change: z.object({ subject: z.string(), type_kind: z.string(), type_id: z.string() }).passthrough()
    .nullable().default(null),
});

export const citationSchema = z.object({
  evidence_id: z.string(),
  version: z.number().int(),
  locator: z.string(),
  quote: z.string(),
});

export type ActionParameter = z.infer<typeof actionParameterSchema>;
export type ActionType = z.infer<typeof actionTypeSchema>;
export type ActionTypeEntry = z.infer<typeof actionTypeEntrySchema>;
export type WorkspaceVersion = z.infer<typeof workspaceVersionSchema>;
export type TypeRegistry = z.infer<typeof typeRegistrySchema>;
export type SourceItem = z.infer<typeof sourceItemSchema>;
export type SourcePage = z.infer<typeof sourcePageSchema>;
export type SourceDocument = z.infer<typeof sourceDocumentSchema>;
export type ProposalReceipt = z.infer<typeof proposalReceiptSchema>;
export type ProposedChanges = z.infer<typeof proposedChangesSchema>;
export type Citation = z.infer<typeof citationSchema>;

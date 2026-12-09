import { z } from "zod";
import { citationSchema, proposedChangesSchema } from "../proposals/proposalContracts";

export const queueItemSchema = z.object({
  kind: z.enum(["proposal", "type_change"]),
  id: z.string(),
  title: z.string(),
  proposer: z.object({ staff_id: z.string(), team_label: z.string() }),
  created_at: z.string(),
  can_approve: z.boolean(),
  reason: z.string().nullable(),
});

export const reviewQueueSchema = z.object({
  tab: z.enum(["awaiting", "mine", "all"]),
  items: z.array(queueItemSchema),
  next_offset: z.number().int().min(0).nullable(),
});

const json = z.json();

export const propertyChangeSchema = z.object({
  object_name: z.string(),
  previous: z.object({ present: z.boolean(), value: json.default(null) }),
  assertion: z.object({
    object_id: z.string(),
    property_name: z.string(),
    value: json.default(null),
    source_date: z.string().nullable().default(null),
    data_source_id: z.string().default(""),
  }),
});

export const workspaceProposalSchema = z.object({
  id: z.string(),
  title: z.string(),
  action: z.string(),
  status: z.enum(["pending", "approved", "rejected"]),
  proposed_by: z.string(),
  proposed_at: z.string().nullable().default(null),
  target_id: z.string().default(""),
  other_id: z.string().default(""),
  evidence_ids: z.array(z.string()).default([]),
  citation: citationSchema.nullable().default(null),
  changes: proposedChangesSchema.nullable().default(null),
  source_date: z.string().nullable().default(null),
  origin: z.object({ kind: z.string() }).passthrough().nullable().default(null),
  property_change: propertyChangeSchema.nullable().default(null),
  property_selection: z.object({ reason: z.string() }).nullable().default(null),
});

export const reviewWorkspaceSchema = z.object({
  proposals: z.array(workspaceProposalSchema).default([]),
  tasks: z.array(z.object({
    id: z.string(), title: z.string(), assigned_to: z.string(), status: z.enum(["open", "done"]),
  })).default([]),
  notes: z.array(z.object({ id: z.string(), body: z.string(), author: z.string(), created_at: z.string() })).default([]),
  audit: z.array(z.object({
    id: z.string(), actor: z.string(), operation: z.string(), target_id: z.string(), created_at: z.string(),
  })).default([]),
  evidence: z.array(z.object({ id: z.string(), title: z.string() })).default([]),
  ontology: z.object({ objects: z.array(z.object({ id: z.string(), type_id: z.string(), name: z.string() })) })
    .nullable().default(null),
});

export type QueueItem = z.infer<typeof queueItemSchema>;
export type ReviewQueue = z.infer<typeof reviewQueueSchema>;
export type PropertyChange = z.infer<typeof propertyChangeSchema>;
export type WorkspaceProposal = z.infer<typeof workspaceProposalSchema>;
export type ReviewWorkspace = z.infer<typeof reviewWorkspaceSchema>;

import { z } from "zod";
import { actionTypeEntrySchema, actionTypeSchema, proposalReceiptSchema } from "../proposals/proposalContracts";
import type { ActionType, ActionTypeEntry, ProposalReceipt } from "../proposals/proposalContracts";
import type { Api } from "../proposals/useProposalData";
import { interfaceSchema, linkTypeSchema, objectTypeSchema, typePreviewSchema, valueTypeSchema } from "../typeContracts";
import type { TypeChangeRequest, TypeDefinition, TypeKind, TypePreview } from "../typeContracts";

const DEFINITION_SCHEMAS = {
  object: objectTypeSchema, link: linkTypeSchema, value: valueTypeSchema, interface: interfaceSchema,
} as const;

export const actionLogItemSchema = z.object({
  id: z.string(),
  title: z.string(),
  action_version: z.number().int(),
  status: z.string(),
  proposed_by: z.string(),
  reviewed_by: z.string().nullable().default(null),
});
export type ActionLogItem = z.infer<typeof actionLogItemSchema>;

export const actionApprovalPath = (actionId: string, version: number) =>
  `action-types/${encodeURIComponent(actionId)}/versions/${version}/approval`;

export async function previewTypeChange(api: Api, request: TypeChangeRequest): Promise<TypePreview> {
  const raw: unknown = await api.post("types/preview", { json: request }).json();
  return typePreviewSchema.parse(raw);
}

export async function proposeTypeChange(api: Api, title: string, expectedVersion: number, request: TypeChangeRequest):
  Promise<ProposalReceipt> {
  const raw: unknown = await api.post("proposals", { json: { title, action: "change_type",
    idempotency_key: crypto.randomUUID(), expected_version: expectedVersion, evidence_ids: [], type_change: request } })
    .json();
  return proposalReceiptSchema.parse(raw);
}

export async function loadVersions(api: Api, kind: TypeKind, id: string, signal: AbortSignal):
  Promise<TypeDefinition[]> {
  const raw: unknown = await api.get(`types/${kind}/${encodeURIComponent(id)}/versions`, { signal }).json();
  return z.array(DEFINITION_SCHEMAS[kind]).parse(raw);
}

export async function saveActionType(api: Api, definition: unknown, id: string): Promise<ActionType> {
  const raw: unknown = await api.post(`action-types/${encodeURIComponent(id)}/versions`,
    { json: { request_id: crypto.randomUUID(), definition } }).json();
  return actionTypeSchema.parse(raw);
}

export async function activateActionType(api: Api, entry: ActionTypeEntry, version: number | null):
  Promise<ActionTypeEntry> {
  const raw: unknown = await api.post(`action-types/${encodeURIComponent(entry.definition.id)}/activation`, {
    json: { request_id: crypto.randomUUID(), version, expected_active_version: entry.active_version },
  }).json();
  return actionTypeEntrySchema.parse(raw);
}

export async function loadActionLog(api: Api, id: string): Promise<ActionLogItem[]> {
  const raw: unknown = await api.get(`action-types/${encodeURIComponent(id)}/log`).json();
  return z.array(actionLogItemSchema).parse(raw);
}

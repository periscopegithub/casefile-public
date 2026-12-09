import type { Api } from "../proposals/useProposalData";
import { triggerDefinitionSchema, triggerEntrySchema, triggerFiringListSchema } from "./triggerContracts";
import type { TriggerDefinition, TriggerEntry, TriggerFiring } from "./triggerContracts";

const triggerPath = (triggerId: string) => `triggers/${encodeURIComponent(triggerId)}`;

export const triggerApprovalPath = (triggerId: string, version: number) =>
  `triggers/${encodeURIComponent(triggerId)}/versions/${version}/approval`;

export async function saveTrigger(api: Api, id: string, requestId: string, definition: TriggerDefinition):
  Promise<TriggerDefinition> {
  const raw: unknown = await api.post(`${triggerPath(id)}/versions`, { json: { request_id: requestId, definition } }).json();
  return triggerDefinitionSchema.parse(raw);
}

export async function activateTrigger(api: Api, entry: TriggerEntry, version: number | null): Promise<TriggerEntry> {
  const raw: unknown = await api.post(`${triggerPath(entry.definition.id)}/activation`, {
    json: { request_id: crypto.randomUUID(), version, expected_active_version: entry.active_version },
  }).json();
  return triggerEntrySchema.parse(raw);
}

export async function loadFirings(api: Api, id: string, limit: number, signal: AbortSignal): Promise<TriggerFiring[]> {
  const raw: unknown = await api.get(`${triggerPath(id)}/firings`, { searchParams: { limit }, signal }).json();
  return triggerFiringListSchema.parse(raw);
}

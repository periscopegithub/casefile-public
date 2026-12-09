import type { QueueItem, ReviewWorkspace, WorkspaceProposal } from "./reviewContracts";

export const NOT_PENDING = "This proposal isn't pending any more, or you can't open it.";
export const MAX_OBJECT_IDS = 50;

const text = (value: unknown) => typeof value === "string" ? value : "";

export function originLabel(origin: WorkspaceProposal["origin"]): string {
  if (origin === null) return "";
  if (origin.kind === "trigger") {
    return `Drafted by trigger ${text(origin.trigger_id)} for ${text(origin.on_behalf_of)}`;
  }
  if (origin.kind === "assistant") return "Drafted from an assistant answer";
  return "Drafted by an automated source";
}

export function proposerLine(item: QueueItem): string {
  return `Proposed by ${item.proposer.staff_id} · ${item.proposer.team_label}`;
}

export function whenText(iso: string | null): string {
  if (!iso) return "";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

export function objectNames(workspace: ReviewWorkspace | null): Record<string, string> {
  return Object.fromEntries((workspace?.ontology?.objects ?? []).map(object => [object.id, object.name]));
}

export function evidenceTitles(workspace: ReviewWorkspace | null): Record<string, string> {
  return Object.fromEntries((workspace?.evidence ?? []).map(item => [item.id, item.title]));
}

export function citedSources(proposal: WorkspaceProposal): string[] {
  const ids = [...proposal.evidence_ids];
  const cited = proposal.citation?.evidence_id;
  if (cited && !ids.includes(cited)) ids.push(cited);
  return ids;
}

function targets(proposal: WorkspaceProposal): string[] {
  const changes = proposal.changes;
  const created = new Set((changes?.objects ?? []).map(object => object.id));
  const ids = [proposal.target_id, proposal.other_id,
    ...[...(changes?.links ?? []), ...(changes?.retire ?? [])].flatMap(link => [link.source_id, link.target_id]),
    proposal.property_change?.assertion.object_id ?? ""];
  return ids.filter(id => id !== "" && !created.has(id));
}

export function proposalObjectIds(items: readonly QueueItem[], proposals: ReadonlyMap<string, WorkspaceProposal>,
  max: number = MAX_OBJECT_IDS): string[] {
  const ids = new Set<string>();
  for (const item of items) {
    const proposal = proposals.get(item.id);
    if (!proposal) continue;
    for (const id of targets(proposal)) {
      if (ids.size >= max) return [...ids];
      ids.add(id);
    }
  }
  return [...ids];
}

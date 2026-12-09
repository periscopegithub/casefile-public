import type { EntityDetail } from "../entities/detail/detailContracts";
import type { FieldGroup, FieldRow } from "../entities/detail/fieldRows";

export type AnswerOrigin = {
  readonly kind: "assistant";
  readonly conversation_id: string;
  readonly turn_id: string;
  readonly sequence: number;
};
export type ProposalEntry = "graph_pair" | "graph_link" | "evidence";
export type DraftObject = { readonly id: string; readonly name?: string | undefined; readonly type_id?: string | undefined };
export type DraftLink = { readonly id: string; readonly label?: string | undefined };
export type DraftProof = { readonly evidence_id: string; readonly quote?: string | undefined };
export type PinCandidate = {
  readonly object_id: string;
  readonly object_name: string;
  readonly object_version: number;
  readonly property: string;
  readonly property_label: string;
  readonly assertion_id: string;
  readonly text: string;
  readonly source: string;
  readonly source_date: string;
  readonly evidence_id: string | null;
};
export type ProposalDraft = {
  readonly title?: string | undefined;
  readonly action?: string | undefined;
  readonly entry?: ProposalEntry | undefined;
  readonly objects?: readonly DraftObject[] | undefined;
  readonly links?: readonly DraftLink[] | undefined;
  readonly parameters?: Readonly<Record<string, string>> | undefined;
  readonly proof?: DraftProof | undefined;
  readonly pin?: PinCandidate | undefined;
  readonly origin?: AnswerOrigin | undefined;
};

export const TITLE_LIMIT = 200;

export function cutTitle(text: string): string {
  return Array.from(text).slice(0, TITLE_LIMIT).join("");
}

export function changeDraft(object: DraftObject): ProposalDraft {
  return { objects: [object] };
}

export function entityDraft(typeId?: string, proof?: DraftProof): ProposalDraft {
  return {
    action: "create_object",
    entry: "evidence",
    parameters: typeId ? { object_type: typeId } : {},
    ...(proof ? { proof } : {}),
  };
}

export function linkDraft(source: DraftObject, target: DraftObject, linkTypeId?: string): ProposalDraft {
  return {
    action: "create_link",
    entry: "graph_pair",
    objects: [source, target],
    parameters: linkTypeId ? { link_type: linkTypeId } : {},
  };
}

export function retireDraft(link: {
  readonly id: string;
  readonly label?: string | undefined;
  readonly sourceName?: string | undefined;
  readonly targetName?: string | undefined;
}): ProposalDraft {
  const { id, label, sourceName, targetName } = link;
  if (label && sourceName && targetName) {
    return {
      action: "retire_link",
      entry: "graph_link",
      links: [{ id, label: `${label} · ${sourceName} → ${targetName}` }],
      title: cutTitle(`Retire ${label}: ${sourceName} → ${targetName}`),
    };
  }
  return { action: "retire_link", entry: "graph_link", links: [{ id }], title: cutTitle(`Retire link ${id}`) };
}

export function taskDraft(title: string): ProposalDraft {
  return { action: "create_task", title };
}

export function pinDraft(pin: PinCandidate): ProposalDraft {
  return { action: "select_property_value", pin, title: cutTitle(`Use “${pin.text}” for ${pin.property_label}`) };
}

export function pinFromRow(detail: EntityDetail, group: FieldGroup, row: FieldRow): PinCandidate {
  return {
    object_id: detail.object.id,
    object_name: detail.object.name,
    object_version: detail.object.version,
    property: group.property,
    property_label: group.label,
    assertion_id: row.assertionId ?? "",
    text: row.text,
    source: row.source,
    source_date: row.sourceDate,
    evidence_id: row.evidenceId,
  };
}

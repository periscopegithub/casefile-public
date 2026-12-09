import type { TypePresentation } from "../../api/contracts";
import type { JsonValue } from "../entityContracts";
import { formatValue } from "../entityFormat";
import type { Candidate, EntityDetail } from "./detailContracts";

export const COLLAPSE_AT = 3;
export const NOTES_KEY = "notes";
export const PROPERTIES_KEY = "properties";

export type FieldRow = {
  readonly key: string;
  readonly assertionId: string | null;
  readonly text: string;
  readonly source: string;
  readonly sourceDate: string;
  readonly security: string;
  readonly primary: boolean;
  readonly conflict: boolean;
  readonly evidenceId: string | null;
};

export type FieldGroup = { readonly property: string; readonly label: string; readonly rows: readonly FieldRow[] };

export type FieldsModel = {
  readonly groups: readonly FieldGroup[];
  readonly notes: string;
  readonly properties: readonly { readonly key: string; readonly text: string }[];
};

type Displayed = { readonly text: string; readonly sourceId: string };

const NOT_GROUPS: ReadonlySet<string> = new Set([NOTES_KEY, PROPERTIES_KEY]);

function sourceLabel(detail: EntityDetail, id: string): string {
  if (!id) return "";
  return Object.hasOwn(detail.source_labels, id) ? detail.source_labels[id] ?? id : id;
}

function displayedValue(detail: EntityDetail, property: string): JsonValue | undefined {
  const { properties } = detail.object;
  return Object.hasOwn(properties, property) ? properties[property] : undefined;
}

function displayed(detail: EntityDetail, property: string): Displayed | null {
  const { object } = detail;
  if (property === "name") return { text: formatValue(object.name), sourceId: object.name_source_id };
  const text = formatValue(displayedValue(detail, property));
  if (text === "") return null;
  const sourceId = Object.hasOwn(object.property_sources, property) ? object.property_sources[property] ?? "" : "";
  return { text, sourceId };
}

function candidateRow(detail: EntityDetail, candidate: Candidate, text: string): FieldRow {
  return {
    key: candidate.id,
    assertionId: candidate.id,
    text,
    source: sourceLabel(detail, candidate.data_source_id),
    sourceDate: candidate.source_date ?? "",
    security: candidate.security_level === null ? "" : String(candidate.security_level),
    primary: false,
    conflict: false,
    evidenceId: candidate.source?.evidence_id ?? null,
  };
}

function newestDatedFirstThenById(left: FieldRow, right: FieldRow): number {
  if (left.sourceDate !== right.sourceDate) {
    if (left.sourceDate === "") return 1;
    if (right.sourceDate === "") return -1;
    return left.sourceDate < right.sourceDate ? 1 : -1;
  }
  if (left.key === right.key) return 0;
  return left.key < right.key ? -1 : 1;
}

function groupRows(detail: EntityDetail, property: string, candidates: readonly Candidate[]): FieldRow[] {
  const rows = candidates.flatMap(candidate => {
    const text = formatValue(candidate.value);
    return text === "" ? [] : [candidateRow(detail, candidate, text)];
  });
  const pinnedId = Object.hasOwn(detail.object.pinned, property) ? detail.object.pinned[property] : undefined;
  const shown = displayed(detail, property);
  let primary = rows.find(row => pinnedId !== undefined && row.assertionId === pinnedId) ?? null;
  if (primary === null && shown !== null) {
    const match = candidates.find(candidate => candidate.data_source_id === shown.sourceId
      && formatValue(candidate.value) === shown.text);
    primary = rows.find(row => match !== undefined && row.assertionId === match.id) ?? null;
    if (primary === null && shown.text !== "") {
      primary = { key: `displayed:${property}`, assertionId: null, text: shown.text,
        source: sourceLabel(detail, shown.sourceId), sourceDate: "", security: "", primary: true, conflict: false,
        evidenceId: null };
    }
  }
  const rest = rows.filter(row => row !== primary).sort(newestDatedFirstThenById);
  const ordered = primary === null ? rest : [{ ...primary, primary: true }, ...rest];
  const reference = ordered[0]?.text;
  return ordered.map((row, index) => index > 0 && row.text !== reference ? { ...row, conflict: true } : row);
}

function groupOrder(detail: EntityDetail, shown: TypePresentation | null, byProperty: ReadonlyMap<string, Candidate[]>):
  string[] {
  const order: string[] = [];
  const seen = new Set<string>();
  const add = (property: string) => {
    if (seen.has(property) || NOT_GROUPS.has(property)) return;
    seen.add(property);
    order.push(property);
  };
  add("name");
  for (const column of shown?.columns ?? []) add(column.property);
  for (const property of detail.definition.properties) add(property.name);
  for (const property of byProperty.keys()) add(property);
  for (const property of Object.keys(detail.object.properties)) add(property);
  return order;
}

function groupLabel(detail: EntityDetail, shown: TypePresentation | null, property: string): string {
  const column = shown?.columns.find(item => item.property === property);
  const definition = detail.definition.properties.find(item => item.name === property);
  const label = column?.label ?? definition?.label ?? (property === "name" ? "Name" : property);
  return definition?.deprecated ? `${label} (retired)` : label;
}

function notesText(detail: EntityDetail): string {
  const notes = formatValue(displayedValue(detail, NOTES_KEY));
  return notes !== "" ? notes : detail.object.description;
}

function propertiesGrid(detail: EntityDetail): { readonly key: string; readonly text: string }[] {
  const value = displayedValue(detail, PROPERTIES_KEY);
  if (value !== null && typeof value === "object" && !Array.isArray(value)) {
    return Object.entries(value).flatMap(([key, item]) => {
      const text = formatValue(item);
      return text === "" ? [] : [{ key, text }];
    });
  }
  const text = formatValue(value);
  return text === "" ? [] : [{ key: PROPERTIES_KEY, text }];
}

export function fieldsModel(detail: EntityDetail, shown: TypePresentation | null): FieldsModel {
  const byProperty = new Map<string, Candidate[]>();
  for (const candidate of detail.assertions) {
    const list = byProperty.get(candidate.property_name);
    if (list) list.push(candidate);
    else byProperty.set(candidate.property_name, [candidate]);
  }
  const groups = groupOrder(detail, shown, byProperty).flatMap(property => {
    const rows = groupRows(detail, property, byProperty.get(property) ?? []);
    return rows.length === 0 ? [] : [{ property, label: groupLabel(detail, shown, property), rows }];
  });
  return { groups, notes: notesText(detail), properties: propertiesGrid(detail) };
}

export function visibleRows(group: FieldGroup, expanded: boolean): readonly FieldRow[] {
  return expanded ? group.rows : group.rows.slice(0, COLLAPSE_AT);
}

export function hasMore(group: FieldGroup): boolean {
  return group.rows.length > COLLAPSE_AT;
}

export function canUse(row: FieldRow): boolean {
  return row.assertionId !== null && !row.primary;
}

import type { Presentation } from "../../api/contracts";
import type { TimelineItem } from "./detailContracts";

export const DEFAULT_COLOR = "#6b7280";
export const DEFAULT_ICON = "Circle";

export type RelationshipGroup = {
  readonly typeId: string;
  readonly label: string;
  readonly color: string;
  readonly icon: string;
  readonly items: readonly TimelineItem[];
};

export type TypeLook = { readonly label: string; readonly color: string; readonly icon: string };

export function typeLook(presentation: Presentation | null, typeId: string, fallbackLabel = typeId): TypeLook {
  const shown = presentation && Object.hasOwn(presentation.object_types, typeId)
    ? presentation.object_types[typeId] ?? null : null;
  return shown ? { label: shown.label, color: shown.color, icon: shown.icon }
    : { label: fallbackLabel, color: DEFAULT_COLOR, icon: DEFAULT_ICON };
}

export function labelOptions(items: readonly TimelineItem[]): string[] {
  return [...new Set(items.map(item => item.label))];
}

export function relationshipGroups(items: readonly TimelineItem[], presentation: Presentation | null,
  label: string | null): RelationshipGroup[] {
  const byType = new Map<string, TimelineItem[]>();
  for (const item of items) {
    if (label !== null && item.label !== label) continue;
    const list = byType.get(item.other.type_id);
    if (list) list.push(item);
    else byType.set(item.other.type_id, [item]);
  }
  const listed = presentation ? Object.keys(presentation.object_types) : [];
  const order = [...listed.filter(typeId => byType.has(typeId)),
    ...[...byType.keys()].filter(typeId => !listed.includes(typeId))];
  return order.map(typeId => ({ typeId, ...typeLook(presentation, typeId), items: byType.get(typeId) ?? [] }));
}

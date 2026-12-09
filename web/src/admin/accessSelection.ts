import type { ReplicatePreview, TeamAccessView } from "./adminContracts";

export function checkedIds(view: TeamAccessView): ReadonlySet<string> {
  return new Set(view.sections.flatMap(section => section.items)
    .filter(item => item.checked && item.id !== view.own_source.id).map(item => item.id));
}

export function orderedIds(view: TeamAccessView, selected: ReadonlySet<string>): string[] {
  return view.sections.flatMap(section => section.items)
    .filter(item => item.id !== view.own_source.id && selected.has(item.id)).map(item => item.id);
}

export function sameSelection(a: ReadonlySet<string>, b: ReadonlySet<string>): boolean {
  return a.size === b.size && [...a].every(id => b.has(id));
}

export function previewSummary(preview: ReplicatePreview): string {
  return `${preview.added.length} added, ${preview.removed.length} removed`;
}

export function isNoChange(preview: ReplicatePreview): boolean {
  return preview.added.length === 0 && preview.removed.length === 0;
}

import type { ViewSnapshot } from "../../copilot/viewContextContract";
import { VIEW_LIMITS } from "../../copilot/viewContextContract";
import type { EntityDetail, TimelineItem } from "./detailContracts";

export type DetailStatus = "loading" | "ready" | "missing" | "error";

export function detailView(state: {
  readonly status: DetailStatus;
  readonly detail: EntityDetail | null;
  readonly items: readonly TimelineItem[];
}, urlTypeId: string): ViewSnapshot {
  const view = "entities.detail";
  if (state.status === "missing" || state.status === "error") {
    return { view, title: "Not found", type_id: null, focus_id: null, object_ids: [] };
  }
  const { detail } = state;
  if (state.status === "loading" || detail === null) {
    return { view, title: "Entity 360", type_id: urlTypeId, focus_id: null, object_ids: [] };
  }
  const focus = detail.object.id;
  const related: string[] = [];
  for (const item of state.items) {
    if (related.length >= VIEW_LIMITS.objectIds) break;
    if (item.other.id !== focus && !related.includes(item.other.id)) related.push(item.other.id);
  }
  return { view, title: detail.object.name, type_id: detail.object.type_id, focus_id: focus, object_ids: related };
}

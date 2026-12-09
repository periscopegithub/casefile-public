import type { ViewSnapshot } from "../copilot/viewContextContract";
import { VIEW_LIMITS } from "../copilot/viewContextContract";
import type { SourceDetail } from "./sourcesContracts";

export function sourcesView(q: string, page: number): ViewSnapshot {
  return { view: "sources", title: "Sources", query: q, page };
}

export function sourceDetailView(state: {
  readonly status: "loading" | "ready" | "missing" | "error";
  readonly document: SourceDetail | null;
}, evidenceId: string): ViewSnapshot {
  if (state.status === "ready" && state.document) {
    return { view: "sources.detail", title: state.document.title, focus_id: state.document.id,
      object_ids: state.document.entity_ids.slice(0, VIEW_LIMITS.objectIds) };
  }
  if (state.status === "loading") {
    return { view: "sources.detail", title: "Source document", focus_id: evidenceId, object_ids: [] };
  }
  return { view: "sources.detail", title: "Not found", focus_id: null, object_ids: [] };
}

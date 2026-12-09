import type { ViewSnapshot } from "../copilot/viewContextContract";
import type { SchemaTab, SchemaUrl } from "./schemaUrl";

export const SCHEMA_TAB_LABELS = { types: "Types", actions: "Action types" } as const satisfies Record<SchemaTab, string>;

export function schemaView(url: SchemaUrl): ViewSnapshot {
  return {
    view: "schema",
    title: `Schema · ${SCHEMA_TAB_LABELS[url.tab]}`,
    object_ids: [],
    type_id: url.tab === "types" && url.kind === "object" && url.type ? url.type : null,
    focus_id: url.tab === "types" ? url.type || null : url.action || null,
  };
}

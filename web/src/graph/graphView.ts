import type { ViewSnapshot } from "../copilot/viewContextContract";
import type { TopHighlight } from "./graphModel";

export const GRAPH_TITLE = "Graph";

export function graphViewSnapshot(input: {
  readonly nodeIds: readonly string[]; readonly linkIds: readonly string[];
  readonly selection: readonly string[]; readonly hiddenTypeIds: readonly string[];
  readonly hiddenLinkTypeIds: readonly string[]; readonly highlight: TopHighlight; readonly focusId: string | null;
}): ViewSnapshot {
  const { highlight } = input;
  return {
    view: "graph", title: GRAPH_TITLE, object_ids: [], focus_id: input.focusId,
    selection_ids: input.selection.slice(0, 10),
    graph: {
      node_ids: input.nodeIds.slice(0, 150), link_ids: input.linkIds.slice(0, 300),
      hidden_type_ids: input.hiddenTypeIds.slice(0, 20), hidden_link_type_ids: input.hiddenLinkTypeIds.slice(0, 40),
      highlight: highlight ? { kind: highlight.kind, ids: highlight.nodeIds.slice(0, 20) } : null,
    },
  };
}

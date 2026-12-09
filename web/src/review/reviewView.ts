import type { ViewSnapshot } from "../copilot/viewContextContract";
import type { QueueItem, WorkspaceProposal } from "./reviewContracts";
import { proposalObjectIds } from "./reviewFormat";
import { isQueueTab } from "./reviewUrl";
import type { ReviewTab } from "./reviewUrl";

export function reviewView(tab: ReviewTab, items: readonly QueueItem[],
  proposals: ReadonlyMap<string, WorkspaceProposal>, openId: string): ViewSnapshot {
  if (!isQueueTab(tab)) return { view: "review", title: "Review", object_ids: [], focus_id: null };
  return { view: "review", title: "Review", object_ids: proposalObjectIds(items, proposals),
    focus_id: openId || null };
}

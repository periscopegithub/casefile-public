import {describe, expect, it} from "vitest";
import {normalizeView} from "../copilot/viewContextContract";
import {queueItemSchema, reviewWorkspaceSchema, workspaceProposalSchema} from "./reviewContracts";
import {reviewView} from "./reviewView";
import {queueItems, reviewWorkspace} from "../dashboard/screensTestSupport";

const workspace = reviewWorkspaceSchema.parse(reviewWorkspace);
const onLim = workspaceProposalSchema.parse({id: "q7", title: "Lim Ah Kow", action: "create_task", status: "pending",
  proposed_by: "ana", target_id: "p02"});
const proposals = new Map([...workspace.proposals, onLim].map(proposal => [proposal.id, proposal]));
const items = [queueItems.q1, queueItems.q2, {...(queueItems.q1 as object), id: "q7", title: "Lim Ah Kow"}]
  .map(raw => queueItemSchema.parse(raw));

describe("the review view", () => {
  it("registers the review view with the listed proposals' targets and the open proposal", () => {
    // Given the listed proposals on Tan Wei Ming, his phone and Lim Ah Kow, with q1 open.
    // Then the context names their objects and the open proposal.
    expect(normalizeView(reviewView("awaiting", items, proposals, "q1"), "/review?proposal=q1")).toEqual({
      view: "review", title: "Review", route: "/review?proposal=q1", type_id: null, query: "", sort: null, order: null,
      page: 1, object_ids: ["p01", "ph1", "p02"], focus_id: "q1", selection_ids: [], graph: null});
    // And nothing open means no focus.
    const closed = normalizeView(reviewView("all", items, proposals, ""), "/review?tab=all");
    expect([closed.title, closed.object_ids, closed.focus_id]).toEqual(["Review", ["p01", "ph1", "p02"], null]);
  });

  it("registers no ids on the Tasks, Notes and Activity log tabs", () => {
    for (const tab of ["tasks", "notes", "activity"] as const) {
      // Given a tab that lists no proposals, with a proposal id still in the URL.
      // Then the context names nothing.
      expect(reviewView(tab, items, proposals, "q1")).toEqual({view: "review", title: "Review", object_ids: [],
        focus_id: null});
    }
  });
});

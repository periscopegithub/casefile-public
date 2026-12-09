import {describe, expect, it} from "vitest";
import {queueItemSchema, reviewQueueSchema, reviewWorkspaceSchema, workspaceProposalSchema} from "./reviewContracts";
import {HIGHER, queueItems, reviewWorkspace} from "../dashboard/screensTestSupport";

const listed = {kind: "proposal", id: "q1", title: "Tan Wei Ming uses +65 8777 8888",
  proposer: {staff_id: "ana", team_label: "Intel unit Singapore APAC (T0003)"}, created_at: "2026-11-20T08:00:00+00:00",
  can_approve: false, reason: HIGHER};

describe("the review contracts", () => {
  it("parses a queue item exactly as the server lists it", () => {
    // Given a queue item with the server's keys.
    // Then it parses unchanged, and so do the fixtures.
    expect(queueItemSchema.parse(listed)).toEqual(listed);
    for (const raw of Object.values(queueItems)) expect(queueItemSchema.safeParse(raw).success).toBe(true);
    // And an unknown kind or a missing reason is refused.
    expect(queueItemSchema.safeParse({...listed, kind: "task"}).success).toBe(false);
    const {reason: _reason, ...noReason} = listed;
    expect(queueItemSchema.safeParse(noReason).success).toBe(false);
    // And a page's next offset is null or a number.
    for (const next of [null, 50]) {
      expect(reviewQueueSchema.parse({tab: "all", items: [listed], next_offset: next}).next_offset).toBe(next);
    }
  });

  it("parses the projected workspace and defaults what the server leaves out", () => {
    // Given the projected workspace with keys the review screen does not use.
    const workspace = reviewWorkspaceSchema.parse(reviewWorkspace);
    // Then the unused keys are stripped.
    expect(Object.keys(workspace).sort()).toEqual(["audit", "evidence", "notes", "ontology", "proposals", "tasks"]);
    expect(workspace.proposals.map(proposal => proposal.id)).toEqual(["q1", "q2", "q3", "q4", "q5", "old-1"]);
    // And a citation's hash is stripped.
    const [q1, q2] = workspace.proposals;
    expect(q1?.citation).toEqual({evidence_id: "JD-TEXT-t1", version: 1, locator: "lines 1-1",
      quote: "seen using +65 8777 8888"});
    expect(q2?.property_change?.assertion.object_id).toBe("p01");
    // And a proposal without its optional parts gets nulls.
    const bare = workspaceProposalSchema.parse({id: "b1", title: "Bare", action: "create_task", status: "pending",
      proposed_by: "ana"});
    expect([bare.citation, bare.changes, bare.source_date, bare.origin, bare.property_change, bare.property_selection])
      .toEqual([null, null, null, null, null, null]);
    expect([bare.target_id, bare.other_id, bare.evidence_ids]).toEqual(["", "", []]);
    // And a workspace without an ontology parses.
    expect(reviewWorkspaceSchema.parse({...(reviewWorkspace as object), ontology: null}).ontology).toBeNull();
  });
});

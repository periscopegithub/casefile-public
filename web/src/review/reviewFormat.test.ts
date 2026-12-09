import {describe, expect, it} from "vitest";
import {queueItemSchema, reviewWorkspaceSchema, workspaceProposalSchema} from "./reviewContracts";
import type {WorkspaceProposal} from "./reviewContracts";
import {citedSources, evidenceTitles, objectNames, originLabel, proposalObjectIds, proposerLine} from "./reviewFormat";
import {queueItems, reviewWorkspace} from "../dashboard/screensTestSupport";

const workspace = reviewWorkspaceSchema.parse(reviewWorkspace);
const byId = new Map<string, WorkspaceProposal>(workspace.proposals.map(proposal => [proposal.id, proposal]));
const item = (id: keyof typeof queueItems) => queueItemSchema.parse(queueItems[id]);
const listedAs = (id: string) => queueItemSchema.parse({...(queueItems.q1 as object), id});
const proposal = (id: string, value: object): WorkspaceProposal => workspaceProposalSchema.parse({id, title: id,
  action: "create_link", status: "pending", proposed_by: "ana", ...value});

describe("the review format", () => {
  it("labels who or what drafted a proposal and never names a conversation or turn", () => {
    // Given proposals drafted by a trigger, an assistant answer, another source and a person.
    const trigger = byId.get("q3")?.origin ?? null, assistant = byId.get("q5")?.origin ?? null;
    // Then each says who drafted it, and a person's own proposal says nothing.
    expect(originLabel(trigger)).toBe("Drafted by trigger flag_high_value for reviewer-a");
    expect(originLabel(assistant)).toBe("Drafted from an assistant answer");
    expect(originLabel({kind: "schedule"})).toBe("Drafted by an automated source");
    expect(originLabel(null)).toBe("");
    // And the assistant's conversation and turn stay out of the label.
    expect(originLabel(assistant)).not.toMatch(/conversation-7|turn-9/);
  });

  it("collects the target object ids of the listed proposals, at most 50, without created objects", () => {
    // Given the listed link and property proposals on Tan Wei Ming and his phone.
    // Then their objects are named once each, in list order.
    expect(proposalObjectIds([item("q1"), item("q2")], byId)).toEqual(["p01", "ph1"]);
    // Given a proposal that creates an object and links it to Lim Ah Kow.
    const created = proposal("c1", {changes: {objects: [{id: "new-1", type_id: "person", name: "New person"}],
      links: [{id: "l1", type_id: "uses", source_id: "new-1", target_id: "p02"}]}});
    // Then the object that does not exist yet is left out.
    expect(proposalObjectIds([listedAs("c1")], new Map([["c1", created]]))).toEqual(["p02"]);
    // Given 60 proposals on distinct targets, a blank one and a repeated one.
    const many = new Map<string, WorkspaceProposal>(Array.from({length: 60}, (_, index) =>
      [`m${index}`, proposal(`m${index}`, {target_id: `o${index}`})]));
    many.set("blank", proposal("blank", {target_id: "", other_id: ""}));
    many.set("again", proposal("again", {target_id: "o0", other_id: "o0"}));
    const listed = ["blank", "again", ...Array.from({length: 60}, (_, index) => `m${index}`)].map(listedAs);
    // Then at most 50 ids are kept, blanks skipped and repeats once.
    const ids = proposalObjectIds(listed, many);
    expect(ids).toHaveLength(50);
    expect(ids.slice(0, 2)).toEqual(["o0", "o1"]);
    expect(new Set(ids).size).toBe(50);
    expect(ids).not.toContain("");
    expect(proposalObjectIds(listed, many, 3)).toEqual(["o0", "o1", "o2"]);
  });

  it("names objects and cited sources from the workspace", () => {
    // Given the projected workspace.
    // Then objects and evidence are named by id.
    expect(objectNames(workspace)).toEqual({p01: "Tan Wei Ming", ph1: "+65 8777 8888", p02: "Lim Ah Kow"});
    expect(evidenceTitles(workspace)).toEqual({"JD-TEXT-t1": "Surveillance log 12"});
    expect(objectNames(null)).toEqual({});
    expect(evidenceTitles(null)).toEqual({});
    // And a proposal's cited sources are its evidence, then its citation's document once.
    const q1 = byId.get("q1");
    if (!q1) throw new Error("No q1");
    expect(citedSources(q1)).toEqual(["JD-TEXT-t1"]);
    expect(citedSources({...q1, evidence_ids: ["E2"]})).toEqual(["E2", "JD-TEXT-t1"]);
    expect(citedSources({...q1, evidence_ids: [], citation: null})).toEqual([]);
    // And the proposer line names the staff member and the Team label.
    expect(proposerLine(item("q1"))).toBe("Proposed by ana · Intel unit Singapore APAC (T0003)");
  });
});

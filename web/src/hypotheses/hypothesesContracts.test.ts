import {describe, expect, it} from "vitest";
import {filterHypotheses, HYPOTHESIS_STATUSES, hypothesesWorkspaceSchema, STATUS_LABELS} from "./hypothesesContracts";

const workspace = hypothesesWorkspaceSchema.parse({meta: {version: 7}, tasks: [],
  hypotheses: [
    {id: "H1", title: "Tan Wei Ming runs the Jurong route", statement: "The Jurong shipments follow his calls.",
      supporting: ["JD-TEXT-t1"], contradicting: [], status: "under_review"},
    {id: "H2", title: "The vessel changed owners", statement: "A shell company in Labuan bought it.",
      supporting: [], contradicting: ["JD-TEXT-t2"], status: "supported"},
    {id: "H3", title: "A second courier", statement: "Someone else carries the tan bags of cash.",
      supporting: [], contradicting: [], data_source_id: "T0003"},
  ],
  evidence: [{id: "JD-TEXT-t1", title: "Surveillance log 12", kind: "text"}]});
const [h1, h2, h3] = workspace.hypotheses;

describe("the hypotheses contracts", () => {
  it("defaults a workspace without hypotheses", () => {
    // Given a workspace with neither hypotheses nor evidence.
    // Then both lists default to empty.
    expect(hypothesesWorkspaceSchema.parse({meta: {version: 1}})).toEqual({hypotheses: [], evidence: []});
    // And a hypothesis without a status is unreviewed, with the four status labels.
    expect(h3?.status).toBe("unreviewed");
    expect(HYPOTHESIS_STATUSES).toEqual(["unreviewed", "under_review", "supported", "rejected"]);
    expect(STATUS_LABELS).toEqual({unreviewed: "Unreviewed", under_review: "Under review", supported: "Supported",
      rejected: "Rejected"});
    // And only the evidence titles are kept.
    expect(workspace.evidence).toEqual([{id: "JD-TEXT-t1", title: "Surveillance log 12"}]);
  });

  it("filters by search text and status", () => {
    // Given three hypotheses.
    const all = workspace.hypotheses;
    // Then the search matches the title or the statement, ignoring capitals and spaces around it, in order.
    expect(filterHypotheses(all, {q: "", status: "all"})).toEqual(all);
    expect(filterHypotheses(all, {q: "  JURONG ", status: "all"})).toEqual([h1]);
    expect(filterHypotheses(all, {q: "labuan", status: "all"})).toEqual([h2]);
    expect(filterHypotheses(all, {q: "tan", status: "all"})).toEqual([h1, h3]);
    // And the status narrows the list, alone or with the search.
    expect(filterHypotheses(all, {q: "", status: "supported"})).toEqual([h2]);
    expect(filterHypotheses(all, {q: "", status: "unreviewed"})).toEqual([h3]);
    expect(filterHypotheses(all, {q: "jurong", status: "supported"})).toEqual([]);
    expect(filterHypotheses(all, {q: "", status: "rejected"})).toEqual([]);
  });
});

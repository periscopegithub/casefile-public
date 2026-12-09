import { describe, expect, it } from "vitest";
import { chatTurnSchema, conversationDetailSchema, conversationSchema, isHiddenTurn, turnPayloadKey, turnRequestSchema } from "./chatContracts";

const conversation = { id: "c1", title: "Ledger review", created_at: "now", updated_at: "now" };
const run = { id: "r1", question: "Which transfers lack an invoice?", mode: "evidence_search", status: "completed",
  created_at: "now", result: null, steps: [], error: null, model: "none", attempts: 1 };
const turn = { id: "t1", sequence: 1, selected_objects: [], related_objects: [], run };
const hidden = { id: "t2", sequence: 2, hidden: true, notice: "This turn is no longer available." };
const view = { view: "graph" as const, title: "Graph", route: "/graph", type_id: null, query: "", sort: null, order: null, page: 1,
  object_ids: ["tan", "som"], focus_id: null, selection_ids: ["tan"], graph: null };

describe("chat contracts", () => {
  it("defaults the read-time fields an older server, or a field at its default, leaves out", () => {
    // Given a detail with no failure code, source, asked-from or last sequence, when parsed, then each defaults.
    expect(conversationDetailSchema.parse({ conversation, turns: [turn] })).toEqual({ conversation,
      turns: [{ ...turn, failure_code: null, source: null, asked_from: null, run: { ...run, prompt_version: "" } }], last_sequence: 0 });
  });

  it("keeps the failure code and last sequence the server sends", () => {
    // Given a failed turn and a last sequence, when parsed, then both are kept.
    const failed = { ...turn, id: "t2", sequence: 2, failure_code: "limit_reached",
      run: { ...run, id: "r2", status: "failed", error: "Analytical tool-call limit reached" } };
    const parsed = conversationDetailSchema.parse({ conversation, turns: [turn, failed], last_sequence: 5 });
    expect(parsed.last_sequence).toBe(5);
    expect(parsed.turns.map(item => isHiddenTurn(item) ? null : item.failure_code)).toEqual([null, "limit_reached"]);
  });

  it("keeps an unknown failure code as text and rejects a negative last sequence", () => {
    expect(chatTurnSchema.parse({ ...turn, failure_code: "a_later_code" }).failure_code).toBe("a_later_code");
    expect(conversationDetailSchema.safeParse({ conversation, turns: [], last_sequence: -1 }).success).toBe(false);
  });

  it("reads a conversation without a scope beyond its own id", () => {
    // Given the server's conversation shape, when parsed, then it has exactly id, title and the two dates.
    expect(conversationSchema.parse(conversation)).toEqual(conversation);
    expect(conversationSchema.safeParse({ id: "c1", title: "Ledger review", created_at: "now" }).success).toBe(false);
  });

  it("parses a hidden turn in place, keeping its position and notice", () => {
    // Given a visible, a hidden and a visible turn, when parsed, then the hidden one stays second with only its notice.
    const later = { ...turn, id: "t3", sequence: 3 };
    const parsed = conversationDetailSchema.parse({ conversation, turns: [turn, hidden, later] });
    expect(parsed.turns.map(item => [item.id, isHiddenTurn(item)])).toEqual([["t1", false], ["t2", true], ["t3", false]]);
    expect(parsed.turns[1]).toEqual(hidden);
    expect(conversationDetailSchema.safeParse({ conversation, turns: [{ ...hidden, notice: "" }] }).success).toBe(false);
  });

  it("keeps where a turn was asked from and rejects an unknown view", () => {
    // Given a turn asked from the graph, when parsed, then its view, title and object count are kept.
    const asked = { view: "graph", title: "Graph", object_count: 12 };
    expect(chatTurnSchema.parse({ ...turn, asked_from: asked }).asked_from).toEqual(asked);
    expect(chatTurnSchema.safeParse({ ...turn, asked_from: { ...asked, view: "timeline" } }).success).toBe(false);
    expect(chatTurnSchema.safeParse({ ...turn, asked_from: { ...asked, object_count: -1 } }).success).toBe(false);
  });

  it("keeps the source the server sends, defaults it to null and rejects a malformed one", () => {
    const source = { relation: "edit", turn_id: "t0", sequence: 2 };
    const unseen = { relation: "regenerate", turn_id: "t0", sequence: null };
    expect(chatTurnSchema.parse({ ...turn, source }).source).toEqual(source);
    expect(chatTurnSchema.parse({ ...turn, source: unseen }).source).toEqual(unseen);
    expect(chatTurnSchema.parse(turn).source).toBeNull();
    expect(chatTurnSchema.safeParse({ ...turn, source: { ...source, relation: "branch" } }).success).toBe(false);
    expect(chatTurnSchema.safeParse({ ...turn, source: { relation: "edit", turn_id: "t0" } }).success).toBe(false);
  });

  it("sends a turn source and makes it part of an uncertain request's identity", () => {
    const asked = { question: "Which transfers lack an invoice?", mode: "evidence_search" as const, selected_ids: [], analytical_context: null };
    const edit = { ...asked, source_turn_id: "t1", source_relation: "edit" as const };
    expect(turnRequestSchema.parse({ ...edit, request_id: crypto.randomUUID() })).toMatchObject(edit);
    expect(turnRequestSchema.parse({ ...asked, request_id: crypto.randomUUID() })).not.toHaveProperty("source_turn_id");
    expect(turnPayloadKey({ ...edit })).toBe(turnPayloadKey(edit));
    expect(new Set([asked, edit, { ...edit, source_relation: "regenerate" as const }, { ...edit, source_turn_id: "t2" }]
      .map(payload => turnPayloadKey(payload))).size).toBe(4);
  });

  it("sends the screen's view with a turn and makes it part of an uncertain request's identity", () => {
    // Given the same question asked from two views and from none, when keyed, then each key differs.
    const asked = { question: "What links these two?", mode: "personal" as const, selected_ids: [], analytical_context: null };
    const fromGraph = { ...asked, view };
    expect(turnRequestSchema.parse({ ...fromGraph, request_id: crypto.randomUUID() }).view).toEqual(view);
    expect(turnRequestSchema.parse({ ...asked, request_id: crypto.randomUUID() })).not.toHaveProperty("view");
    expect(new Set([asked, fromGraph, { ...asked, view: { ...view, selection_ids: [] } }].map(payload => turnPayloadKey(payload))).size).toBe(3);
    expect(turnRequestSchema.safeParse({ ...asked, view: { ...view, view: "timeline" }, request_id: crypto.randomUUID() }).success).toBe(false);
  });

  it("sends only Search evidence and Ask AI questions", () => {
    // Given the retired Live AI mode, when a request is parsed, then it is refused; the two Ontograph modes pass.
    const asked = { question: "Which transfers lack an invoice?", selected_ids: [], analytical_context: null, request_id: crypto.randomUUID() };
    expect(turnRequestSchema.safeParse({ ...asked, mode: "live" }).success).toBe(false);
    for (const mode of ["evidence_search", "personal"]) expect(turnRequestSchema.safeParse({ ...asked, mode }).success).toBe(true);
  });
});

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { analyticalResult } from "./analyticalTestFixtures";
import { conversationDetailSchema } from "./chatContracts";
import { runSchema, type Run } from "./runContracts";
import { TurnAnnouncer, trackTurns, turnAnnouncement } from "./TurnAnnouncer";

type Investigation = NonNullable<Run["result"]>;
const base = runSchema.parse({ id: "r1", question: "Which transfers lack an invoice?", mode: "evidence_search", status: "completed",
  created_at: "2026-10-11T11:00:00Z", result: null, steps: [], error: null, model: "", attempts: 1 });
const first = { evidence_id: "E1", locator: "Ledger line 4", quote: "Transfer to Harbor Freight 4,000" };
const second = { evidence_id: "E2", locator: "Ledger line 9", quote: "Transfer to Harbor Freight 2,500" };
const evidence: Investigation = {
  summary: "The March ledger lists two transfers to Harbor Freight. The second transfer has no matching invoice.",
  findings: [
    { statement: "Two transfers reached Harbor Freight.", kind: "source_assertion", citations: [first, second] },
    { statement: "No invoice matches the second transfer.", kind: "hypothesis", citations: [second] },
  ],
  alternatives: [], gaps: [], next_steps: [], abstained: false,
};
const single = (summary: string): Investigation => ({ ...evidence, summary, findings: [{ statement: "One transfer.", kind: "source_assertion", citations: [first] }] });

describe("turn announcements", () => {
  it("reads the first sentence of an evidence answer and counts its distinct cited sources", () => {
    expect(turnAnnouncement({ ...base, result: evidence })).toBe("Answer ready. The March ledger lists two transfers to Harbor Freight. 2 sources.");
  });
  it("reads an Organisation AI interpretation without citation markers and counts only cited references", () => {
    const text = "Answer ready. Read the calculation and source. 3 sources.";
    expect(turnAnnouncement({ ...base, mode: "personal", analytical_result: analyticalResult })).toBe(text);
    expect(turnAnnouncement({ ...base, mode: "personal", analytical_result: analyticalResult, result: evidence })).toBe(text);
  });
  it.each([
    ["one cited source", "One transfer lacks an invoice.", "Answer ready. One transfer lacks an invoice. 1 source."],
    ["a sentence without a full stop", "Two transfers reached Harbor Freight", "Answer ready. Two transfers reached Harbor Freight. 1 source."],
    ["a question", "Did the second transfer clear? The ledger is silent.", "Answer ready. Did the second transfer clear? 1 source."],
    ["a decimal number", "The balance fell by 3.5 percent. Later rows agree.", "Answer ready. The balance fell by 3.5 percent. 1 source."],
    ["a line break", "Ledger excerpt without a stop\nSecond line.", "Answer ready. Ledger excerpt without a stop. 1 source."],
    ["record text that looks like Markdown", "Ledger **line** 4 [x](y) [[E1]]. More.", "Answer ready. Ledger **line** 4 [x](y) [[E1]]. 1 source."],
    ["no summary", "", "Answer ready. 1 source."],
  ])("handles %s", (_name, summary, text) => {
    expect(turnAnnouncement({ ...base, result: single(summary) })).toBe(text);
  });
  it("reads a Markdown answer as the plain text of its first sentence", () => {
    const summary = "## Summary\n\n**Two** transfers reached [Harbor Freight](https://example.test/hf) [[E1]]. Then `more`.";
    expect(turnAnnouncement({ ...base, mode: "live", result: single(summary) })).toBe("Answer ready. Two transfers reached Harbor Freight. 1 source.");
  });
  it.each([
    ["at a word boundary", `${"word ".repeat(30).trim()}.`, `Answer ready. ${"word ".repeat(23).trim()}… 2 sources.`],
    ["inside a word", `${"abcdefghi ".repeat(20).trim()}.`, `Answer ready. ${"abcdefghi ".repeat(11).trim()}… 2 sources.`],
    ["with no spaces", "x".repeat(300), `Answer ready. ${"x".repeat(114)}… 2 sources.`],
  ])("trims a long sentence %s and keeps the whole source count within 140 characters", (_name, summary, text) => {
    const announcement = turnAnnouncement({ ...base, result: { ...evidence, summary } });
    expect(announcement).toBe(text);
    expect(announcement.length).toBeLessThanOrEqual(140);
  });
  it.each([
    ["an evidence search that abstains", { ...base, result: { ...evidence, findings: [], abstained: true } }],
    ["an Organisation AI answer that abstains", { ...base, mode: "personal" as const, analytical_result: { ...analyticalResult, abstained: true } }],
    ["a completed run without an answer", base],
  ])("says there is no supported answer for %s", (_name, run) => {
    expect(turnAnnouncement(run)).toBe("No supported answer.");
  });
  it("names failed and stopped investigations without their error text", () => {
    expect(turnAnnouncement({ ...base, status: "failed", error: "Answer contains a reference that was not retrieved" })).toBe("Investigation failed.");
    expect(turnAnnouncement({ ...base, status: "cancelled" })).toBe("Investigation stopped.");
  });
  it("says nothing while a turn is still active", () => {
    expect(turnAnnouncement({ ...base, status: "queued" })).toBe("");
    expect(turnAnnouncement({ ...base, status: "running" })).toBe("");
  });
  it("never announces a hidden turn and announces the turn that finished", () => {
    // Given a conversation whose first turn is hidden and whose second is running.
    const notice = "This turn is no longer available.";
    const conversation = { id: "c1", title: "Transfers", created_at: "2026-10-11T11:00:00Z", updated_at: "2026-10-11T11:00:00Z" };
    const turn = (id: string, sequence: number, run: Run) => ({ id, sequence, selected_objects: [], related_objects: [], run });
    const first = trackTurns(null, conversationDetailSchema.parse({ conversation, last_sequence: 2,
      turns: [{ id: "t1", sequence: 1, hidden: true, notice }, turn("t2", 2, { ...base, status: "running" })] }));
    expect(first.finished).toBeUndefined();
    // When the running turn completes and a newer turn arrives already hidden.
    const second = trackTurns(first.seen, conversationDetailSchema.parse({ conversation, last_sequence: 3,
      turns: [{ id: "t1", sequence: 1, hidden: true, notice }, turn("t2", 2, { ...base, result: single("Done.") }),
        { id: "t3", sequence: 3, hidden: true, notice }] }));
    // Then only the finished chat turn is announced; the hidden ones never are.
    expect(second.finished?.id).toBe("t2");
    const third = trackTurns(second.seen, conversationDetailSchema.parse({ conversation, last_sequence: 3,
      turns: [{ id: "t1", sequence: 1, hidden: true, notice }, { id: "t2", sequence: 2, hidden: true, notice },
        { id: "t3", sequence: 3, hidden: true, notice }] }));
    expect(third.finished).toBeUndefined();
  });
  it("renders one polite, atomic status region that starts empty", () => {
    expect(renderToStaticMarkup(<TurnAnnouncer detail={null} onFinish={() => {}} />))
      .toBe('<p class="sr-only" role="status" aria-live="polite" aria-atomic="true"></p>');
  });
});

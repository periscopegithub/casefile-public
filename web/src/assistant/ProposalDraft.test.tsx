import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { chatRunProps, chatTurn, withSession } from "./analyticalTestFixtures";
import { ChatRun } from "./ChatRun";
import { AnswerConversation, useDraftOrigin } from "./registry";
import { runSchema } from "./runContracts";

const run = runSchema.parse({ id: "r", question: "Find shipment sources", mode: "evidence_search",
  status: "completed", created_at: "now", steps: [], error: null, model: "", attempts: 0,
  result: { summary: "Search excerpts", findings: [{ kind: "source_assertion", statement: "Recorded shipment",
    citations: [{ evidence_id: "E1", quote: "Recorded shipment", locator: "line 1" }] }],
  alternatives: [], gaps: [], next_steps: [], abstained: false } });
const render = (status: typeof run.status) => renderToStaticMarkup(withSession(<ChatRun {...chatRunProps(chatTurn({ ...run, status }))} />));

describe("source-backed human drafts", () => {
  it("offers a draft on completed no-AI findings", () => {
    // Given a completed deterministic result, when rendered, then drafting is available.
    expect(render("completed")).toContain("Draft task from these sources");
  });
  it.each(["failed", "cancelled", "running"] as const)("withholds drafts for %s runs", status => {
    // Given an incomplete run with a result, when rendered, then no draft is offered.
    expect(render(status)).not.toContain("Draft task from these sources");
  });
  it("names the conversation and turn an answer's draft came from, and none outside a conversation", () => {
    // Given one turn inside a conversation and the same turn outside one, when the origin is read, then only the first has one.
    const origins: unknown[] = [];
    function Probe({ turn }: { readonly turn?: Parameters<typeof useDraftOrigin>[0] }) {
      origins.push(useDraftOrigin(turn) ?? null);
      return null;
    }
    const turn = { id: "turn-9", sequence: 4 };
    renderToStaticMarkup(<AnswerConversation.Provider value="conversation-7"><Probe turn={turn} /><Probe /></AnswerConversation.Provider>);
    renderToStaticMarkup(<Probe turn={turn} />);
    expect(origins).toEqual([{ kind: "assistant", conversation_id: "conversation-7", turn_id: "turn-9", sequence: 4 }, null, null]);
  });
});

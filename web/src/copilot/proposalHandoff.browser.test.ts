import {expect as browserExpect} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import type {Bundle} from "../test/browserBuild";
import {
  analyticalAnswer, completedTurn, conversation, copilotBundle, evidenceRef, feedArticles, openCoPilot, pane,
} from "./copilotTestSupport";

let code: Bundle;
beforeAll(async () => { code = await copilotBundle(); }, 120000);

const QUOTE = "Tan Wei Ming was seen using +65 8777 8888";
const answer = analyticalAnswer([evidenceRef("ref-1", "JD-TEXT-t1", QUOTE, "line 1")]);
const minutesAgo = (minutes: number) => new Date(Date.now() - minutes * 60000).toISOString();
const answered = {conversation: conversation("c-answer", "Tan and the phone", minutesAgo(30)), last_sequence: 2, turns: [
  completedTurn({id: "t1", sequence: 1, question: "Who is Tan Wei Ming?"}),
  completedTurn({id: "t2", sequence: 2, question: "Which phone did Tan use?", analytical: answer}),
]};
const other = {conversation: conversation("c-other", "Lease follow-up", minutesAgo(1)), last_sequence: 1, turns: [
  completedTurn({id: "t9", sequence: 1, question: "When does the Geylang lease end?"}),
]};

describe("the co-pilot proposal handoff", () => {
  it("drafts a task from an answer's sources with the answer's origin and posts only on Submit", async () => {
    // Given cara reading an answer, turn 2, that cites the CNB surveillance log.
    const {browser, page, sent, proposalLog, errors} = await openCoPilot(code, "cara", "/", {conversations: [answered]});
    try {
      const turn = feedArticles(page).nth(1);
      await browserExpect(turn).toContainText("Which phone did Tan use?");
      // When she drafts a task from its sources.
      await turn.getByRole("button", {name: "Draft task from these sources", exact: true}).click();
      // Then the dialog names the answer and the cited source, with an empty title.
      const dialog = page.getByRole("dialog", {name: "Propose a change"});
      await browserExpect(dialog).toBeVisible();
      await browserExpect(dialog.getByText("From assistant answer · Turn 2", {exact: true})).toBeVisible();
      await browserExpect(dialog).toContainText("Surveillance log 12");
      const title = dialog.getByLabel("Title", {exact: true});
      await browserExpect(title).toHaveValue("");
      // And nothing is posted before Submit.
      await page.waitForTimeout(500);
      expect(sent.filter(item => item.path === "/api/proposals")).toEqual([]);
      // When she names the task and submits it.
      await title.fill("Check the cited source");
      await dialog.getByRole("button", {name: "Submit for approval", exact: true}).click();
      // Then exactly one proposal is posted, with her title and the answer's origin.
      await browserExpect.poll(() => proposalLog.proposals.length, {timeout: 10000}).toBe(1);
      const body = proposalLog.proposals[0] as {readonly title: string; readonly origin: unknown};
      expect(body.title).toBe("Check the cited source");
      expect(body.origin).toEqual({kind: "assistant", conversation_id: "c-answer", turn_id: "t2"});
      await page.waitForTimeout(500);
      expect(proposalLog.proposals).toHaveLength(1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("reopens the answer's conversation from the Conversations overlay", async () => {
    // Given cara with another, more recent conversation open.
    const {browser, page, errors} = await openCoPilot(code, "cara", "/", {conversations: [other, answered]});
    try {
      await browserExpect(pane(page).getByText("When does the Geylang lease end?")).toBeVisible();
      // When she opens the answer's conversation from the overlay.
      await pane(page).getByRole("button", {name: "Conversations", exact: true}).click();
      await pane(page).getByRole("button", {name: "Open conversation Tan and the phone", exact: true}).click();
      // Then the answer's turn shows again.
      await browserExpect(feedArticles(page).nth(1)).toContainText("Which phone did Tan use?");
      await browserExpect(feedArticles(page).nth(1).getByRole("button", {name: "Draft task from these sources"}))
        .toBeVisible();
      await browserExpect(pane(page).getByText("When does the Geylang lease end?")).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);
});

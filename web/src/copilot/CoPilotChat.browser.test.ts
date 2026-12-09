import {expect as browserExpect} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import type {Bundle} from "../test/browserBuild";
import {
  HIDDEN_NOTICE, analyticalAnswer, askInPane, completedTurn, composer, conversation, copilotBundle, evidenceRef,
  feedArticles, hiddenTurn, openCoPilot,
} from "./copilotTestSupport";
import {navigateTo} from "../shell/shellTestSupport";

const OLD_CUE = new RegExp("Mark" + "ed");
const DATE_GROUP_NAMES = ["Today", "Yesterday", "This week", "This month", "Older"];

let code: Bundle;
beforeAll(async () => { code = await copilotBundle(); }, 120000);

const daysAgo = (days: number, hour = 12) => {
  const now = new Date();
  return new Date(now.getFullYear(), now.getMonth(), now.getDate() - days, hour, 0).toISOString();
};
const detail = (id: string, title: string, updatedAt: string, turns: Parameters<typeof completedTurn>[0][] = []) => ({
  conversation: conversation(id, title, updatedAt),
  turns: turns.map(completedTurn),
  last_sequence: turns.length,
});

describe("the co-pilot pane", () => {
  it("shows the co-pilot header with the view badge, New conversation, Conversations and Collapse", async () => {
    // Given cara signed in on the dashboard.
    const {browser, page, pane, errors} = await openCoPilot(code, "cara", "/");
    try {
      // Then the pane header names the co-pilot and the dashboard view.
      await browserExpect(pane.getByRole("heading", {level: 2, name: "Co-pilot", exact: true})).toBeVisible();
      await browserExpect(page.locator('[aria-label^="Co-pilot context: "]')).toHaveText("Dashboard", {timeout: 5000});
      // And it offers a new conversation, the conversation list and collapsing the pane.
      await browserExpect(pane.getByRole("button", {name: "New conversation", exact: true})).toBeVisible();
      await browserExpect(pane.getByRole("button", {name: "Conversations", exact: true})).toBeVisible();
      await browserExpect(pane.getByRole("button", {name: "Collapse co-pilot", exact: true})).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("groups the Conversations overlay by date and searches it", async () => {
    // Given five conversations last updated today, yesterday, 3, 20 and 60 days ago.
    const conversations = [
      detail("c-today", "Manifest check", new Date(Date.now() - 60000).toISOString()),
      detail("c-yesterday", "Lease follow-up", daysAgo(1)),
      detail("c-week", "Phone records", daysAgo(3)),
      detail("c-month", "Vessel owners", daysAgo(20)),
      detail("c-older", "Old lead", daysAgo(60)),
    ];
    const {browser, page, pane, backend, errors} = await openCoPilot(code, "cara", "/", {conversations,
      search: (q, rows) => q === "manifest" ? [{conversation: rows[0] ?? conversations[0]!.conversation,
        snippet: "Was the manifest signed by the master?", matched_field: "question", turn_id: "t1", status: "completed"}] : []});
    try {
      // When she opens the Conversations overlay.
      const open = pane.getByRole("button", {name: "Conversations", exact: true});
      await open.click();
      const overlay = pane.locator("#copilot-conversations");
      await browserExpect(overlay.getByRole("heading", {level: 3, name: "Conversations", exact: true})).toBeVisible();
      // Then the conversations are grouped under the five date headings in order.
      await browserExpect(overlay.getByRole("heading", {level: 4})).toHaveText(DATE_GROUP_NAMES);
      for (const item of conversations) {
        await browserExpect(overlay.getByRole("button", {name: `Open conversation ${item.conversation.title}`, exact: true}))
          .toBeVisible();
      }
      // When she types a search.
      const search = overlay.getByRole("searchbox", {name: "Search conversations"})
        .or(overlay.getByRole("textbox", {name: "Search conversations"}));
      await search.pressSequentially("manifes", {delay: 40});
      const lastKey = Date.now();
      await search.press("t");
      // Then one search is sent for the whole word at least 250 ms after the last key.
      await browserExpect.poll(() => backend.searches, {timeout: 5000}).toEqual(["manifest"]);
      expect((backend.searchReads[0]?.at ?? 0) - lastKey).toBeGreaterThanOrEqual(250);
      // And the matching row shows the snippet of the matched question.
      await browserExpect(overlay.getByText("Was the manifest signed by the master?")).toBeVisible();
      await page.waitForTimeout(400);
      expect(backend.searches).toEqual(["manifest"]);
      // When she presses Escape.
      await page.keyboard.press("Escape");
      // Then the overlay closes and focus returns to the Conversations button.
      await browserExpect(overlay.getByRole("heading", {level: 3, name: "Conversations"})).toHaveCount(0);
      await browserExpect(open).toBeFocused();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("opens the overlay with its search focused from the rail", async () => {
    // Given cara with the co-pilot pane collapsed.
    const {browser, page, pane, errors} = await openCoPilot(code, "cara", "/");
    try {
      await pane.getByRole("button", {name: "Collapse co-pilot", exact: true}).click();
      await browserExpect(pane).toBeHidden();
      // When she clicks Search conversations on the rail.
      await page.getByRole("button", {name: "Search conversations", exact: true}).click();
      // Then the pane opens with the Conversations overlay and its search input focused.
      await browserExpect(pane).toBeVisible();
      const overlay = pane.locator("#copilot-conversations");
      await browserExpect(overlay.getByRole("heading", {level: 3, name: "Conversations", exact: true})).toBeVisible();
      await browserExpect(overlay.getByLabel("Search conversations")).toBeFocused();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("sends the current view with each turn and polls every 3 seconds", async () => {
    // Given cara on the dashboard with no conversation and an answer that completes on the fourth read.
    const {browser, page, pane, backend, errors} = await openCoPilot(code, "cara", "/", {completeAfterReads: 4});
    try {
      await browserExpect.poll(() => backend.suggestionBodies.length, {timeout: 10000}).toBeGreaterThan(0);
      const registered = backend.suggestionBodies.at(-1)?.body.view;
      // When she asks a question.
      await askInPane(page, "What changed today?");
      // Then a conversation is created with the question as its title.
      await browserExpect.poll(() => backend.created, {timeout: 5000}).toEqual([{title: "What changed today?"}]);
      // And the turn carries exactly the SendTurn keys, with the view the page registered.
      await browserExpect.poll(() => backend.turnBodies.length, {timeout: 5000}).toBe(1);
      const body = backend.turnBodies[0] as Record<string, unknown>;
      expect(Object.keys(body).sort()).toEqual(["analytical_context", "mode", "question", "request_id", "selected_ids", "view"]);
      expect(body["question"]).toBe("What changed today?");
      expect(body["analytical_context"]).toBeNull();
      expect(body["selected_ids"]).toEqual([]);
      const view = body["view"] as {readonly view: string; readonly route: string};
      expect(view.view).toBe("dashboard");
      expect(view.route).toBe("/");
      expect(view).toEqual(registered);
      // And the queued turn is read again every 3 seconds until it completes on the fourth read.
      const posted = backend.turnPosts[0]?.at ?? 0, id = backend.turnPosts[0]?.id ?? "";
      const reads = () => backend.detailReads.filter(read => read.id === id && read.at >= posted).map(read => read.at);
      await browserExpect.poll(() => reads().length, {timeout: 15000}).toBeGreaterThanOrEqual(4);
      const [, second = 0, third = 0, fourth = 0] = reads();
      for (const gap of [third - second, fourth - third]) {
        expect(gap).toBeGreaterThanOrEqual(2500);
        expect(gap).toBeLessThanOrEqual(4500);
      }
      await browserExpect(pane.getByText("Tan Wei Ming used the phone that Somchai Rattanakorn also used.")).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("sends the screen just opened when a question follows a move before its view settles", async () => {
    // Given cara on the dashboard, with its view settled and a question typed.
    const {browser, page, backend, errors} = await openCoPilot(code, "cara", "/", {overrides: path =>
      path === "/api/review/queue" ? {json: {tab: "awaiting", items: [], next_offset: null}} : undefined});
    try {
      await browserExpect.poll(() => backend.suggestionBodies.length, {timeout: 10000}).toBeGreaterThan(0);
      await composer(page).fill("What is waiting for review?");
      // When she opens the review queue and sends at once, before the new view settles.
      await navigateTo(page, "/review");
      await composer(page).press("Enter");
      // Then the turn names the review queue, not the dashboard she left.
      await browserExpect.poll(() => backend.turnBodies.length, {timeout: 10000}).toBe(1);
      const view = (backend.turnBodies[0] as {readonly view: {readonly view: string; readonly route: string}}).view;
      expect(view.route).toBe("/review");
      expect(view.view).not.toBe("dashboard");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("sends the screen just opened when a question follows a move before React renders it", async () => {
    // Given cara on the dashboard, with its view settled and a question typed.
    const {browser, page, backend, errors} = await openCoPilot(code, "cara", "/", {overrides: path =>
      path === "/api/review/queue" ? {json: {tab: "awaiting", items: [], next_offset: null}} : undefined});
    try {
      await browserExpect.poll(() => backend.suggestionBodies.length, {timeout: 10000}).toBeGreaterThan(0);
      await composer(page).fill("What is waiting for review?");
      // When she opens the review queue and presses Enter in the same task, before React renders the move.
      await composer(page).evaluate(input => {
        window.history.pushState(null, "", "/review");
        window.dispatchEvent(new PopStateEvent("popstate"));
        input.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true}));
      });
      // Then the turn names the review queue, not the dashboard she left.
      await browserExpect.poll(() => backend.turnBodies.length, {timeout: 10000}).toBe(1);
      const view = (backend.turnBodies[0] as {readonly view: {readonly view: string; readonly route: string}}).view;
      expect(view.route).toBe("/review");
      expect(view.view).not.toBe("dashboard");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("starts a new conversation without creating one until the first question", async () => {
    // Given cara with an existing conversation open.
    const {browser, page, pane, backend, errors} = await openCoPilot(code, "cara", "/", {conversations: [
      detail("c1", "Manifest check", daysAgo(0, 9), [{id: "t1", sequence: 1, question: "Who signed the manifest?"}])]});
    try {
      await browserExpect(pane.getByText("Who signed the manifest?")).toBeVisible();
      // When she starts a new conversation.
      await pane.getByRole("button", {name: "New conversation", exact: true}).click();
      // Then the transcript is empty and nothing is created.
      await browserExpect(pane.getByText("Who signed the manifest?")).toHaveCount(0);
      await browserExpect(pane.getByRole("heading", {name: "Ask about what you see"})).toBeVisible();
      await page.waitForTimeout(500);
      expect(backend.created).toEqual([]);
      // When she asks her first question.
      await askInPane(page, "Which vessel carried the cargo?");
      // Then exactly one conversation is created for it.
      await browserExpect.poll(() => backend.created, {timeout: 5000}).toEqual([{title: "Which vessel carried the cargo?"}]);
      await browserExpect.poll(() => backend.turnBodies.length, {timeout: 5000}).toBe(1);
      expect(backend.turnPosts[0]?.id).toBe("c-new-1");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("shows a hidden turn as its notice with no controls", async () => {
    // Given a conversation whose second turn is hidden by access rules.
    const conversations = [{conversation: conversation("c1", "Phone records", daysAgo(0, 9)), last_sequence: 3, turns: [
      completedTurn({id: "t1", sequence: 1, question: "Which phones did Tan use?"}),
      hiddenTurn("t2", 2),
      completedTurn({id: "t3", sequence: 3, question: "Who else used them?"}),
    ]}];
    const {browser, pane, errors} = await openCoPilot(code, "cara", "/", {conversations});
    try {
      // Then the feed holds three turns in order.
      const articles = feedArticles(pane.page());
      await browserExpect(articles).toHaveCount(3);
      // And the hidden turn shows only its notice, with no question, answer or controls.
      await browserExpect(articles.nth(1)).toHaveText(HIDDEN_NOTICE);
      await browserExpect(articles.nth(1).getByRole("button")).toHaveCount(0);
      await browserExpect(articles.nth(0)).toContainText("Which phones did Tan use?");
      await browserExpect(articles.nth(2)).toContainText("Who else used them?");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("shows where each turn was asked from", async () => {
    // Given turns asked from the graph with 12 entities, with 1 entity, and one with no recorded view.
    const {browser, page, errors} = await openCoPilot(code, "cara", "/", {conversations: [
      detail("c1", "Graph questions", daysAgo(0, 9), [
        {id: "t1", sequence: 1, question: "What links these people?", askedFrom: {view: "graph", title: "Graph", object_count: 12}},
        {id: "t2", sequence: 2, question: "Who is this?", askedFrom: {view: "graph", title: "Graph", object_count: 1}},
        {id: "t3", sequence: 3, question: "Anything else?"},
      ])]});
    try {
      const articles = feedArticles(page);
      await browserExpect(articles).toHaveCount(3);
      // Then each turn names the view and its entity count, and a turn without a view names none.
      await browserExpect(articles.nth(0)).toContainText("Asked from: Graph · 12 entities");
      await browserExpect(articles.nth(1)).toContainText("Asked from: Graph · 1 entity");
      await browserExpect(articles.nth(1)).not.toContainText("1 entities");
      await browserExpect(articles.nth(2)).not.toContainText("Asked from");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("lists the sources an answer used and labels each citation with its source", async () => {
    // Given two answers: one citing E1, the latest citing E1 (SPF), E2 (ICA) and E3, whose source cannot be read.
    const first = analyticalAnswer([evidenceRef("ref-a", "E1", "Tan Wei Ming was seen at the port.", "line 2")]);
    const latest = analyticalAnswer([
      evidenceRef("ref-1", "E1", "Tan Wei Ming was seen using +65 8777 8888.", "line 4"),
      evidenceRef("ref-2", "E2", "Somchai Rattanakorn entered at Woodlands.", "line 7"),
      evidenceRef("ref-3", "E3", "A third passage.", "line 9"),
    ]);
    const {browser, page, pane, backend, errors} = await openCoPilot(code, "cara", "/", {
      sourceLabels: {E1: "SPF", E2: "ICA", E3: null},
      conversations: [detail("c1", "Tan and Somchai", daysAgo(0, 9), [
        {id: "t1", sequence: 1, question: "Where was Tan seen?", analytical: first},
        {id: "t2", sequence: 2, question: "What links these two?", analytical: latest},
      ])]});
    try {
      const articles = feedArticles(page);
      await browserExpect(articles).toHaveCount(2);
      const answer = articles.nth(1);
      // Then the latest answer lists the readable sources once, in first-citation order.
      await browserExpect(answer.getByText("Sources used: SPF, ICA", {exact: true})).toBeVisible();
      await browserExpect(articles.nth(0).getByText("Sources used: SPF", {exact: true})).toBeVisible();
      // And each citation marker shows and carries its source label.
      const marker = (number: number) => answer.getByRole("button", {name: new RegExp(`^Reference ${number} `)}).first();
      await browserExpect(marker(1)).toHaveAttribute("data-source", "SPF");
      await browserExpect(marker(1)).toContainText("[1]");
      await browserExpect(marker(1)).toContainText("SPF");
      await browserExpect(marker(2)).toHaveAttribute("data-source", "ICA");
      await browserExpect(marker(2)).toContainText("ICA");
      // And the citation whose source cannot be read carries no label.
      await browserExpect(marker(3)).toContainText("[3]");
      expect(await marker(3).getAttribute("data-source")).toBeNull();
      // And no old cue appears in the pane.
      expect(await pane.innerText()).not.toMatch(OLD_CUE);
      // And E1 is read once although two answers cite it and the conversation is polled again.
      const reads = backend.detailReads.length;
      await browserExpect.poll(() => backend.detailReads.length, {timeout: 8000}).toBeGreaterThan(reads);
      await page.waitForTimeout(300);
      expect(backend.sourceReads.filter(id => id === "E1")).toEqual(["E1"]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);
});

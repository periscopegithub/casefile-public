import {expect as browserExpect, type Locator, type Page, type Request} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {completedTurn, composer, conversation, copilotBundle, openCoPilot} from "../copilot/copilotTestSupport";
import type {CopilotBackend} from "../copilot/copilotTestSupport";
import type {Bundle, Reply} from "../test/browserBuild";
import {turnRequestSchema, type ChatTurn, type Conversation, type ConversationDetail} from "./chatContracts";

type Run = ChatTurn["run"];

let code: Bundle;
beforeAll(async () => { code = await copilotBundle(); }, 120000);

const ledger: Conversation = conversation("c1", "Ledger review", "2026-11-25T09:00:00Z");
const archive: Conversation = conversation("c2", "Archived review", "2026-11-24T09:00:00Z");
const ana = {id: "person-ana", name: "Ana Astor"}, aster = {id: "org-aster", name: "Aster Holdings"};
const pinned = {runs: [{summary_id: "balances", run_id: "published-aster"}]};
const answered: NonNullable<Run["result"]> = {summary: "The March ledger lists two transfers to Harbor Freight.", abstained: false,
  findings: [{statement: "Two transfers reached Harbor Freight in March.", kind: "source_assertion", citations: [
    {evidence_id: "E1", locator: "Ledger line 4", quote: "Transfer to Harbor Freight 4,000"}]}], alternatives: [], gaps: [], next_steps: []};
const inProgress = "An investigation is in progress. Wait for it to finish or cancel it before sending another question.";
const limitReached = "100-turn limit reached. Start a new conversation to continue.";
const aiWaiting = "Organisation AI · Waiting for test. Evidence search works now.";

type RunFields = Pick<Run, "mode" | "status"> & Partial<Run>;
function chatTurn(sequence: number, run: RunFields, turn: Partial<Omit<ChatTurn, "run">> = {}): ChatTurn {
  const base = completedTurn({id: `t${sequence}`, sequence, question: run.question ?? `Question ${sequence}: which transfers lack an invoice?`,
    mode: run.mode === "personal" ? "personal" : "evidence_search", status: run.status});
  return {...base, ...turn, run: {...base.run, id: `t${sequence}`, result: null, analytical_result: null, ...run}};
}
const searchTurn = chatTurn(1, {mode: "evidence_search", status: "completed", question: "Which transfers lack an invoice?", result: answered},
  {selected_objects: [ana]});
const askTurn = chatTurn(2, {mode: "personal", status: "completed", question: "Compare the two Aster balance runs.", analytical_context: pinned,
  analytical_result: null}, {selected_objects: [aster]});
const failedTurn = chatTurn(3, {mode: "evidence_search", status: "failed", error: "The worker stopped."});
const stoppedTurn = chatTurn(4, {mode: "personal", status: "cancelled", analytical_context: {runs: []},
  error: "Stopped: the AI administrator changed the model. Ask again; no automatic retry."}, {failure_code: "admin_stopped"});
const cancelledTurn = chatTurn(5, {mode: "evidence_search", status: "cancelled"});
const finished = [searchTurn, askTurn, failedTurn, stoppedTurn, cancelledTurn];

async function capture(page: Page, name: string) {
  const directory: unknown = import.meta.env.ASSISTANT_REVIEW_CAPTURE_DIR;
  if (typeof directory === "string" && directory) await page.screenshot({path: `${directory}/${name}.png`});
}

const TURNS = /^\/api\/conversations\/[^/]+\/turns$/;

function created(backend: () => CopilotBackend | null) {
  return (body: any, queued: ChatTurn): ChatTurn => {
    const sent = turnRequestSchema.parse(body);
    const from = backend()?.details.get(ledger.id)?.turns.find(item => item.id === sent.source_turn_id);
    return chatTurn(queued.sequence, {mode: sent.mode, status: "completed", question: sent.question,
      result: sent.mode === "personal" ? null : answered,
      analytical_context: sent.mode === "personal" ? sent.analytical_context ?? {runs: []} : null},
    {selected_objects: [ana, aster].filter(object => sent.selected_ids.includes(object.id)),
      source: sent.source_turn_id && sent.source_relation
        ? {relation: sent.source_relation, turn_id: sent.source_turn_id, sequence: from?.sequence ?? null} : null});
  };
}

type Options = {readonly ready?: boolean; readonly lastSequence?: number};

async function mount(turns: readonly ChatTurn[], {ready = true, lastSequence}: Options = {}) {
  const state = {fail: false};
  const posts: unknown[] = [];
  let backend: CopilotBackend | null = null;
  const overrides = (path: string, request: Request): Reply | undefined => {
    if (request.method() !== "POST" || !TURNS.test(path)) return undefined;
    posts.push(request.postDataJSON());
    return state.fail ? {status: 503, json: {detail: "Submission unavailable"}} : undefined;
  };
  const details: ConversationDetail[] = [
    {conversation: ledger, turns: [...turns], last_sequence: Math.max(lastSequence ?? 0, ...turns.map(turn => turn.sequence), 0)},
    {conversation: archive, turns: [], last_sequence: 0}];
  const opened = await openCoPilot(code, "cara", "/", {status: ready ? "ready" : "not_ready", conversations: details,
    sourceLabels: {E1: null}, answer: created(() => backend), overrides});
  backend = opened.backend;
  const {page, pane} = opened;
  const feed = pane.getByRole("feed", {name: "Conversation turns"});
  await browserExpect(feed.locator(":scope > article")).toHaveCount(turns.length, {timeout: 10000});
  await browserExpect(pane.getByRole("button", {name: `Organisation AI · ${ready ? "Ready" : "Waiting for test"}`, exact: true}))
    .toBeVisible({timeout: 15000});
  // Sends carry the settled view, so wait until the pane has asked for this view's suggestions.
  await browserExpect.poll(() => opened.backend.suggestionBodies.length, {timeout: 10000}).toBeGreaterThan(0);
  const article = (sequence: number) => feed.getByRole("article", {name: `Turn ${sequence}`, exact: true});
  const box = composer(page);
  const reads = () => opened.backend.detailReads.filter(read => read.id === ledger.id).length;
  return {
    ...opened, feed, state, posts, article, composer: box,
    // Enter does nothing until the previous send has settled, so wait for Send as a person would.
    async enter() {
      await browserExpect(pane.getByRole("button", {name: "Send question", exact: true})).toBeEnabled();
      await box.press("Enter");
    },
    form: pane.locator("form.chat-composer"),
    mode: (name: "Search evidence" | "Ask AI") => pane.getByRole("button", {name, exact: true}),
    edit: (sequence: number) => article(sequence).getByRole("button", {name: "Edit question", exact: true}),
    rerun: (sequence: number) => article(sequence).getByRole("button", {name: "Run again", exact: true}),
    controls: (sequence: number) => article(sequence).getByRole("button", {name: /^(Edit question|Run again|Cancel investigation)$/}),
    chip: (name: string) => pane.getByRole("button", {name: `Remove context: ${name}`, exact: true}),
    bar: pane.locator("form.chat-composer > :first-child"),
    ids: () => posts.map(post => turnRequestSchema.parse(post).request_id),
    async store(next: readonly ChatTurn[]) {
      const stored = opened.backend.details.get(ledger.id);
      if (stored) stored.turns = structuredClone([...next]);
      const before = reads();
      await browserExpect.poll(reads, {timeout: 6000}).toBeGreaterThan(before);
    },
    async switchTo(title: string) {
      await pane.getByRole("button", {name: "Conversations", exact: true}).click();
      await pane.getByRole("button", {name: `Open conversation ${title}`, exact: true}).click();
      await browserExpect(pane.getByRole("heading", {level: 3, name: title, exact: true})).toBeVisible();
    },
    close: async () => { await opened.browser.close(); expect(opened.errors).toEqual([]); },
  };
}
type View = Awaited<ReturnType<typeof mount>>;
const show = (target: Locator) => target.evaluate(element => element.scrollIntoView({block: "start"}));
const uuid = expect.stringMatching(/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/);
const dashboard = expect.objectContaining({view: "dashboard", route: "/"});
const ANNOUNCER = 'p[role="status"][aria-live="polite"][aria-atomic="true"]';

async function expectAvailable(view: View, sequence: number, enabled: boolean, description = "") {
  for (const button of [view.edit(sequence), view.rerun(sequence)]) {
    if (enabled) await browserExpect(button, `turn ${sequence}`).toBeEnabled();
    else await browserExpect(button, `turn ${sequence}`).toBeDisabled();
    await browserExpect(button, `turn ${sequence}`).toHaveAccessibleDescription(description);
  }
}

describe.sequential("Edit question and Run again", () => {
  it("offers both, in place of Resend question, on every finished turn, including one the AI administrator stopped", async () => {
    // Given five finished turns, one of them stopped by the AI administrator.
    const view = await mount(finished);
    try {
      const {pane} = view;
      // Then each offers Edit question and Run again, enabled, and none offers Resend question.
      for (const turn of finished) {
        await browserExpect(view.controls(turn.sequence), `turn ${turn.sequence}`).toHaveText(["Edit question", "Run again"]);
        await expectAvailable(view, turn.sequence, true);
      }
      await browserExpect(pane.getByRole("button", {name: "Resend question"})).toHaveCount(0);
      await browserExpect(view.article(4).locator(".assistant-failure")).toContainText("Your AI administrator changed Organisation AI while this ran.");
      // When the stopped turn is run again.
      await view.rerun(4).click();
      // Then its exact question and context are posted as a rerun, with the current view.
      await browserExpect.poll(() => view.posts.length).toBe(1);
      expect(view.posts[0]).toEqual({question: stoppedTurn.run.question, mode: "personal", selected_ids: [], analytical_context: {runs: []},
        source_turn_id: "t4", source_relation: "regenerate", request_id: uuid, view: dashboard});
    } finally { await view.close(); }
  }, 60000);

  it("hides both while a turn runs, keeps its cancel, and disables the rest with the in-progress line until it finishes", async () => {
    // Given an answered turn and a running one.
    const running = chatTurn(2, {mode: "evidence_search", status: "running"});
    const view = await mount([searchTurn, running]);
    try {
      const {pane} = view;
      // Then the running turn offers only its cancel, and the answered one is disabled with the in-progress line.
      await browserExpect(view.controls(2)).toHaveText(["Cancel investigation"]);
      await browserExpect(view.article(2).getByRole("button", {name: "Cancel investigation", exact: true})).toBeEnabled();
      await browserExpect(pane.getByText(inProgress, {exact: true})).toBeVisible();
      await expectAvailable(view, 1, false, inProgress);
      // When the running turn finishes.
      await view.store([searchTurn, {...running, run: {...running.run, status: "completed", result: answered}}]);
      // Then both turns offer Edit question and Run again, and nothing was posted.
      await browserExpect(view.controls(2)).toHaveText(["Edit question", "Run again"]);
      for (const sequence of [1, 2]) await expectAvailable(view, sequence, true);
      expect(view.posts).toEqual([]);
    } finally { await view.close(); }
  }, 60000);

  it("disables them on Ask AI turns while Ask AI is not ready, described by the Ask AI reason line, and leaves evidence turns enabled", async () => {
    // Given Organisation AI waiting for its test.
    const view = await mount(finished, {ready: false});
    try {
      // Then the Ask AI turns are disabled with the reason line, and the evidence turns stay enabled.
      await browserExpect(view.pane.getByText(aiWaiting, {exact: true})).toBeVisible();
      for (const sequence of [2, 4]) await expectAvailable(view, sequence, false, aiWaiting);
      for (const sequence of [1, 3, 5]) await expectAvailable(view, sequence, true);
      // And a click on a disabled one does nothing.
      await view.edit(2).dispatchEvent("click");
      await view.rerun(2).dispatchEvent("click");
      await browserExpect(view.composer).toHaveValue("");
      expect(view.posts).toEqual([]);
    } finally { await view.close(); }
  }, 60000);

  it("disables them at the 100-turn limit, counting hidden turns, described by the limit line", async () => {
    // Given two readable turns of a conversation whose last sequence is 100.
    const view = await mount([searchTurn, askTurn], {lastSequence: 100});
    try {
      // Then both are disabled with the limit line, and a click posts nothing.
      await browserExpect(view.pane.getByText(limitReached, {exact: true})).toBeVisible();
      for (const sequence of [1, 2]) await expectAvailable(view, sequence, false, limitReached);
      await view.rerun(1).dispatchEvent("click");
      expect(view.posts).toEqual([]);
    } finally { await view.close(); }
  }, 60000);

  it("Edit question restores the question, mode, chips and pinned runs, focuses the box, and sends only on Enter with the edit source", async () => {
    // Given the finished turns, with turn 1's Ana Astor attached by editing it first and an unrelated draft.
    const view = await mount(finished);
    try {
      const {page, pane, composer: box, mode, form, bar} = view;
      await view.edit(1).click();
      await browserExpect(view.chip("Ana Astor")).toBeVisible();
      await box.fill("An unrelated draft");
      // When turn 2 is edited.
      await view.edit(2).click();
      // Then its question, mode and chip replace the composer's, with the box focused and an editing bar.
      await browserExpect(box).toHaveValue(askTurn.run.question);
      await browserExpect(box).toBeFocused();
      await browserExpect(mode("Ask AI")).toHaveAttribute("aria-pressed", "true");
      await browserExpect(view.chip("Aster Holdings")).toBeVisible();
      await browserExpect(view.chip("Ana Astor")).toHaveCount(0);
      await browserExpect(bar).toHaveText(/^Editing turn 2 ·\s*Cancel$/);
      await browserExpect(bar.getByRole("button", {name: "Cancel editing", exact: true})).toBeEnabled();
      expect(await bar.evaluate(element => [element.getAttribute("role"), element.closest("[aria-live], [role=status], [role=alert]")])).toEqual([null, null]);
      await browserExpect(pane.locator('[aria-live]:not([aria-live="off"])')).toHaveCount(0);
      await browserExpect(page.locator(ANNOUNCER)).toHaveCount(1);
      expect(await form.evaluate(element => element.firstElementChild?.nextElementSibling?.querySelector("[role=group]")?.getAttribute("aria-label")))
        .toBe("Investigation mode");
      expect(view.posts).toEqual([]);
      await capture(page, "editing-bar");
      // When the question is changed and Enter is pressed.
      await box.press("End");
      await box.pressSequentially(" in 2024");
      await view.enter();
      // Then the edited question is posted with turn 2's context and pinned runs as an edit of turn 2.
      await browserExpect.poll(() => view.posts.length).toBe(1);
      expect(view.posts[0]).toEqual({question: `${askTurn.run.question} in 2024`, mode: "personal", selected_ids: ["org-aster"], analytical_context: pinned,
        source_turn_id: "t2", source_relation: "edit", request_id: uuid, view: dashboard});
      // And the new turn shows its source, with the bar gone and the box empty.
      await browserExpect(view.article(6)).toBeVisible();
      await browserExpect(pane.getByText("Editing turn 2", {exact: true})).toHaveCount(0);
      await browserExpect(box).toHaveValue("");
      await browserExpect(view.article(6).locator(".chat-question")).toContainText("Edited from turn 2");
    } finally { await view.close(); }
  }, 60000);

  it("Cancel clears the bar and the source and returns focus to the box; switching conversations clears an edit too", async () => {
    // Given turn 3 being edited and a send that fails.
    const view = await mount(finished);
    try {
      const {pane, composer: box, state, bar} = view;
      await view.edit(3).click();
      await browserExpect(bar).toHaveText(/^Editing turn 3 ·\s*Cancel$/);
      state.fail = true;
      await view.enter();
      // Then the error shows and the edit stays.
      await browserExpect(pane.getByRole("alert")).toHaveText("Submission unavailable");
      await browserExpect(bar).toHaveText(/^Editing turn 3 ·\s*Cancel$/);
      state.fail = false;
      // When the edit is cancelled and the question sent.
      await bar.getByRole("button", {name: "Cancel editing", exact: true}).click();
      await browserExpect(pane.getByText("Editing turn 3", {exact: true})).toHaveCount(0);
      await browserExpect(box).toBeFocused();
      await browserExpect(box).toHaveValue(failedTurn.run.question);
      await view.enter();
      // Then it is posted as a new question with no source and a new request ID.
      await browserExpect.poll(() => view.posts.length).toBe(2);
      expect(view.posts[0]).toMatchObject({source_turn_id: "t3", source_relation: "edit"});
      expect(view.posts[1]).toEqual({question: failedTurn.run.question, mode: "evidence_search", selected_ids: [], analytical_context: null,
        request_id: uuid, view: dashboard});
      const [failed, plain] = view.ids();
      expect(plain).not.toBe(failed);
      // When turn 1 is edited and another conversation is opened, and then this one again.
      await view.edit(1).click();
      await browserExpect(bar).toHaveText(/^Editing turn 1 ·\s*Cancel$/);
      await browserExpect(view.chip("Ana Astor")).toBeVisible();
      await view.switchTo(archive.title);
      // Then the edit and the box are cleared and nothing more is posted.
      await browserExpect(pane.getByText("Editing turn 1", {exact: true})).toHaveCount(0);
      await browserExpect(box).toHaveValue("");
      await view.switchTo(ledger.title);
      await browserExpect(pane.getByText(/^Editing turn/)).toHaveCount(0);
      expect(view.posts).toHaveLength(2);
    } finally { await view.close(); }
  }, 60000);

  it("retries an edited question with the same request ID and source only while nothing changed", async () => {
    // Given an edit of turn 1 whose send fails.
    const view = await mount(finished);
    try {
      const {pane, state} = view;
      await view.edit(1).click();
      state.fail = true;
      await view.enter();
      await browserExpect(pane.getByRole("alert")).toHaveText("Submission unavailable");
      // When it is sent again, then turn 3 is edited and sent twice, the second time successfully.
      await view.enter();
      await browserExpect.poll(() => view.posts.length).toBe(2);
      await view.edit(3).click();
      await view.enter();
      await browserExpect.poll(() => view.posts.length).toBe(3);
      state.fail = false;
      await view.enter();
      await browserExpect.poll(() => view.posts.length).toBe(4);
      // Then each retry reuses its request ID and source, and a changed edit gets a new one.
      const ids = view.ids();
      expect(ids[1]).toBe(ids[0]);
      expect(ids[2]).not.toBe(ids[0]);
      expect(ids[3]).toBe(ids[2]);
      expect(view.posts.map(post => turnRequestSchema.parse(post).source_turn_id)).toEqual(["t1", "t1", "t3", "t3"]);
      await browserExpect(pane.getByText("Editing turn 3", {exact: true})).toHaveCount(0);
    } finally { await view.close(); }
  }, 60000);

  it("Run again posts the exact question and context at once with a new request ID, leaving the composer as it was", async () => {
    // Given turn 1's Ana Astor attached to a separate draft whose send failed.
    const view = await mount(finished);
    try {
      const {page, pane, composer: box, mode, state, bar} = view;
      await view.edit(1).click();
      await bar.getByRole("button", {name: "Cancel editing", exact: true}).click();
      state.fail = true;
      await box.fill("Keep this separate draft");
      await view.enter();
      await browserExpect(pane.getByRole("alert")).toHaveText("Submission unavailable");
      state.fail = false;
      // When turn 2 is run again.
      await view.rerun(2).click();
      // Then its exact question, context and pinned runs are posted as a rerun with a new request ID.
      await browserExpect.poll(() => view.posts.length).toBe(2);
      expect(view.posts[1]).toEqual({question: askTurn.run.question, mode: "personal", selected_ids: ["org-aster"], analytical_context: pinned,
        source_turn_id: "t2", source_relation: "regenerate", request_id: uuid, view: dashboard});
      expect(view.ids()[1]).not.toBe(view.ids()[0]);
      // And the composer keeps its draft, chip and mode.
      await browserExpect(box).toHaveValue("Keep this separate draft");
      await browserExpect(view.chip("Ana Astor")).toBeVisible();
      await browserExpect(view.chip("Aster Holdings")).toHaveCount(0);
      await browserExpect(mode("Search evidence")).toHaveAttribute("aria-pressed", "true");
      await browserExpect(pane.getByText(/^Editing turn/)).toHaveCount(0);
      // And the new turn names its source.
      const rerun = view.article(6);
      await browserExpect(rerun.locator(".chat-question .chat-source")).toHaveText("Rerun of turn 2");
      await browserExpect(rerun.locator(".chat-question p").last()).toHaveText(askTurn.run.question);
      await show(rerun);
      await capture(page, "rerun-label");
    } finally { await view.close(); }
  }, 60000);

  it("retries a failed Run again with the same request ID, and a different turn or a later click gets a new one", async () => {
    // Given sends that fail.
    const view = await mount(finished);
    try {
      const {pane, state} = view;
      state.fail = true;
      // When turn 1, turn 3, then turn 1 twice are run again, then turn 1 succeeds, and is run once more.
      await view.rerun(1).click();
      await browserExpect(pane.getByRole("alert")).toHaveText("Submission unavailable");
      await view.rerun(3).click();
      await browserExpect.poll(() => view.posts.length).toBe(2);
      await view.rerun(1).click();
      await browserExpect.poll(() => view.posts.length).toBe(3);
      await view.rerun(1).click();
      await browserExpect.poll(() => view.posts.length).toBe(4);
      state.fail = false;
      await view.rerun(1).click();
      await browserExpect.poll(() => view.posts.length).toBe(5);
      await browserExpect(view.article(6)).toBeVisible();
      await view.rerun(1).click();
      await browserExpect.poll(() => view.posts.length).toBe(6);
      // Then a retry of the same turn reuses its request ID until it succeeds; anything else gets a new one.
      const ids = view.ids();
      expect(ids[1]).not.toBe(ids[0]);
      expect(ids[2]).not.toBe(ids[1]);
      expect(ids[3]).toBe(ids[2]);
      expect(ids[4]).toBe(ids[2]);
      expect(ids[5]).not.toBe(ids[4]);
      expect(view.posts.map(post => turnRequestSchema.parse(post).source_turn_id)).toEqual(["t1", "t3", "t1", "t1", "t1", "t1"]);
      expect(view.posts.every(post => turnRequestSchema.parse(post).source_relation === "regenerate")).toBe(true);
      await browserExpect(pane.getByRole("alert")).toHaveCount(0);
    } finally { await view.close(); }
  }, 60000);

  it('labels a turn by its source under "You"; a visible source is a button that scrolls to and focuses that turn', async () => {
    // Given turns edited from or rerun of visible and earlier turns.
    const turns = [searchTurn, askTurn,
      chatTurn(3, {mode: "evidence_search", status: "completed", result: answered}, {source: {relation: "edit", turn_id: "t1", sequence: 1}}),
      chatTurn(4, {mode: "personal", status: "completed", analytical_context: pinned}, {source: {relation: "regenerate", turn_id: "t2", sequence: 2}}),
      chatTurn(5, {mode: "evidence_search", status: "failed", error: "The worker stopped."}, {source: {relation: "edit", turn_id: "hidden-a", sequence: null}}),
      chatTurn(6, {mode: "evidence_search", status: "completed", result: answered}, {source: {relation: "regenerate", turn_id: "hidden-b", sequence: null}})];
    const view = await mount(turns);
    try {
      const {page, feed} = view;
      // Then each label sits under "You", and only a visible source is a button.
      const labels = feed.locator(".chat-question > .chat-speaker + .chat-source");
      await browserExpect(labels).toHaveText(["Edited from turn 1", "Rerun of turn 2", "Edited from an earlier turn", "Rerun of an earlier turn"]);
      for (const [sequence, name] of [[3, "Edited from turn 1"], [4, "Rerun of turn 2"]] as const) {
        await browserExpect(view.article(sequence).locator(".chat-source").getByRole("button", {name, exact: true})).toHaveAttribute("type", "button");
      }
      for (const sequence of [5, 6]) await browserExpect(view.article(sequence).locator(".chat-source").getByRole("button")).toHaveCount(0);
      for (const sequence of [1, 2]) await browserExpect(view.article(sequence).locator(".chat-source")).toHaveCount(0);
      const articles = feed.locator(":scope > article");
      const stops = () => articles.evaluateAll(items => items.map(item => item.getAttribute("tabindex")));
      await show(view.article(6));
      expect(await stops()).toEqual(["-1", "-1", "-1", "-1", "-1", "0"]);
      // When a source button is clicked or pressed.
      await view.article(3).getByRole("button", {name: "Edited from turn 1", exact: true}).click();
      // Then its turn takes focus and the Tab stop.
      await browserExpect(view.article(1)).toBeFocused();
      await browserExpect(view.article(1)).toBeInViewport();
      expect(await stops()).toEqual(["0", "-1", "-1", "-1", "-1", "-1"]);
      await view.article(4).getByRole("button", {name: "Rerun of turn 2", exact: true}).focus();
      await page.keyboard.press("Enter");
      await browserExpect(view.article(2)).toBeFocused();
      expect(await stops()).toEqual(["-1", "0", "-1", "-1", "-1", "-1"]);
      await page.keyboard.press("PageDown");
      await browserExpect(view.article(3)).toBeFocused();
      expect(view.posts).toEqual([]);
    } finally { await view.close(); }
  }, 60000);
});

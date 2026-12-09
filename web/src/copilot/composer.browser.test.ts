import {expect as browserExpect, type Page, type Request} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import type {ChatTurn} from "../assistant/chatContracts";
import {signIn, tokens} from "../shell/shellTestSupport";
import {openPage} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";
import {analyticalAnswer, completedTurn, composer, conversation, copilotApi, copilotBundle, currentPath, pane} from "./copilotTestSupport";

let code: Bundle;
beforeAll(async () => { code = await copilotBundle(); }, 120000);

type Run = ChatTurn["run"];
type TurnBody = {readonly request_id?: string; readonly question?: string; readonly mode?: string;
  readonly selected_ids?: readonly string[]; readonly analytical_context?: unknown};

const LISTBOX = "Attach entities";
const conversationRow = conversation("c1", "Private review", "2026-11-25T08:00:00Z");
const hit = (id: string, name: string, type_id: string) => ({id, name, type_id});
const mentionHits = [hit("person-ana", "Ana Astor", "person"), hit("org-aster", "Aster Holdings", "organization"),
  hit("acct-payroll", "Aster Holdings payroll", "bank_account"), hit("org-astral", "Astral Freight", "organization"),
  hit("person-bo", "Bo Astley", "person"), hit("person-cy", "Cy Aston", "person"), hit("person-zed", "Zed Morrow", "person")];

function statusBody(ready: boolean): unknown {
  return {enabled: ready, connected: ready, ready, model: ready ? "fixture-model" : null, generation: "fixture", error: null,
    effort: "model_default", supported_efforts: ["model_default"], tested_effort: ready ? "model_default" : null,
    time_budget_seconds: 120, capability_registry_version: "test", can_manage: false, connection_mode: "local",
    connection_console_url: null, asynchronous_tests: true, queued: 0, running: 0};
}

function turnWith(fields: Parameters<typeof completedTurn>[0], run: Partial<Run>, turn: Partial<ChatTurn> = {}): ChatTurn {
  const made = completedTurn(fields);
  return {...made, ...turn, run: {...made.run, ...run}};
}

async function capture(page: Page, name: string) {
  const directory: unknown = import.meta.env.ASSISTANT_REVIEW_CAPTURE_DIR;
  if (typeof directory === "string" && directory) await page.screenshot({path: `${directory}/${name}.png`});
}

async function setHidden(page: Page, hidden: boolean) {
  await page.evaluate(value => {
    Object.defineProperty(document, "hidden", {configurable: true, value});
    document.dispatchEvent(new Event("visibilitychange"));
  }, hidden);
}

async function mount(options: {readonly ready?: boolean; readonly turns?: readonly ChatTurn[]; readonly clock?: boolean} = {}) {
  const turns = options.turns ?? [];
  const state = {ready: options.ready ?? false, fail: false, statusFail: false, holdObjects: false, holdDetail: false,
    releaseDetail: () => {}, mentions: false, queries: [] as string[], posts: [] as TurnBody[]};
  const overrides = (path: string, request: Request): Reply | Promise<Reply> | undefined => {
    const method = request.method(), url = new URL(request.url());
    if (method === "GET" && path === "/api/entities/search") {
      const q = url.searchParams.get("q") ?? "";
      state.queries.push(q);
      if (state.holdObjects) return new Promise<Reply>(() => {});
      const text = q.trim().toLowerCase();
      return {json: {items: state.mentions ? mentionHits.filter(item => item.name.toLowerCase().includes(text)) : []}};
    }
    if (method === "GET" && path === "/api/personal-ai/status") {
      return state.statusFail ? {status: 503, json: {detail: "Status unavailable"}} : {json: statusBody(state.ready)};
    }
    if (method === "POST" && path === "/api/conversations/c1/turns") {
      state.posts.push(request.postDataJSON() as TurnBody);
      return state.fail ? {status: 503, json: {detail: "Submission unavailable"}} : undefined;
    }
    if (method === "GET" && path === "/api/conversations/c1" && state.holdDetail) {
      return new Promise<Reply>(resolve => {
        state.releaseDetail = () => resolve({json: structuredClone(api.backend.details.get("c1"))});
      });
    }
    return undefined;
  };
  const api = copilotApi({conversations: [{conversation: conversationRow, turns: [...turns], last_sequence: turns.length}],
    objects: Object.fromEntries(mentionHits.map(item => [item.id, {type_id: item.type_id, name: item.name}])), overrides});
  const opened = await openPage(code, api.reply, {width: 1280, height: 800, colorScheme: "dark"});
  opened.page.setDefaultTimeout(5000);
  if (options.clock) await opened.page.clock.install();
  await signIn(opened.page, tokens.cara);
  const copilot = pane(opened.page);
  await browserExpect(copilot.getByRole("heading", {level: 3, name: "Private review", exact: true})).toBeVisible();
  await browserExpect.poll(() => api.backend.suggestionBodies.length, {timeout: 10000}).toBeGreaterThan(0);
  if (state.ready) {
    if (options.clock) await opened.page.clock.runFor(10000);
    await browserExpect(copilot.getByRole("button", {name: "Organisation AI · Ready", exact: true})).toBeVisible({timeout: 15000});
  }
  return {...opened, api, state, pane: copilot, question: composer(opened.page)};
}

async function attach(page: Page, query: string, name: string) {
  const question = composer(page);
  await question.fill(`@${query}`);
  await browserExpect(pane(page).getByRole("listbox", {name: LISTBOX}).getByRole("option", {name: new RegExp(`^${name}`)}))
    .toBeVisible();
  await question.press("ArrowDown");
  await question.press("Enter");
  await browserExpect(pane(page).getByRole("button", {name: `Remove context: ${name}`, exact: true})).toBeVisible();
}

const helpLine = (page: Page) => pane(page).locator("form").getByText(/^(No AI · stays in Ontograph|Sent to OpenAI via)/);

describe.sequential("co-pilot composer", () => {
  it.each(["panel", "foreground"])("retains 27 completed trace caches across three full-panel %s resumes", async target => {
    // Given a conversation of 27 completed AI turns whose recorded steps have loaded once.
    const turns = Array.from({length: 27}, (_, index) => completedTurn({id: `turn-${index}`, sequence: index + 1,
      question: `Historical question ${index}`, mode: "personal", analytical: analyticalAnswer([])}));
    const {browser, page, pane: copilot, api, state} = await mount({ready: true, turns});
    try {
      const summaries = copilot.locator(".chat-response > details > summary").filter({hasText: "No tool calls recorded"});
      await browserExpect.poll(() => api.backend.traceReads.length, {timeout: 15000}).toBe(27);
      await browserExpect(summaries).toHaveCount(27, {timeout: 15000});
      // When the pane, or the page, is put away and brought back three times while the conversation reloads.
      for (let index = 0; index < 3; index++) {
        const previousRelease = state.releaseDetail;
        if (target === "panel") {
          await copilot.getByRole("button", {name: "Collapse co-pilot", exact: true}).click();
          await browserExpect(copilot).toBeHidden();
          state.holdDetail = true;
          await page.getByRole("button", {name: "Open co-pilot", exact: true}).click();
        } else {
          await setHidden(page, true);
          await page.waitForTimeout(50);
          state.holdDetail = true;
          await setHidden(page, false);
        }
        await browserExpect.poll(() => state.releaseDetail !== previousRelease).toBe(true);
        state.holdDetail = false;
        state.releaseDetail();
        await browserExpect(summaries).toHaveCount(27);
        await page.waitForTimeout(100);
      }
      // Then no recorded steps are read again.
      console.info(`Full panel ${target}: initial=27, after three resumes=${api.backend.traceReads.length}`);
      expect(api.backend.traceReads.length).toBe(27);
    } finally { await browser.close(); }
  }, 90000);

  it("shows one privacy/help line per mode while keeping the unavailable reason", async () => {
    // Given Organisation AI is ready.
    const {browser, page, pane: copilot, state} = await mount({ready: true, clock: true});
    try {
      // Then search mode shows one line saying no AI is used.
      await browserExpect(helpLine(page)).toHaveCount(1);
      await browserExpect(helpLine(page)).toHaveText("No AI · stays in Ontograph");
      // When she chooses Ask AI.
      await copilot.getByRole("button", {name: "Ask AI", exact: true}).click();
      // Then one line names where the question goes.
      await browserExpect(helpLine(page)).toHaveCount(1);
      await browserExpect(helpLine(page)).toContainText("Sent to OpenAI");
      // When the next status read says AI is not ready.
      state.ready = false;
      await page.clock.runFor(10000);
      // Then the reason Ask AI is unavailable is shown.
      await browserExpect(copilot.getByText(/^Organisation AI · .+\. Evidence search works now\.$/)).toBeVisible();
    } finally { await browser.close(); }
  }, 60000);

  it("falls back to evidence search when AI actually becomes unavailable", async () => {
    // Given she chose Ask AI and typed a question.
    const {browser, page, pane: copilot, question, state} = await mount({ready: true, clock: true});
    try {
      await copilot.getByRole("button", {name: "Ask AI", exact: true}).click();
      await question.fill("Keep this unsent question");
      // When the next status read says AI is not ready.
      state.ready = false;
      await page.clock.runFor(10000);
      // Then the composer switches to evidence search and keeps her question.
      await browserExpect(copilot.getByRole("button", {name: "Ask AI", exact: true})).toBeDisabled();
      await browserExpect(copilot.getByRole("button", {name: "Search evidence", exact: true})).toHaveAttribute("aria-pressed", "true");
      await browserExpect(question).toHaveValue("Keep this unsent question");
    } finally { await browser.close(); }
  }, 60000);

  it("keeps a chosen Ask AI mode through a failed status read", async () => {
    // Given she chose Ask AI and typed a question.
    const {browser, page, pane: copilot, question, state} = await mount({ready: true, clock: true});
    try {
      await copilot.getByRole("button", {name: "Ask AI", exact: true}).click();
      await question.fill("Which accounts moved most?");
      const pill = copilot.getByRole("button", {name: /^Organisation AI · /});
      // When a status read fails.
      state.statusFail = true;
      await page.clock.runFor(10000);
      // Then the status is unknown, the mode stays and sending waits.
      await browserExpect(pill).toContainText("Unavailable");
      await browserExpect(copilot.getByRole("button", {name: "Ask AI", exact: true})).toHaveAttribute("aria-pressed", "true");
      await browserExpect(copilot.getByRole("button", {name: "Send question", exact: true})).toBeDisabled();
      // When the next read succeeds.
      state.statusFail = false;
      await page.clock.runFor(10000);
      // Then she can send the question to the AI.
      await browserExpect(pill).toContainText("Ready");
      await browserExpect(copilot.getByRole("button", {name: "Send question", exact: true})).toBeEnabled();
      await browserExpect(copilot.getByRole("button", {name: "Ask AI", exact: true})).toHaveAttribute("aria-pressed", "true");
      await question.press("Enter");
      await browserExpect.poll(() => state.posts.length).toBe(1);
      expect(state.posts[0]?.mode).toBe("personal");
    } finally { await browser.close(); }
  }, 60000);

  it("lets Enter send the literal text while an @ menu has nothing to choose yet", async () => {
    // Given an entity search that has not answered yet.
    const {browser, pane: copilot, question, state} = await mount();
    try {
      state.holdObjects = true;
      await question.fill("Who approved @Ast");
      await browserExpect(copilot.getByRole("listbox", {name: LISTBOX})).toBeAttached();
      await browserExpect(copilot.getByText("Loading entities…", {exact: true})).toBeVisible();
      // When she presses Enter.
      await question.press("Enter");
      // Then the literal text is sent.
      await browserExpect.poll(() => state.posts.length).toBe(1);
      expect(state.posts[0]?.question).toBe("Who approved @Ast");
    } finally { await browser.close(); }
  }, 60000);

  it("closes an empty mention menu and lets Enter send the literal query", async () => {
    // Given a mention that matches no entity.
    const {browser, pane: copilot, question, state, errors} = await mount();
    try {
      await question.fill("Check @nobody");
      const listbox = copilot.getByRole("listbox", {name: LISTBOX});
      await browserExpect(listbox).toBeAttached();
      // Then the menu closes once the search answers.
      await browserExpect(listbox).toHaveCount(0, {timeout: 1500});
      // When she presses Enter.
      await question.press("Enter");
      // Then the literal text is sent with nothing attached.
      await browserExpect.poll(() => state.posts.length).toBe(1);
      expect(state.posts[0]).toMatchObject({question: "Check @nobody", selected_ids: []});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("preserves an ambiguous composer request ID across a separate resend", async () => {
    // Given an earlier failed turn and a question whose send failed.
    const failed = turnWith({id: "old-turn", sequence: 1, question: "An old failed question", status: "failed"}, {error: "Failed"});
    const {browser, pane: copilot, question, state} = await mount({turns: [failed]});
    try {
      state.fail = true;
      await question.fill("Uncertain composer question");
      await question.press("Enter");
      await browserExpect(copilot.getByRole("alert").first()).toHaveText("Submission unavailable");
      state.fail = false;
      // When she runs the earlier turn again and then sends her question again.
      await copilot.getByRole("button", {name: "Run again", exact: true}).click();
      await browserExpect.poll(() => state.posts.length).toBe(2);
      await browserExpect(copilot.getByRole("button", {name: "Send question", exact: true})).toBeEnabled({timeout: 10000});
      await question.press("Enter");
      // Then the resend has its own request id and the question keeps its first one.
      await browserExpect.poll(() => state.posts.length).toBe(3);
      expect(state.posts[2]?.request_id).toBe(state.posts[0]?.request_id);
      expect(state.posts[1]?.request_id).not.toBe(state.posts[0]?.request_id);
      expect(state.posts[2]?.question).toBe("Uncertain composer question");
    } finally { await browser.close(); }
  }, 60000);

  it.each(["Compare Q1 / Q2", "did @Aster approve", "Compare /nomatchingcommand"])(
    "sends ordinary prose verbatim without menu capture: %s", async text => {
      // Given prose that contains / or @ mid-sentence.
      const {browser, pane: copilot, question, state} = await mount();
      try {
        await question.fill(text);
        // Then no menu opens and Enter sends the text as typed.
        await browserExpect(copilot.getByRole("region", {name: "Assistant commands"})).toHaveCount(0, {timeout: 1000});
        await browserExpect(copilot.getByRole("listbox", {name: LISTBOX})).toHaveCount(0, {timeout: 1000});
        await question.press("Enter");
        await browserExpect.poll(() => state.posts.length).toBe(1);
        expect(state.posts[0]).toMatchObject({question: text, selected_ids: []});
      } finally { await browser.close(); }
    }, 60000);

  it("disables resend during another active turn without disabling its cancellation", async () => {
    // Given a failed turn followed by a running one.
    const failed = turnWith({id: "failed", sequence: 1, question: "Earlier search", status: "failed"}, {error: "Failed"});
    const running = turnWith({id: "active", sequence: 2, question: "Current search", status: "running"}, {});
    const {browser, pane: copilot, state} = await mount({ready: true, turns: [failed, running]});
    try {
      // Then the failed turn cannot run again, but the running one can be cancelled.
      await browserExpect(copilot.getByRole("button", {name: "Run again", exact: true})).toBeDisabled({timeout: 1500});
      await browserExpect(copilot.getByRole("button", {name: "Cancel investigation", exact: true})).toBeEnabled();
      expect(state.posts).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("resends a failed turn as a new request with its exact original mode and context", async () => {
    // Given a failed AI turn that used a published result and an attached object.
    const failed = turnWith({id: "failed-turn", sequence: 1, question: "Original question", mode: "personal", status: "failed"},
      {error: "Synthetic provider refusal", analytical_context: {runs: [{summary_id: "summary-one", run_id: "published-one"}]}},
      {selected_objects: [{id: "original-object", name: "Original object"}]});
    const {browser, pane: copilot, question, state} = await mount({ready: true, turns: [failed]});
    try {
      await question.fill("Keep this separate draft");
      // When she runs it again.
      await copilot.getByRole("button", {name: "Run again", exact: true}).click();
      // Then the same question, mode, object and result are sent and her draft stays.
      await browserExpect.poll(() => state.posts.length).toBe(1);
      expect(state.posts[0]).toMatchObject({question: "Original question", mode: "personal", selected_ids: ["original-object"],
        analytical_context: {runs: [{summary_id: "summary-one", run_id: "published-one"}]}});
      expect(state.posts[0]?.request_id).toBeTruthy();
      await browserExpect(question).toHaveValue("Keep this separate draft");
    } finally { await browser.close(); }
  }, 60000);

  it("keeps the draft and context when a new command is unavailable during reload", async () => {
    // Given an attached entity and /new typed while the conversation reloads after the pane reopens.
    const {browser, page, pane: copilot, question, state, api} = await mount();
    try {
      state.mentions = true;
      await attach(page, "ana", "Ana Astor");
      await question.fill("/new");
      await copilot.getByRole("button", {name: "Collapse co-pilot", exact: true}).click();
      state.holdDetail = true;
      const previousRelease = state.releaseDetail;
      await page.getByRole("button", {name: "Open co-pilot", exact: true}).click();
      await browserExpect(copilot.getByText("Loading your conversation…", {exact: true})).toBeVisible();
      const create = copilot.getByRole("button", {name: "/new · New conversation", exact: true});
      // Then the command waits and Enter keeps the draft and the context.
      await browserExpect(create).toBeDisabled({timeout: 1500});
      await question.press("Enter");
      await browserExpect(question).toHaveValue("/new");
      await browserExpect(copilot.getByRole("button", {name: "Remove context: Ana Astor", exact: true})).toBeVisible();
      await browserExpect.poll(() => state.releaseDetail !== previousRelease, {timeout: 1500}).toBe(true);
      state.holdDetail = false;
      state.releaseDetail();
      // And once the conversation has loaded, the command is available and nothing was created.
      await browserExpect(create).toBeEnabled({timeout: 1500});
      await browserExpect(copilot.getByRole("heading", {level: 3, name: "Private review", exact: true})).toBeVisible();
      expect(api.backend.created).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("runs slash commands explicitly without submitting a question", async () => {
    // Given Organisation AI is ready and an entity is attached.
    const {browser, page, pane: copilot, question, state, api} = await mount({ready: true});
    try {
      state.mentions = true;
      // When she runs /ask, /search, /new and /graph.
      await question.fill("/ask");
      await copilot.getByRole("button", {name: "/ask · Ask AI", exact: true}).click();
      await browserExpect(copilot.getByRole("button", {name: "Ask AI", exact: true})).toHaveAttribute("aria-pressed", "true");
      await question.fill("/search");
      await question.press("Enter");
      await browserExpect(copilot.getByRole("button", {name: "Search evidence", exact: true})).toHaveAttribute("aria-pressed", "true");
      await question.fill("/new");
      await question.press("Enter");
      // Then /new starts an empty conversation without creating one.
      await browserExpect(copilot.getByRole("heading", {name: "Ask about what you see"})).toBeVisible();
      await attach(page, "ana", "Ana Astor");
      await question.fill("/graph");
      await question.press("Enter");
      // And /graph opens the attached entity on the graph.
      await browserExpect.poll(() => currentPath(page)).toBe("/graph?seed=person-ana");
      // And no question was sent.
      expect(state.posts).toHaveLength(0);
      expect(api.backend.turnBodies).toHaveLength(0);
      expect(api.backend.created).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("offers only two labelled modes and sends no implicit attachment", async () => {
    // Given Organisation AI is not ready.
    const {browser, pane: copilot, question, state, errors} = await mount();
    try {
      // Then search is chosen, Ask AI waits and nothing offers to attach the screen.
      await browserExpect(copilot.getByRole("button", {name: "Search evidence", exact: true})).toHaveAttribute("aria-pressed", "true");
      await browserExpect(copilot.getByRole("button", {name: "Ask AI", exact: true})).toBeDisabled();
      await browserExpect(copilot.getByText("Live AI", {exact: true})).toHaveCount(0);
      await browserExpect(copilot.getByRole("button", {name: /^\+ Include/})).toHaveCount(0);
      await browserExpect(copilot.getByText("No AI · stays in Ontograph", {exact: true})).toBeVisible();
      // When she sends a question.
      await question.fill("Find source assertions");
      await question.press("Enter");
      // Then it is an evidence search with nothing attached.
      await browserExpect.poll(() => state.posts.length).toBe(1);
      expect(state.posts[0]?.selected_ids).toEqual([]);
      expect(state.posts[0]?.mode).toBe("evidence_search");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("attaches and removes mentioned context, inserts a newline, and ignores composing Enter", async () => {
    // Given an entity attached from the @ menu.
    const {browser, page, pane: copilot, question, state} = await mount();
    try {
      state.mentions = true;
      await attach(page, "ana", "Ana Astor");
      // When she types two lines and an input method sends Enter while composing.
      await question.fill("First line");
      await question.press("Shift+Enter");
      await browserExpect(question).toHaveValue("First line\n");
      await question.dispatchEvent("keydown", {key: "Enter", code: "Enter", bubbles: true, isComposing: true});
      // Then nothing is sent.
      expect(state.posts).toHaveLength(0);
      // When she removes the entity and sends.
      await copilot.getByRole("button", {name: "Remove context: Ana Astor", exact: true}).click();
      await question.press("Enter");
      // Then the question goes without it.
      await browserExpect.poll(() => state.posts.length).toBe(1);
      expect(state.posts[0]?.selected_ids).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("keeps failed text and request identity, and reveals the unchanged AI privacy notice", async () => {
    // Given Ask AI is chosen.
    const {browser, pane: copilot, question, state} = await mount({ready: true});
    try {
      await copilot.getByRole("button", {name: "Ask AI", exact: true}).click();
      await browserExpect(copilot.getByText("Sent to OpenAI via the organisation’s ChatGPT, storage off", {exact: true})).toBeVisible();
      // When she opens the privacy details.
      await copilot.getByRole("button", {name: "Privacy details"}).click();
      // Then the full notice is shown.
      await browserExpect(copilot.getByText("Your question, earlier answers in this conversation, pinned results and the excerpts the assistant reads go to OpenAI through the organisation’s ChatGPT connection, with storage off. Your administrator sees how many requests you make, not what you ask.", {exact: true}).last()).toBeVisible();
      // When her send fails and she sends again.
      state.fail = true;
      await question.fill("Which facts need review?");
      await question.press("Enter");
      await browserExpect(copilot.getByRole("alert").first()).toHaveText("Submission unavailable");
      await browserExpect(question).toHaveValue("Which facts need review?");
      state.fail = false;
      await question.press("Enter");
      // Then the retry carries the same request id and mode.
      await browserExpect.poll(() => state.posts.length).toBe(2);
      expect(state.posts[0]?.request_id).toBe(state.posts[1]?.request_id);
      expect(state.posts[1]?.mode).toBe("personal");
    } finally { await browser.close(); }
  }, 60000);

  it("opens a labelled listbox grouped by object type while the textarea stays a textbox", async () => {
    // Given six entities whose names contain "ast".
    const {browser, pane: copilot, question, state, errors} = await mount();
    try {
      state.mentions = true;
      // When she types an @ mention.
      await question.fill("Who approved @ast");
      // Then a labelled listbox opens, grouped by type in presentation order, and the textarea stays the textbox.
      const listbox = copilot.getByRole("listbox", {name: LISTBOX, exact: true});
      await browserExpect(listbox.getByRole("option")).toHaveCount(6);
      await browserExpect(question).toHaveAttribute("aria-autocomplete", "list");
      await browserExpect(question).toHaveAttribute("aria-haspopup", "listbox");
      await browserExpect(question).toHaveAttribute("aria-controls", await listbox.getAttribute("id") ?? "missing listbox id");
      expect(await question.evaluate(element => [element.tagName, element.getAttribute("role"), element.hasAttribute("aria-expanded")]))
        .toEqual(["TEXTAREA", null, false]);
      await browserExpect(copilot.getByRole("textbox", {name: "Ask the co-pilot", exact: true})).toBeFocused();
      const groups = listbox.getByRole("group");
      await browserExpect(groups).toHaveCount(3);
      for (const [index, name] of ["People", "Organizations", "Bank account"].entries())
        await browserExpect(groups.nth(index)).toHaveAccessibleName(name);
      await browserExpect(listbox.getByRole("group", {name: "People", exact: true}).getByRole("option")).toHaveCount(3);
      expect(state.queries).toEqual(["ast"]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("moves the active option with Up and Down while DOM focus stays in the textarea", async () => {
    // Given an attached entity and six matching options.
    const {browser, page, pane: copilot, question, state} = await mount();
    try {
      state.mentions = true;
      await attach(page, "zed", "Zed Morrow");
      await question.fill("@ast");
      const listbox = copilot.getByRole("listbox", {name: LISTBOX, exact: true}), options = listbox.getByRole("option");
      await browserExpect(options).toHaveCount(6);
      const ids = await options.evaluateAll(elements => elements.map(element => element.id));
      expect(new Set(ids).size).toBe(6);
      await browserExpect(question).not.toHaveAttribute("aria-activedescendant");
      const expectActive = async (index: number) => {
        const id = ids[index] ?? "missing option id";
        await browserExpect(question).toHaveAttribute("aria-activedescendant", id);
        await browserExpect(listbox.locator('[aria-selected="true"]')).toHaveAttribute("id", id);
        await browserExpect(question).toBeFocused();
      };
      // When she moves down past the end and up past the start.
      for (let index = 0; index < 6; index++) { await question.press("ArrowDown"); await expectActive(index); }
      await question.press("ArrowDown"); await expectActive(5);
      for (let index = 4; index >= 0; index--) { await question.press("ArrowUp"); await expectActive(index); }
      await question.press("ArrowUp"); await expectActive(0);
      // When the attached context changes.
      await copilot.getByRole("button", {name: "Remove context: Zed Morrow", exact: true}).click();
      // Then no option stays active until she moves again.
      await browserExpect(question).not.toHaveAttribute("aria-activedescendant");
      await browserExpect(listbox.locator('[aria-selected="true"]')).toHaveCount(0);
      await question.press("ArrowDown"); await expectActive(0);
      // When she edits the query.
      await question.press("End"); await question.press("e");
      // Then the active option is dropped and the narrower list loads.
      expect(await question.getAttribute("aria-activedescendant")).toBeNull();
      await browserExpect(options).toHaveCount(2);
      await browserExpect(question).not.toHaveAttribute("aria-activedescendant");
    } finally { await browser.close(); }
  }, 60000);

  it("skips attached options and every object option once five are attached, then lets Enter send", async () => {
    // Given six matching entities.
    const {browser, pane: copilot, question, state} = await mount();
    try {
      state.mentions = true;
      const listbox = copilot.getByRole("listbox", {name: LISTBOX, exact: true}), options = listbox.getByRole("option");
      const active = listbox.locator('[aria-selected="true"]');
      // When she attaches five of them, each time the first one still available.
      for (const [name, id] of [["Ana Astor", "person-ana"], ["Bo Astley", "person-bo"], ["Cy Aston", "person-cy"],
        ["Aster Holdings", "org-aster"], ["Astral Freight", "org-astral"]] as const) {
        await question.fill("@ast");
        await browserExpect(options).toHaveCount(6);
        await question.press("ArrowDown");
        await browserExpect(active).toContainText(id);
        await question.press("Enter");
        await browserExpect(copilot.getByRole("button", {name: `Remove context: ${name}`, exact: true})).toBeVisible();
      }
      // Then every option is disabled and none can become active.
      await question.fill("@ast");
      await browserExpect(options).toHaveCount(6);
      await browserExpect(listbox.locator('[role="option"][aria-disabled="true"]')).toHaveCount(6);
      await browserExpect(copilot.getByText("5 objects selected. Remove one to add another.", {exact: true})).toBeVisible();
      await question.press("ArrowDown");
      await browserExpect(question).not.toHaveAttribute("aria-activedescendant");
      // When she types a question whose mention matches only attached entities and presses Enter.
      await question.fill("Who moved @astr");
      await browserExpect(options).toHaveCount(1);
      await browserExpect(options).toHaveAttribute("aria-disabled", "true");
      await question.press("ArrowDown");
      await browserExpect(question).not.toHaveAttribute("aria-activedescendant");
      await question.press("Enter");
      // Then the literal question is sent with the five entities.
      await browserExpect.poll(() => state.posts.length).toBe(1);
      expect(state.posts[0]).toMatchObject({question: "Who moved @astr"});
      expect(state.posts[0]?.selected_ids).toHaveLength(5);
    } finally { await browser.close(); }
  }, 60000);

  it("attaches the active option with Enter or Tab and removes the @query", async () => {
    // Given six matching entities.
    const {browser, pane: copilot, question, state} = await mount();
    try {
      state.mentions = true;
      const listbox = copilot.getByRole("listbox", {name: LISTBOX, exact: true}), options = listbox.getByRole("option");
      await question.fill("Who approved @ast");
      await browserExpect(options).toHaveCount(6);
      // When she picks the second option with Enter.
      await question.press("ArrowDown"); await question.press("ArrowDown");
      await question.press("Enter");
      // Then it is attached, the @query is removed and the menu closes.
      await browserExpect(copilot.getByRole("button", {name: "Remove context: Bo Astley", exact: true})).toBeVisible();
      await browserExpect(question).toHaveValue("Who approved ");
      await browserExpect(listbox).toHaveCount(0);
      await browserExpect(question).toBeFocused();
      // When she picks the first option with Tab.
      await question.fill("Who approved @ast");
      await browserExpect(options).toHaveCount(6);
      await question.press("ArrowDown");
      await question.press("Tab");
      // Then it is attached the same way and nothing is sent.
      await browserExpect(copilot.getByRole("button", {name: "Remove context: Ana Astor", exact: true})).toBeVisible();
      await browserExpect(question).toHaveValue("Who approved ");
      await browserExpect(question).toBeFocused();
      expect(state.posts).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("closes with Escape, keeping the text and dropping aria-activedescendant and aria-controls", async () => {
    // Given an open @ menu with an active option.
    const {browser, page, pane: copilot, question, state} = await mount();
    try {
      state.mentions = true;
      const listbox = copilot.getByRole("listbox", {name: LISTBOX, exact: true});
      await question.fill("Check @ast");
      await browserExpect(listbox.getByRole("option")).toHaveCount(6);
      await question.press("ArrowDown");
      await browserExpect(question).toHaveAttribute("aria-activedescendant", /.+/);
      // When she presses Escape.
      await question.press("Escape");
      // Then the menu closes, the text stays and the pane stays open.
      await browserExpect(listbox).toHaveCount(0);
      await browserExpect(question).toHaveValue("Check @ast");
      await browserExpect(question).not.toHaveAttribute("aria-activedescendant");
      await browserExpect(question).not.toHaveAttribute("aria-controls");
      await browserExpect(question).toBeFocused();
      await browserExpect(copilot).toBeVisible();
      // And typing on in the same mention keeps it closed without searching again.
      await question.press("End"); await question.pressSequentially(" Hold");
      expect(await question.getAttribute("aria-controls")).toBeNull();
      await page.waitForTimeout(400);
      expect(await question.getAttribute("aria-controls")).toBeNull();
      expect(state.queries).toEqual(["ast"]);
      // When she starts a new mention.
      await question.fill("Check @ast Hold @ast");
      // Then the menu opens again.
      await browserExpect(listbox.getByRole("option")).toHaveCount(6);
      await browserExpect(question).toHaveAttribute("aria-controls", await listbox.getAttribute("id") ?? "missing listbox id");
    } finally { await browser.close(); }
  }, 60000);

  it("previews the active object in the source pane with Shift+Enter or Preview, without attaching it", async () => {
    // Given an open @ menu.
    const {browser, pane: copilot, question, state, errors} = await mount();
    try {
      state.mentions = true;
      const listbox = copilot.getByRole("listbox", {name: LISTBOX, exact: true});
      const source = copilot.locator('aside[aria-label="Source pane"]');
      await question.fill("@ast");
      await browserExpect(listbox.getByRole("option")).toHaveCount(6);
      await question.press("ArrowDown");
      const active = await question.getAttribute("aria-activedescendant");
      await browserExpect(copilot.getByText("Enter attaches · Shift+Enter previews", {exact: true})).toBeVisible();
      await browserExpect(listbox.getByText("Enter attaches · Shift+Enter previews")).toHaveCount(0);
      await browserExpect(listbox.getByRole("button")).toHaveCount(0);
      // When she previews the active option with the Preview button.
      await copilot.getByRole("button", {name: "Preview", exact: true}).click();
      // Then the source pane shows the current entity, nothing is attached and the menu keeps focus.
      await browserExpect(source.getByRole("tab", {name: "Object · person-ana", exact: true})).toHaveAttribute("aria-selected", "true");
      await browserExpect(source.getByRole("region", {name: "Current entity"}).getByRole("heading", {name: "Ana Astor"})).toBeVisible();
      await browserExpect(copilot.getByRole("button", {name: /^Remove context:/})).toHaveCount(0);
      await browserExpect(question).toHaveValue("@ast");
      await browserExpect(question).toBeFocused();
      await browserExpect(question).toHaveAttribute("aria-activedescendant", active ?? "missing active option");
      // When she previews the next option with Shift+Enter.
      await question.press("ArrowDown");
      await question.press("Shift+Enter");
      // Then it opens as a second tab.
      await browserExpect(source.getByRole("tab", {name: "Object · person-bo", exact: true})).toHaveAttribute("aria-selected", "true");
      await browserExpect(source.getByRole("tab")).toHaveCount(2);
      await browserExpect(copilot.getByRole("button", {name: /^Remove context:/})).toHaveCount(0);
      await browserExpect(question).toBeFocused();
      // When she presses Escape twice.
      await question.press("Escape");
      // Then the menu closes first and the source pane second.
      await browserExpect(listbox).toHaveCount(0);
      await browserExpect(source).toBeVisible();
      await browserExpect(question).toHaveValue("@ast");
      await question.press("Escape");
      await browserExpect(source).toHaveCount(0);
      // And the menu still attaches with Enter afterwards.
      await question.fill("Then @ast");
      await browserExpect(listbox.getByRole("option")).toHaveCount(6);
      await question.press("ArrowDown"); await question.press("ArrowDown");
      await question.press("Enter");
      await browserExpect(copilot.getByRole("button", {name: "Remove context: Bo Astley", exact: true})).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("clears the active option when a send locks the composer, so the reopened menu names no stale option", async () => {
    // Given an active option and a send that will fail.
    const {browser, pane: copilot, question, state} = await mount();
    try {
      state.mentions = true; state.fail = true;
      const listbox = copilot.getByRole("listbox", {name: LISTBOX, exact: true});
      await question.fill("Who approved @ast");
      await browserExpect(listbox.getByRole("option")).toHaveCount(6);
      await question.press("ArrowDown");
      await browserExpect(question).toHaveAttribute("aria-activedescendant", /.+/);
      // When she sends with the button.
      await copilot.getByRole("button", {name: "Send question", exact: true}).click();
      // Then after the failure the menu reopens with no stale active option.
      await browserExpect.poll(() => state.posts.length).toBe(1);
      await browserExpect(copilot.getByRole("alert").first()).toHaveText("Submission unavailable");
      await browserExpect(listbox.getByRole("option")).toHaveCount(6);
      await browserExpect(question).toHaveValue("Who approved @ast");
      await browserExpect(question).not.toHaveAttribute("aria-activedescendant");
      await browserExpect(listbox.locator('[aria-selected="true"]')).toHaveCount(0);
    } finally { await browser.close(); }
  }, 60000);

  it("takes a multi-word @ query up to a newline, a second @, punctuation or 40 characters", async () => {
    // Given matching entities.
    const {browser, pane: copilot, question, state} = await mount();
    try {
      state.mentions = true;
      const listbox = copilot.getByRole("listbox", {name: LISTBOX, exact: true}), options = listbox.getByRole("option");
      // Then a multi-word query searches as a whole.
      await question.fill("Who holds @Aster Hold");
      await browserExpect(options).toHaveText([/org-aster/, /acct-payroll/]);
      expect(state.queries).toEqual(["Aster Hold"]);
      // And a newline or punctuation ends it.
      for (const end of ["\n", ",", ".", ";", ":", "!", "?"]) {
        await question.fill(`Who holds @Aster Hold${end}`);
        expect(await question.getAttribute("aria-controls")).toBeNull();
      }
      // And a second @ starts a new query.
      await question.fill("Who holds @Aster Hold @Ana");
      await browserExpect(options).toHaveText([/person-ana/]);
      expect(state.queries.at(-1)).toBe("Ana");
      // And the query may be 40 characters long but not 41.
      await question.fill(`@${"Aster Holdings payroll".padEnd(40)}`);
      await browserExpect(options).toHaveText([/acct-payroll/]);
      expect(state.queries.at(-1)).toBe("Aster Holdings payroll");
      await question.fill(`@${"Aster Holdings payroll".padEnd(41)}`);
      expect(await question.getAttribute("aria-controls")).toBeNull();
      // And a / command after it takes over.
      await question.fill("@Aster Hold /ne");
      await browserExpect(copilot.getByRole("region", {name: "Assistant commands", exact: true})).toBeVisible();
      await browserExpect(listbox).toHaveCount(0);
    } finally { await browser.close(); }
  }, 60000);

  it("keeps / commands on their buttons: ArrowDown still focuses the first available command", async () => {
    // Given a partial / command.
    const {browser, pane: copilot, question} = await mount();
    try {
      await question.fill("/se");
      // When she presses ArrowDown.
      await question.press("ArrowDown");
      // Then focus moves to the first command button, not to a listbox option.
      await browserExpect(copilot.getByRole("button", {name: "/search · Search evidence", exact: true})).toBeFocused();
      await browserExpect(question).not.toHaveAttribute("aria-activedescendant");
      await browserExpect(copilot.getByRole("listbox")).toHaveCount(0);
    } finally { await browser.close(); }
  }, 60000);

  it("outlines the active option in the dark theme and captures the open listbox", async () => {
    // Given an open @ menu.
    const {browser, page, pane: copilot, question, state} = await mount();
    try {
      state.mentions = true;
      const listbox = copilot.getByRole("listbox", {name: LISTBOX, exact: true}), options = listbox.getByRole("option");
      await question.fill("Who approved @ast");
      await browserExpect(options).toHaveCount(6);
      // When she moves to the second option.
      await question.press("ArrowDown"); await question.press("ArrowDown");
      // Then only it is outlined and it is at least 40 px tall.
      await browserExpect(options.nth(1)).toHaveAttribute("aria-selected", "true");
      expect(await options.nth(1).evaluate(element => getComputedStyle(element).outlineStyle)).toBe("solid");
      expect(await options.nth(0).evaluate(element => getComputedStyle(element).outlineStyle)).toBe("none");
      expect(await options.nth(1).evaluate(element => element.getBoundingClientRect().height)).toBeGreaterThanOrEqual(40);
      await capture(page, "picker-active-dark");
      // When she moves to the last option and scrolls the menu to its end.
      for (let index = 2; index < 6; index++) await question.press("ArrowDown");
      await browserExpect(options.nth(5)).toHaveAttribute("aria-selected", "true");
      await listbox.locator("xpath=ancestor::div[@id][1]").evaluate(element => element.scrollTo(0, element.scrollHeight));
      // Then the Preview button is in view.
      await browserExpect(copilot.getByRole("button", {name: "Preview", exact: true})).toBeInViewport();
      await capture(page, "picker-end-dark");
      await question.press("Escape");
      await browserExpect(listbox).toHaveCount(0);
      await capture(page, "picker-after-escape-dark");
    } finally { await browser.close(); }
  }, 60000);
});

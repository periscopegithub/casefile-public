import {expect as browserExpect, type Locator, type Page, type Request} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {completedTurn, composer, conversation, copilotBundle, openCoPilot} from "../copilot/copilotTestSupport";
import type {Bundle, Reply} from "../test/browserBuild";
import type {AnalyticalTrace} from "./analyticalTrace";
import type {ChatTurn, Conversation} from "./chatContracts";

type Run = ChatTurn["run"];

let code: Bundle;
beforeAll(async () => { code = await copilotBundle(); }, 120000);

const ledger: Conversation = conversation("c1", "Ledger review", "2026-11-25T09:00:00Z");
const withheld = /withh|hidden|hide|restrict|access|permission|redact|clearance/i;

type RunFields = Pick<Run, "mode" | "status"> & Partial<Run>;
function chatTurn(sequence: number, run: RunFields, turn: Partial<Omit<ChatTurn, "run">> = {}): ChatTurn {
  const base = completedTurn({id: `t${sequence}`, sequence, question: run.question ?? `Question ${sequence}: which transfers lack an invoice?`,
    mode: run.mode === "personal" ? "personal" : "evidence_search", status: run.status});
  return {...base, ...turn, run: {...base.run, id: `r${sequence}`, result: null, analytical_result: null, ...run}};
}

type Failure = {readonly code: string; readonly mode: Run["mode"]; readonly status?: "cancelled"; readonly error: string;
  readonly text: string; readonly actions: readonly string[]};
const switchMode = "Switch to Search evidence", openStatus = "Open AI status", changeContext = "Change context";
const failures: readonly Failure[] = [
  {code: "mode_unavailable", mode: "personal", error: "This assistant profile does not include the requested mode",
    text: "This mode isn't available in this assistant.", actions: [switchMode]},
  {code: "ai_unavailable", mode: "personal", error: "Organisation AI worker is offline. Ask your operator to start it with --personal-ai.",
    text: "Organisation AI isn't available right now.", actions: [switchMode, openStatus]},
  {code: "admin_stopped", mode: "personal", status: "cancelled", error: "Stopped: the AI administrator changed the model. Ask again; no automatic retry.",
    text: "Your AI administrator changed Organisation AI while this ran.", actions: []},
  {code: "ai_paused", mode: "personal", status: "cancelled",
    error: "Stopped: Organisation AI is paused (rate_limited). Ask again after the AI administrator tests it; no automatic retry.",
    text: "Organisation AI is paused until your AI administrator tests it.", actions: [switchMode, openStatus]},
  {code: "allowance_exhausted", mode: "personal", error: "Daily application model allowance exhausted; evidence search remains available",
    text: "Today's AI allowance is used up.", actions: [switchMode]},
  {code: "provider_failed", mode: "personal", error: "Model returned no answer or tool call",
    text: "The AI provider didn't return a usable answer.", actions: [switchMode]},
  {code: "answer_rejected", mode: "personal", error: "Inline reference is not attached to this claim: [[R3]] (retrieved but not cited by any claim)",
    text: "The answer failed Ontograph's citation checks, so it isn't shown. Try a narrower question.", actions: []},
  {code: "limit_reached", mode: "personal", error: "Analytical tool-call limit reached",
    text: "The question needed more steps than one turn allows. Try a narrower question.", actions: []},
  {code: "context_invalid", mode: "evidence_search", error: "Unknown selected object in conversation context",
    text: "The attached context couldn't be used.", actions: [changeContext]},
  {code: "interrupted", mode: "personal", error: "Organisation AI was interrupted; no automatic retry. Submit a new turn explicitly.",
    text: "The turn was interrupted before it finished.", actions: []},
  {code: "access_revoked", mode: "personal", error: "Access was revoked before completion",
    text: "Your access changed while this ran. Ask a system admin about your Team's access.", actions: []},
  {code: "unexpected", mode: "evidence_search", error: "Unexpected assistant error (RuntimeError)", text: "Something went wrong.", actions: []},
  {code: "a_later_code", mode: "personal", error: "A sentence that a later server classifies.", text: "Something went wrong.", actions: []},
];
const at = (code: string) => failures.findIndex(failure => failure.code === code) + 1;
const failureTurns = [
  ...failures.map((failure, index) => chatTurn(index + 1, {mode: failure.mode, status: failure.status ?? "failed", error: failure.error},
    {failure_code: failure.code, selected_objects: failure.code === "context_invalid" ? [{id: "person-gone", name: "Merged person"}] : []})),
  chatTurn(failures.length + 1, {mode: "personal", status: "cancelled"}),
  chatTurn(failures.length + 2, {mode: "evidence_search", status: "failed", error: "The worker stopped."}),
  chatTurn(failures.length + 3, {mode: "evidence_search", status: "failed"}),
];

const nothingFound: NonNullable<Run["result"]> = {summary: "No matching nonblank source excerpts found. No AI inference performed.", abstained: true,
  findings: [], alternatives: [], gaps: ["These excerpts require human interpretation."], next_steps: []};
const attachedTwo = [{id: "person-ana", name: "Ana Astor"}, {id: "org-aster", name: "Aster Holdings"}];
const searchSteps: Run["steps"] = [
  {tool: "conversation_context", summary: "Untrusted context: 0 prior completed turns, 2 selected objects, 214 characters. Used for follow-up resolution only; not evidence.", evidence_ids: []},
  {tool: "evidence_search", summary: "Bounded lexical evidence retrieval", evidence_ids: []},
];
const abstainedSearch = chatTurn(1, {mode: "evidence_search", status: "completed", result: nothingFound, steps: searchSteps,
  question: "zzzz unlikely phrase qqq"}, {selected_objects: attachedTwo});
const interpretation = (claims: NonNullable<Run["analytical_result"]>["claims"]): NonNullable<Run["analytical_result"]> => ({
  label: "AI interpretation · not a reviewed finding", abstained: true, limitations: [], references: [], next_steps: [],
  interpretation: "The pinned run has no balance for this account.", claims});
const pinned = {runs: [{summary_id: "balances", run_id: "published-aster"}]};
const abstainedAI = [
  chatTurn(1, {mode: "personal", status: "completed", analytical_context: pinned, analytical_result: interpretation([])}),
  chatTurn(2, {mode: "personal", status: "completed", analytical_result: interpretation([])}, {selected_objects: [attachedTwo[0]!]}),
  chatTurn(3, {mode: "evidence_search", status: "completed", result: nothingFound}),
];
const call = (tool: string) => ({tool, query: "invoice", object_id: "", summary_id: "", run_id: "", other_run_id: "", group_index: 0, measure: "",
  offset: 0, object_set: "", other_object_id: "", max_hops: 0, follow_direction: false, object_ids: []});
const step = (sequence: number, tool: string, refusal: string | null = null): AnalyticalTrace["tools"][number] => ({sequence, call: call(tool),
  output_sha256: "c".repeat(64), reference_ids: [], tool_version: "analytical-tools-v1", outcome: refusal ? "failed" : "completed", plugin: null, refusal});
const searchedThrice = [step(1, "search_evidence"), step(2, "search_evidence"), step(3, "inspect_object", "Tool is disabled in this profile"),
  step(4, "search_evidence")];
function trace(turn: ChatTurn, tools: AnalyticalTrace["tools"]): AnalyticalTrace {
  return {run_id: turn.run.id, user_id: "cara", model: "model-a", context: turn.run.analytical_context ?? {runs: []},
    prompt_version: "ontograph-copilot-v1", connection_generation: "g1", dispatches: 1, reasoning: null, outcome: turn.run.status,
    provider: null, dropped_next_steps: 0, tools, usage: []};
}

async function capture(page: Page, name: string) {
  const directory: unknown = import.meta.env.ASSISTANT_REVIEW_CAPTURE_DIR;
  if (typeof directory === "string" && directory) await page.screenshot({path: `${directory}/${name}.png`});
}

type Options = {readonly ready?: boolean; readonly traces?: Readonly<Record<string, AnalyticalTrace["tools"]>>;
  readonly overrides?: (path: string, request: Request) => Reply | Promise<Reply> | undefined};

async function mount(turns: readonly ChatTurn[], {ready = true, traces = {}, overrides}: Options = {}) {
  const opened = await openCoPilot(code, "cara", "/", {status: ready ? "ready" : "not_ready", ...(overrides ? {overrides} : {}),
    conversations: [{conversation: ledger, turns: [...turns], last_sequence: turns.at(-1)?.sequence ?? 0}],
    trace: turn => trace(turn, traces[turn.id] ?? [])});
  const {page, pane} = opened;
  const feed = pane.getByRole("feed", {name: "Conversation turns"});
  await browserExpect(feed.locator(":scope > article")).toHaveCount(turns.length, {timeout: 10000});
  await browserExpect(pane.getByRole("button", {name: `Organisation AI · ${ready ? "Ready" : "Waiting for test"}`, exact: true}))
    .toBeVisible({timeout: 15000});
  const box = composer(page);
  return {
    ...opened, feed, composer: box,
    mode: (name: "Search evidence" | "Ask AI") => pane.getByRole("button", {name, exact: true}),
    article: (sequence: number) => feed.getByRole("article", {name: `Turn ${sequence}`, exact: true}),
    writes: () => opened.sent.filter(item => item.path !== "/api/assistant/suggestions").map(item => `${item.method} ${item.path}`),
    async attach(name: string) {
      await box.fill(`@${name.split(" ")[0]}`);
      await pane.getByRole("listbox", {name: "Attach entities"}).getByRole("option", {name: new RegExp(name)}).click();
      await browserExpect(pane.getByRole("button", {name: `Remove context: ${name}`, exact: true})).toBeVisible();
    },
    close: async () => { await opened.browser.close(); expect(opened.errors).toEqual([]); },
  };
}
type View = Awaited<ReturnType<typeof mount>>;
const show = (article: Locator) => article.evaluate(element => element.scrollIntoView({block: "start"}));
const explainerLines = (article: Locator) => article.locator(".assistant-no-evidence dl > *");
const stepsSummary = (article: Locator) => article.locator(".chat-response > details > summary");
const ANNOUNCER = 'p[role="status"][aria-live="polite"][aria-atomic="true"]';
const fits = (pane: Locator) => pane.evaluate(element => {
  const scrolls = (item: Element | null) => item instanceof HTMLElement && item.scrollWidth <= item.clientWidth;
  const outside = [...element.querySelectorAll(".assistant-failure, .assistant-no-evidence")].flatMap(block => {
    const box = block.getBoundingClientRect();
    return [...block.querySelectorAll("p, dt, dd, button")].filter(child => {
      const rect = child.getBoundingClientRect();
      return rect.left < box.left - 0.5 || rect.right > box.right + 0.5;
    }).map(child => child.textContent);
  });
  return {transcript: scrolls(element.querySelector(".chat-transcript")),
    articles: [...element.querySelectorAll(".chat-feed > article")].every(scrolls), outside};
});

async function expectNotices(view: View, enabled: boolean) {
  for (const [index, failure] of failures.entries()) {
    const article = view.article(index + 1), notice = article.locator(".assistant-failure"), buttons = notice.getByRole("button");
    await browserExpect(notice, failure.code).toHaveCount(1);
    await browserExpect(notice.locator("p").first(), failure.code).toHaveText(failure.text);
    await browserExpect(notice.locator("p").nth(1), failure.code).toHaveText(`Details: ${failure.error}`);
    await browserExpect(article.locator(".chat-status"), failure.code).toHaveText(failure.status === "cancelled" ? "Cancelled" : "Failed");
    await browserExpect(article, failure.code).not.toContainText("Investigation failed. Try sending your question again.");
    await browserExpect(article, failure.code).not.toContainText("This investigation was cancelled");
    await browserExpect(buttons, failure.code).toHaveCount(failure.actions.length);
    for (const [position, label] of failure.actions.entries()) {
      await browserExpect(buttons.nth(position), failure.code).toHaveText(label);
      await browserExpect(buttons.nth(position), failure.code).toHaveAttribute("type", "button");
      if (enabled) await browserExpect(buttons.nth(position), failure.code).toBeEnabled();
      else await browserExpect(buttons.nth(position), failure.code).toBeDisabled();
    }
  }
}

describe.sequential("assistant failure reasons and the no-evidence explainer", () => {
  it("names every failure reason with its server sentence as Details and its next steps, as plain text in each article", async () => {
    // Given a turn for every failure code.
    const view = await mount(failureTurns);
    try {
      const {page, pane, feed} = view;
      // Then each article names its reason, its server sentence as Details, and its next steps.
      await expectNotices(view, true);
      await browserExpect(view.article(at("answer_rejected")).locator(".assistant-failure .error-token")).toHaveText("[[R3]]");
      // And none of it is a live region; the co-pilot's only announcer is outside the pane.
      await browserExpect(feed.locator('[role=status], [role=alert], [aria-live]:not([aria-live="off"])')).toHaveCount(0);
      await browserExpect(pane.locator('[aria-live]:not([aria-live="off"])')).toHaveCount(0);
      await browserExpect(page.locator(ANNOUNCER)).toHaveCount(1);
      await show(view.article(at("answer_rejected")));
      await capture(page, "failure-answer-rejected");
      await show(view.article(at("ai_unavailable")));
      await capture(page, "failure-ai-unavailable");
      expect(view.writes()).toEqual([]);
    } finally { await view.close(); }
  }, 60000);

  it("keeps today's lines for a user's own cancel and for failures stored without a code", async () => {
    // Given a turn the user cancelled and two failures stored without a code.
    const view = await mount(failureTurns);
    try {
      const own = view.article(failures.length + 1), worker = view.article(failures.length + 2), silent = view.article(failures.length + 3);
      // Then they keep their plain lines and no failure notice.
      await browserExpect(own.locator(".chat-response > .muted")).toHaveText("This investigation was cancelled. You can send another question.");
      await browserExpect(worker.locator(".chat-response > .error")).toHaveText("The worker stopped.");
      await browserExpect(silent.locator(".chat-response > .error")).toHaveText("Investigation failed. Try sending your question again.");
      for (const article of [own, worker, silent]) await browserExpect(article.locator(".assistant-failure")).toHaveCount(0);
      await browserExpect(own.locator(".error")).toHaveCount(0);
    } finally { await view.close(); }
  }, 60000);

  it("disables the next steps while a question is being sent", async () => {
    // Given a question whose send is held open.
    const held = {release: () => {}};
    const view = await mount(failureTurns, {overrides: (path, request) => request.method() === "POST" && /\/turns$/.test(path)
      ? new Promise<Reply>(resolve => { held.release = () => resolve({status: 503, json: {detail: "Submission unavailable"}}); })
      : undefined});
    try {
      await view.composer.fill("Which transfers lack an invoice?");
      await view.composer.press("Enter");
      // Then every next step and the composer are disabled until the send settles.
      await expectNotices(view, false);
      await browserExpect(view.composer).toBeDisabled();
      expect(view.writes()).toEqual(["POST /api/conversations/c1/turns"]);
      held.release();
      await browserExpect(view.pane.getByRole("alert")).toHaveText("Submission unavailable");
      await expectNotices(view, true);
    } finally { held.release(); await view.close(); }
  }, 60000);

  it("Switch to Search evidence only switches the composer mode, keeping the draft and moving focus to it", async () => {
    // Given Ask AI selected and an unsent draft.
    const view = await mount(failureTurns);
    try {
      const {composer: box, mode} = view;
      await mode("Ask AI").click();
      await browserExpect(mode("Ask AI")).toHaveAttribute("aria-pressed", "true");
      await box.fill("A draft I have not sent");
      // When Switch to Search evidence is clicked on two failures.
      for (const code of ["provider_failed", "ai_unavailable"]) {
        await view.article(at(code)).getByRole("button", {name: switchMode, exact: true}).click();
        // Then only the mode changes, and the draft keeps focus.
        await browserExpect(mode("Search evidence")).toHaveAttribute("aria-pressed", "true");
        await browserExpect(mode("Ask AI")).toHaveAttribute("aria-pressed", "false");
        await browserExpect(box).toBeFocused();
        await browserExpect(box).toHaveValue("A draft I have not sent");
        await mode("Ask AI").click();
      }
      await browserExpect(view.article(at("provider_failed")).getByRole("button", {name: switchMode, exact: true})).toBeVisible();
      expect(view.writes()).toEqual([]);
    } finally { await view.close(); }
  }, 60000);

  it("Open AI status opens the existing status popover, which keeps its focus and Escape handling", async () => {
    // Given the failures that offer Open AI status.
    const view = await mount(failureTurns);
    try {
      const {page, pane} = view;
      const popover = page.getByRole("dialog", {name: "Organisation AI status"}), pill = pane.getByRole("button", {name: "Organisation AI · Ready", exact: true});
      for (const code of ["ai_unavailable", "ai_paused"]) {
        await browserExpect(popover).toHaveCount(0);
        // When Open AI status is clicked.
        await view.article(at(code)).getByRole("button", {name: openStatus, exact: true}).click();
        // Then the status popover opens with focus, and Escape closes it back to the pill.
        await browserExpect(popover).toBeVisible();
        await browserExpect(popover).toBeFocused();
        await browserExpect(pill).toHaveAttribute("aria-expanded", "true");
        await page.keyboard.press("Escape");
        await browserExpect(popover).toHaveCount(0);
        await browserExpect(pill).toBeFocused();
      }
      await browserExpect(pane).toBeVisible();
      expect(view.writes()).toEqual([]);
    } finally { await view.close(); }
  }, 60000);

  it("Change context focuses the composer context tray and changes nothing else", async () => {
    // Given an entity attached to a typed question.
    const view = await mount(failureTurns);
    try {
      const {pane, composer: box, mode} = view;
      await view.attach("Lim Ah Kow");
      await box.fill("Which transfers lack an invoice?");
      const tray = pane.getByRole("group", {name: "Question context", exact: true});
      const change = view.article(at("context_invalid")).getByRole("button", {name: changeContext, exact: true});
      // When Change context is clicked, or pressed with Enter.
      await change.click();
      await browserExpect(tray).toBeFocused();
      await change.focus();
      await view.page.keyboard.press("Enter");
      // Then the context tray takes focus with a visible outline, and the question, chip and mode stay.
      await browserExpect(tray).toBeFocused();
      await browserExpect(tray).not.toHaveCSS("outline-style", "none");
      await browserExpect(tray.getByRole("button", {name: "Remove context: Lim Ah Kow", exact: true})).toBeVisible();
      await browserExpect(box).toHaveValue("Which transfers lack an invoice?");
      await browserExpect(mode("Search evidence")).toHaveAttribute("aria-pressed", "true");
      expect(view.writes()).toEqual([]);
    } finally { await view.close(); }
  }, 60000);

  it("Change context with nothing attached focuses the question box, where @ adds context", async () => {
    // Given nothing attached.
    const view = await mount(failureTurns);
    try {
      // When Change context is clicked.
      await view.article(at("context_invalid")).getByRole("button", {name: changeContext, exact: true}).click();
      // Then the question box takes focus.
      await browserExpect(view.composer).toBeFocused();
      expect(view.writes()).toEqual([]);
    } finally { await view.close(); }
  }, 60000);

  it("explains an abstained evidence search under the unchanged sentence, and its next steps change only the composer", async () => {
    // Given an evidence search with two attached objects that found nothing.
    const view = await mount([abstainedSearch]);
    try {
      const {page, pane, composer: box, mode} = view;
      const article = view.article(1), explainer = article.locator(".assistant-no-evidence");
      const remove = explainer.getByRole("button", {name: "Remove attached objects", exact: true}), tryAI = explainer.getByRole("button", {name: "Try Ask AI", exact: true});
      // Then the explainer follows the unchanged sentence and names what was searched and what limited it.
      await browserExpect(article.locator(".notice.compact")).toHaveText("The evidence does not support a confident answer.");
      expect(await article.locator(".notice.compact").evaluate(element => element.nextElementSibling?.className)).toBe("assistant-no-evidence");
      await browserExpect(explainerLines(article)).toHaveText(["What was searched", "Searched evidence 1 time", "What limited it", "Limited to 2 attached objects"]);
      await browserExpect(stepsSummary(article)).toHaveText("Recorded steps (2)");
      await browserExpect(explainer.getByRole("button")).toHaveText(["Try Ask AI"]);
      // When an entity is attached to the composer.
      await view.attach("Lim Ah Kow");
      // Then the explainer also offers to remove it.
      await browserExpect(explainer.getByRole("button")).toHaveText(["Remove attached objects", "Try Ask AI"]);
      expect(await explainer.textContent()).not.toMatch(withheld);
      await show(article);
      await capture(page, "explainer-search");
      // When the attached objects are removed, and Ask AI is tried.
      await remove.click();
      // Then only the composer changes: no chips, then Ask AI, each time with the box focused.
      await browserExpect(pane.getByRole("button", {name: /^Remove context:/})).toHaveCount(0);
      await browserExpect(box).toBeFocused();
      await browserExpect(remove).toHaveCount(0);
      await tryAI.click();
      await browserExpect(mode("Ask AI")).toHaveAttribute("aria-pressed", "true");
      await browserExpect(box).toBeFocused();
      await browserExpect(tryAI).toHaveCount(0);
      await browserExpect(explainerLines(article)).toHaveText(["What was searched", "Searched evidence 1 time", "What limited it", "Limited to 2 attached objects"]);
      expect(view.writes()).toEqual([]);
    } finally { await view.close(); }
  }, 60000);

  it("builds the Organisation AI explainer from the recorded steps it shows, naming the pinned run and leaving out refused calls", async () => {
    // Given two abstained Ask AI turns, one with a pinned run and three searches, and an abstained evidence search.
    const view = await mount(abstainedAI, {traces: {t1: searchedThrice}});
    try {
      const {page, pane} = view;
      // Then each explainer counts only the recorded calls that ran, and names what limited it.
      await browserExpect(view.article(1).locator(".notice.uncited")).toHaveText("No cited claims · this response states limits or run details that have no citable reference.");
      await browserExpect(stepsSummary(view.article(1))).toHaveText("Searched evidence 3×, Inspected objects 1× · 1 refused");
      await browserExpect(explainerLines(view.article(1))).toHaveText(["What was searched", "Searched evidence 3 times", "What limited it", "Limited to pinned run balances"]);
      await browserExpect(stepsSummary(view.article(2))).toHaveText("No tool calls recorded");
      await browserExpect(explainerLines(view.article(2))).toHaveText(["What limited it", "Limited to 1 attached object"]);
      await browserExpect(stepsSummary(view.article(3))).toHaveText("Recorded steps (0)");
      await browserExpect(explainerLines(view.article(3))).toHaveText(["What limited it", "Everything you can read"]);
      // And each offers Try Ask AI, without words about withheld material.
      for (const sequence of [1, 2, 3]) {
        await browserExpect(view.article(sequence).locator(".assistant-no-evidence").getByRole("button")).toHaveText(["Try Ask AI"]);
        expect(await view.article(sequence).locator(".assistant-no-evidence").textContent()).not.toMatch(withheld);
      }
      await browserExpect(pane.locator('[aria-live]:not([aria-live="off"])')).toHaveCount(0);
      await browserExpect(page.locator(ANNOUNCER)).toHaveCount(1);
      expect(view.writes()).toEqual([]);
    } finally { await view.close(); }
  }, 60000);

  it("offers Try Ask AI only while Organisation AI is ready", async () => {
    // Given Organisation AI waiting for its test.
    const view = await mount([abstainedSearch], {ready: false});
    try {
      // Then the explainer still explains, but offers no Try Ask AI.
      await browserExpect(explainerLines(view.article(1))).toHaveText(["What was searched", "Searched evidence 1 time", "What limited it", "Limited to 2 attached objects"]);
      await browserExpect(view.article(1).locator(".assistant-no-evidence").getByRole("button")).toHaveText([]);
    } finally { await view.close(); }
  }, 60000);

  it("keeps notices, explainers and their buttons inside the co-pilot pane without horizontal overflow", async () => {
    // Given every failure, and then every abstained explainer, in the co-pilot pane at its default width.
    for (const [turns, options] of [[failureTurns, {}], [[abstainedSearch, ...abstainedAI.map((turn, index) => ({...turn, id: `t${index + 2}`,
      sequence: index + 2, run: {...turn.run, id: `r${index + 2}`}}))], {traces: {t2: searchedThrice}}]] as const) {
      const view = await mount(turns, options);
      try {
        // Then nothing overflows the transcript, its articles or their blocks.
        await browserExpect(view.feed.locator(".assistant-failure, .assistant-no-evidence").first()).toBeVisible();
        expect(await fits(view.pane)).toEqual({transcript: true, articles: true, outside: []});
      } finally { await view.close(); }
    }
  }, 90000);
});

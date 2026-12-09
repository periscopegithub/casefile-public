import {expect as browserExpect, type Locator, type Page, type Request} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {completedTurn, conversation, copilotBundle, composer, hiddenTurn, openCoPilot} from "../copilot/copilotTestSupport";
import type {CopilotBackend, CopilotOptions, OpenedCopilot} from "../copilot/copilotTestSupport";
import type {Bundle, Reply} from "../test/browserBuild";
import type {ChatTurn, Conversation, ConversationDetail} from "./chatContracts";

type Run = ChatTurn["run"];
type Investigation = NonNullable<Run["result"]>;

let code: Bundle;
beforeAll(async () => { code = await copilotBundle(); }, 120000);

const ledger: Conversation = conversation("c1", "Ledger review", "2026-11-25T09:00:00Z");
const archive: Conversation = conversation("c2", "Archived review", "2026-11-24T09:00:00Z");
const answered: Investigation = {
  summary: "The March ledger lists two transfers to Harbor Freight. The second transfer has no matching invoice in the ledger.",
  findings: [
    {statement: "Two transfers reached Harbor Freight in March.", kind: "source_assertion", citations: [
      {evidence_id: "E1", locator: "Ledger line 4", quote: "Transfer to Harbor Freight 4,000"},
      {evidence_id: "E2", locator: "Ledger line 9", quote: "Transfer to Harbor Freight 2,500"}]},
    {statement: "No invoice matches the second transfer.", kind: "hypothesis", citations: [
      {evidence_id: "E2", locator: "Ledger line 9", quote: "Transfer to Harbor Freight 2,500"}]},
  ],
  alternatives: [], gaps: [], next_steps: [], abstained: false,
};
const answeredText = "Answer ready. The March ledger lists two transfers to Harbor Freight. 2 sources.";
const abstained: Investigation = {summary: "No matching nonblank source excerpts found. No AI inference performed.",
  findings: [], alternatives: [], gaps: ["These excerpts require human interpretation."], next_steps: [], abstained: true};

function turn(sequence: number, status: Run["status"], result: Investigation | null = status === "completed" ? answered : null): ChatTurn {
  const base = completedTurn({id: `t${sequence}`, sequence, question: `Question ${sequence}: which transfers lack an invoice?`,
    mode: "evidence_search", status});
  return {...base, run: {...base.run, result, error: status === "failed" ? "The worker stopped." : null}};
}
const completed = (count: number) => Array.from({length: count}, (_, index) => turn(index + 1, "completed"));
const detail = (of: Conversation, turns: readonly (ChatTurn | ReturnType<typeof hiddenTurn>)[], lastSequence?: number):
  ConversationDetail => ({conversation: of, turns: [...turns], last_sequence: lastSequence ?? turns.at(-1)?.sequence ?? 0});

const ANNOUNCER = 'p[role="status"][aria-live="polite"][aria-atomic="true"]';
const revealAnnouncer = `${ANNOUNCER}{position:static!important;width:auto!important;height:auto!important;margin:0 0 8px!important;
  clip-path:none!important;overflow:visible!important;white-space:normal!important;outline:2px dashed currentColor}`;
const DETAIL = /^\/api\/conversations\/(?!search$)[^/]+$/;

type Gate = {reads: number; fail: boolean; hold: boolean; release: () => void; backend: CopilotBackend | null};

function gated(gate: Gate) {
  return (path: string, request: Request): Reply | Promise<Reply> | undefined => {
    if (request.method() !== "GET" || !DETAIL.test(path)) return undefined;
    gate.reads += 1;
    if (gate.fail) return {status: 503, json: {detail: "Conversation temporarily unavailable"}};
    if (!gate.hold) return undefined;
    const id = decodeURIComponent(path.split("/").at(-1) ?? "");
    return new Promise<Reply>(resolve => { gate.release = () => resolve({json: structuredClone(gate.backend?.details.get(id))}); });
  };
}

async function capture(page: Page, name: string, style?: string) {
  const directory: unknown = import.meta.env.ASSISTANT_REVIEW_CAPTURE_DIR;
  if (typeof directory === "string" && directory) await page.screenshot({path: `${directory}/${name}.png`, ...(style ? {style} : {})});
}

type View = OpenedCopilot & {
  readonly gate: Gate; readonly feed: Locator; readonly transcript: Locator; readonly box: Locator; readonly announcer: Locator;
  readonly articles: Locator; readonly title: (text: string) => Locator;
  readonly change: (next: ConversationDetail) => Promise<void>; readonly poll: () => Promise<void>;
  readonly frames: () => Promise<void>; readonly switchTo: (title: string) => Promise<void>;
  readonly setHidden: (hidden: boolean) => Promise<void>; readonly close: () => Promise<void>;
};

async function openTranscript(details: readonly ConversationDetail[], options: CopilotOptions = {}): Promise<View> {
  const gate: Gate = {reads: 0, fail: false, hold: false, release: () => {}, backend: null};
  const opened = await openCoPilot(code, "cara", "/", {sourceLabels: {E1: null, E2: null}, ...options, conversations: details,
    overrides: gated(gate)});
  gate.backend = opened.backend;
  const {page, pane} = opened;
  const feed = pane.getByRole("feed", {name: "Conversation turns"});
  const title = (text: string) => pane.getByRole("heading", {level: 3, name: text, exact: true});
  await browserExpect(title(details[0]?.conversation.title ?? "New conversation")).toBeVisible({timeout: 10000});
  await browserExpect.poll(() => gate.reads, {timeout: 10000}).toBeGreaterThan(0);
  const poll = async () => {
    const before = gate.reads;
    await browserExpect.poll(() => gate.reads, {timeout: 6000}).toBeGreaterThan(before);
  };
  return {
    ...opened, gate, feed, title, poll,
    transcript: pane.locator(".chat-transcript"),
    box: composer(page),
    announcer: page.locator(ANNOUNCER),
    articles: feed.locator(":scope > article"),
    async change(next) {
      const rows = opened.backend.conversations, index = rows.findIndex(row => row.id === next.conversation.id);
      if (index >= 0) rows[index] = next.conversation;
      opened.backend.details.set(next.conversation.id, structuredClone(next));
      await poll();
    },
    frames: () => page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())))),
    async switchTo(name) {
      await pane.getByRole("button", {name: "Conversations", exact: true}).click();
      await pane.getByRole("button", {name: `Open conversation ${name}`, exact: true}).click();
      await browserExpect(title(name)).toBeVisible();
    },
    async setHidden(hidden) {
      await page.evaluate(value => {
        Object.defineProperty(document, "hidden", {configurable: true, value});
        document.dispatchEvent(new Event("visibilitychange"));
      }, hidden);
    },
    close: async () => { await opened.browser.close(); expect(opened.errors).toEqual([]); },
  };
}

const outsideFeed = (target: Locator) => target.evaluate(element => element.closest("[role=feed]") === null);
const paneScroll = (pane: Locator) => pane.evaluate(element => [element.querySelector(":scope > div:last-child")?.scrollTop,
  element.querySelector('section[aria-label="Co-pilot conversation"]')?.scrollTop]);
const newestEdges = (transcript: Locator) => transcript.evaluate(element => {
  const newest = element.querySelector("[role=feed] > article:last-child")?.getBoundingClientRect(), view = element.getBoundingClientRect();
  return newest ? {startVisible: newest.top >= view.top - 1 && newest.top < view.bottom, endVisible: newest.bottom <= view.bottom + 1} : null;
});
const watch = (target: Locator, name: string, attribute?: string) => target.evaluate((element, [key, only]) => {
  const values: (string | null)[] = [];
  const observer = new MutationObserver(() => values.push(only ? element.getAttribute(only) : element.textContent ?? ""));
  observer.observe(element, only ? {attributeFilter: [only]} : {childList: true, characterData: true, subtree: true});
  Object.assign(window, {[key as string]: values});
}, [name, attribute ?? ""] as const);
const watched = (page: Page, name: string) => page.evaluate(key => Reflect.get(window, key), name);

describe.sequential("assistant transcript feed", () => {
  it("holds every turn in one labelled feed of positioned, headed articles", async () => {
    // Given a conversation of two answered turns and a queued one.
    const view = await openTranscript([detail(ledger, [...completed(2), turn(3, "queued")])]);
    try {
      const {pane, feed, transcript, articles, announcer} = view;
      // Then every turn is an article of one labelled feed, positioned and headed by its turn number.
      await browserExpect(feed).toHaveCount(1);
      await browserExpect(articles).toHaveCount(3);
      expect(await feed.evaluate(element => [...element.children].map(child => child.tagName))).toEqual(["ARTICLE", "ARTICLE", "ARTICLE"]);
      for (const index of [0, 1, 2]) {
        const article = articles.nth(index);
        await browserExpect(article).toHaveAttribute("aria-posinset", String(index + 1));
        await browserExpect(article).toHaveAttribute("aria-setsize", "3");
        await browserExpect(article).toHaveAccessibleName(`Turn ${index + 1}`);
        expect(await article.evaluate(element => {
          const label = document.getElementById(element.getAttribute("aria-labelledby") ?? "");
          return {heading: /^H[1-6]$/.test(label?.tagName ?? ""), inside: label !== null && element.contains(label), text: label?.textContent};
        })).toEqual({heading: true, inside: true, text: `Turn ${index + 1}`});
      }
      // And the keyboard hint describes the feed from outside it, visually hidden.
      expect(await feed.evaluate(element => {
        const hint = document.getElementById(element.getAttribute("aria-describedby") ?? ""), box = hint?.getBoundingClientRect();
        return {text: hint?.textContent, outside: hint !== null && !element.contains(hint), hidden: box !== undefined && box.width <= 1 && box.height <= 1};
      })).toEqual({text: "Page Up and Page Down move between turns.", outside: true, hidden: true});
      expect(await feed.getAttribute("aria-live")).toBeNull();
      await browserExpect(pane.locator("[role=log]")).toHaveCount(0);
      expect(await transcript.getAttribute("tabindex")).toBeNull();
      await browserExpect(feed.locator("[role=status], [role=alert]")).toHaveCount(0);
      // And the only polite announcer of the co-pilot is empty and outside the feed and the pane.
      await browserExpect(pane.locator('[aria-live]:not([aria-live="off"])')).toHaveCount(0);
      await browserExpect(announcer).toHaveCount(1);
      await browserExpect(announcer).toHaveText("");
      expect(await outsideFeed(announcer)).toBe(true);
    } finally { await view.close(); }
  }, 60000);

  it("keeps the empty state, loading text and conversation error outside the feed", async () => {
    // Given an empty conversation and an archived one with two turns.
    const view = await openTranscript([detail(ledger, []), detail(archive, completed(2))]);
    try {
      const {pane, feed, gate, articles} = view;
      // Then the empty conversation shows the empty state and no feed.
      await browserExpect(pane.getByRole("heading", {name: "Ask about what you see"})).toBeVisible();
      await browserExpect(feed).toHaveCount(0);
      // When the archived conversation is opened and the page is hidden and shown again while its read is held.
      await view.switchTo(archive.title);
      await browserExpect(articles).toHaveCount(2);
      gate.hold = true;
      await view.setHidden(true);
      await view.setHidden(false);
      // Then the loading text shows outside the feed, which keeps its articles.
      const loading = pane.getByText("Loading your conversation…");
      await browserExpect(loading).toBeVisible();
      await browserExpect(articles).toHaveCount(2);
      expect(await outsideFeed(loading)).toBe(true);
      gate.hold = false;
      gate.release();
      await browserExpect(loading).toHaveCount(0);
      // When a later poll fails.
      gate.fail = true;
      await view.poll();
      // Then the error shows outside the feed, which keeps its articles.
      const alert = pane.getByRole("alert");
      await browserExpect(alert).toHaveText("Conversation temporarily unavailable");
      expect(await outsideFeed(alert)).toBe(true);
      await browserExpect(articles).toHaveCount(2);
    } finally { await view.close(); }
  }, 60000);

  it("moves focus and the single Tab stop between articles, and leaves the feed with Control+End and Control+Home", async () => {
    // Given three answered turns.
    const view = await openTranscript([detail(ledger, completed(3))]);
    try {
      const {page, pane, articles, box} = view;
      const stops = () => articles.evaluateAll(items => items.map(item => item.getAttribute("tabindex")));
      await browserExpect(articles).toHaveCount(3);
      // Then only the newest article is a Tab stop.
      expect(await stops()).toEqual(["-1", "-1", "0"]);
      // When Page Up is pressed from the newest article.
      await articles.nth(2).focus();
      await page.keyboard.press("PageUp");
      // Then the previous article takes focus and the Tab stop, scrolling only the transcript.
      await browserExpect(articles.nth(1)).toBeFocused();
      await browserExpect(articles.nth(1)).toBeInViewport();
      expect(await paneScroll(pane)).toEqual([0, 0]);
      expect(await stops()).toEqual(["-1", "0", "-1"]);
      await capture(page, "keyboard-focus-turn-2");
      // And Page Up stops at the first article.
      await page.keyboard.press("PageUp");
      await browserExpect(articles.nth(0)).toBeFocused();
      await page.keyboard.press("PageUp");
      await browserExpect(articles.nth(0)).toBeFocused();
      expect(await stops()).toEqual(["0", "-1", "-1"]);
      // When Page Down is pressed from a button inside the first article.
      await articles.nth(0).getByRole("button", {name: "Draft task from these sources"}).first().focus();
      await page.keyboard.press("PageDown");
      // Then the next article takes focus.
      await browserExpect(articles.nth(1)).toBeFocused();
      expect(await stops()).toEqual(["-1", "0", "-1"]);
      // And Control+End leaves for the composer, Control+Home for the Conversations button.
      await page.keyboard.press("Control+End");
      await browserExpect(box).toBeFocused();
      await articles.nth(1).focus();
      await page.keyboard.press("Control+Home");
      await browserExpect(pane.getByRole("button", {name: "Conversations", exact: true})).toBeFocused();
      expect(await stops()).toEqual(["-1", "0", "-1"]);
    } finally { await view.close(); }
  }, 60000);

  it("marks the feed busy only while a snapshot that changes the articles renders", async () => {
    // Given an answered turn and a queued one.
    const view = await openTranscript([detail(ledger, [...completed(1), turn(2, "queued")])]);
    try {
      const {page, feed, articles} = view;
      await browserExpect(articles).toHaveCount(2);
      await view.frames();
      await browserExpect(feed).toHaveAttribute("aria-busy", "false");
      // When a poll changes the queued turn to running.
      await watch(feed, "busyValues", "aria-busy");
      await view.change(detail(ledger, [...completed(1), turn(2, "running")]));
      await browserExpect(articles.nth(1).locator(".chat-status")).toHaveText("Investigating");
      await view.frames();
      // Then the feed was busy while that snapshot rendered, and is not busy now.
      expect(await watched(page, "busyValues")).toEqual(["true", "false"]);
      await browserExpect(feed).toHaveAttribute("aria-busy", "false");
      // When a poll renames the conversation without changing its turns.
      await watch(feed, "busyValues", "aria-busy");
      const renamed = {...ledger, title: "Ledger review · renamed"};
      await view.change(detail(renamed, [...completed(1), turn(2, "running")]));
      await browserExpect(view.title(renamed.title)).toBeVisible();
      await view.frames();
      // Then the feed never became busy.
      expect(await watched(page, "busyValues")).toEqual([]);
    } finally { await view.close(); }
  }, 60000);

  it.each([
    {outcome: "completed with an answer", latest: turn(3, "completed"), text: answeredText},
    {outcome: "abstained", latest: turn(3, "completed", abstained), text: "No supported answer."},
    {outcome: "failed", latest: turn(3, "failed"), text: "Investigation failed."},
    {outcome: "cancelled", latest: turn(3, "cancelled"), text: "Investigation stopped."},
  ])("announces a turn that ends $outcome once, politely, without moving focus", async ({outcome, latest, text}) => {
    // Given two answered turns and a queued one, with a draft in the composer.
    const view = await openTranscript([detail(ledger, [...completed(2), turn(3, "queued")])]);
    try {
      const {page, pane, feed, box, announcer, articles} = view;
      await browserExpect(articles).toHaveCount(3);
      await browserExpect(announcer).toHaveText("");
      await box.fill("Draft follow-up question");
      // When the turn starts running.
      await view.change(detail(ledger, [...completed(2), turn(3, "running")]));
      await browserExpect(articles.nth(2).locator(".chat-status")).toHaveText("Investigating");
      // Then nothing is announced.
      await browserExpect(announcer).toHaveText("");
      // When the turn ends.
      await view.change(detail(ledger, [...completed(2), latest]));
      // Then its outcome is announced once, outside the feed and the pane, and focus and the draft stay.
      await browserExpect(announcer).toHaveText(text);
      await browserExpect(box).toBeFocused();
      await browserExpect(box).toHaveValue("Draft follow-up question");
      await browserExpect(announcer).toHaveCount(1);
      await browserExpect(pane.locator('[aria-live]:not([aria-live="off"])')).toHaveCount(0);
      expect(await outsideFeed(announcer)).toBe(true);
      await browserExpect(feed.locator("[role=status], [role=alert]")).toHaveCount(0);
      if (outcome === "failed") await browserExpect(feed.locator(".error")).toHaveText("The worker stopped.");
      if (outcome === "completed with an answer") {
        await view.frames();
        await capture(page, "feed-complete");
        await capture(page, "feed-complete-announcer-revealed", revealAnnouncer);
      }
      // When a later poll only renames the conversation.
      await watch(announcer, "announcerChanges");
      const renamed = {...ledger, title: "Ledger review · renamed"};
      await view.change(detail(renamed, [...completed(2), latest]));
      await browserExpect(view.title(renamed.title)).toBeVisible();
      // Then the announcement is not repeated.
      await browserExpect(announcer).toHaveText(text);
      expect(await watched(page, "announcerChanges")).toEqual([]);
    } finally { await view.close(); }
  }, 60000);

  it("announces nothing for turns already finished at load or after switching conversations", async () => {
    // Given a conversation whose last turn already failed, and an archived one with a running turn.
    const view = await openTranscript([detail(ledger, [...completed(1), turn(2, "failed")]),
      detail(archive, [...completed(1), turn(2, "running")])]);
    try {
      const {announcer, articles} = view;
      const status = articles.nth(1).locator(".chat-status");
      await browserExpect(status).toHaveText("Failed");
      // When a poll only renames the conversation.
      const renamed = {...ledger, title: "Ledger review · renamed"};
      await view.change(detail(renamed, [...completed(1), turn(2, "failed")]));
      await browserExpect(view.title(renamed.title)).toBeVisible();
      // Then the failure that was there at load is not announced.
      await browserExpect(announcer).toHaveText("");
      // When the archived conversation is opened, and its running turn completes.
      await view.switchTo(archive.title);
      await browserExpect(status).toHaveText("Investigating");
      await browserExpect(announcer).toHaveText("");
      await view.change(detail(archive, [...completed(1), turn(2, "completed")]));
      // Then only that completion is announced.
      await browserExpect(announcer).toHaveText(answeredText);
      // And switching back and forth announces nothing.
      await view.switchTo(renamed.title);
      await browserExpect(status).toHaveText("Failed");
      await browserExpect(announcer).toHaveText("");
      await view.switchTo(archive.title);
      await browserExpect(status).toHaveText("Complete");
      await browserExpect(announcer).toHaveText("");
    } finally { await view.close(); }
  }, 60000);

  it("announces nothing when turns hidden by access rules reappear, then announces the next new turn", async () => {
    // Given turns 3 to 5 hidden from the reader, who later regains access to them.
    const view = await openTranscript([detail(ledger, [...completed(2), hiddenTurn("t3", 3), hiddenTurn("t4", 4), hiddenTurn("t5", 5)])]);
    try {
      const {page, pane, announcer, articles} = view;
      await browserExpect(articles).toHaveCount(5);
      await watch(announcer, "announcerChanges");
      // When they reappear, already finished, and then a new turn finishes.
      await view.change(detail(ledger, completed(5)));
      await browserExpect(articles.nth(2)).toContainText("Question 3");
      await browserExpect(articles).toHaveCount(5);
      await view.frames();
      await browserExpect(pane.getByRole("button", {name: "Latest answer"})).toHaveCount(0);
      await view.change(detail(ledger, [...completed(5), turn(6, "failed")]));
      await browserExpect(articles).toHaveCount(6);
      // Then only the new turn is announced.
      await browserExpect(announcer).toHaveText("Investigation failed.");
      expect(await watched(page, "announcerChanges")).toEqual(["Investigation failed."]);
    } finally { await view.close(); }
  }, 60000);

  it("offers Latest answer when a turn completes out of view and jumps to that article on click", async () => {
    // Given four answered turns and a running fifth one out of view, with focus in the composer.
    const view = await openTranscript([detail(ledger, [...completed(4), turn(5, "running")])]);
    try {
      const {page, pane, transcript, box, articles} = view;
      const latest = pane.getByRole("button", {name: "Latest answer"});
      await browserExpect(articles).toHaveCount(5);
      expect(await newestEdges(transcript)).toEqual({startVisible: false, endVisible: false});
      await box.focus();
      // When the fifth turn completes.
      await view.change(detail(ledger, completed(5)));
      // Then Latest answer is offered outside the feed and focus stays where it was.
      await browserExpect(latest).toBeVisible();
      await browserExpect(latest).toHaveText("Latest answer ↓");
      expect(await latest.evaluate(element => element.tagName)).toBe("BUTTON");
      expect(await outsideFeed(latest)).toBe(true);
      await browserExpect(box).toBeFocused();
      await view.frames();
      await capture(page, "latest-answer-button");
      // When it is clicked.
      await latest.click();
      // Then the newest article takes focus and the Tab stop, scrolled into view inside the transcript only.
      await browserExpect(articles.nth(4)).toBeFocused();
      await browserExpect(articles.nth(4)).toHaveAttribute("tabindex", "0");
      expect((await newestEdges(transcript))?.startVisible).toBe(true);
      expect(await paneScroll(pane)).toEqual([0, 0]);
      await browserExpect(view.title(ledger.title)).toBeInViewport();
      await browserExpect(latest).toHaveCount(0);
    } finally { await view.close(); }
  }, 60000);

  it("drops Latest answer when the conversation changes", async () => {
    // Given Latest answer offered in a conversation.
    const view = await openTranscript([detail(ledger, [...completed(4), turn(5, "running")]), detail(archive, completed(1))]);
    try {
      const {pane, articles} = view;
      const latest = pane.getByRole("button", {name: "Latest answer"});
      await view.change(detail(ledger, completed(5)));
      await browserExpect(latest).toBeVisible();
      // When another conversation is opened, and then the first one again.
      await view.switchTo(archive.title);
      await browserExpect(articles).toHaveCount(1);
      // Then Latest answer is gone in both.
      await browserExpect(latest).toHaveCount(0);
      await view.switchTo(ledger.title);
      await browserExpect(articles).toHaveCount(5);
      await browserExpect(latest).toHaveCount(0);
    } finally { await view.close(); }
  }, 60000);

  it("hides Latest answer once the newest article's end is visible", async () => {
    // Given Latest answer offered, with focus in the composer.
    const view = await openTranscript([detail(ledger, [...completed(4), turn(5, "running")])]);
    try {
      const {pane, transcript, box} = view;
      const latest = pane.getByRole("button", {name: "Latest answer"});
      await box.focus();
      await view.change(detail(ledger, completed(5)));
      await browserExpect(latest).toBeVisible();
      // When the transcript is scrolled to its end.
      await transcript.evaluate(element => { element.scrollTop = element.scrollHeight; });
      // Then Latest answer goes and focus stays.
      await browserExpect(latest).toHaveCount(0);
      expect((await newestEdges(transcript))?.endVisible).toBe(true);
      await browserExpect(box).toBeFocused();
    } finally { await view.close(); }
  }, 60000);

  it("does not offer Latest answer when the newest article is already in view", async () => {
    // Given one running turn on a tall screen.
    const view = await openTranscript([detail(ledger, [turn(1, "running")])]);
    try {
      const {page, pane, transcript, announcer} = view;
      // The finished turn, with its Edit question and Run again row, must fit the transcript as it finishes.
      await page.setViewportSize({width: 1280, height: 1200});
      // When it completes without a supported answer.
      await view.change(detail(ledger, [turn(1, "completed", {...abstained, gaps: []})]));
      await browserExpect(announcer).toHaveText("No supported answer.");
      // Then its end is in view and Latest answer is not offered.
      expect((await newestEdges(transcript))?.endVisible).toBe(true);
      await browserExpect(pane.getByRole("button", {name: "Latest answer"})).toHaveCount(0);
    } finally { await view.close(); }
  }, 60000);
});

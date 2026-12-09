import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, openPage, origin} from "../test/browserBuild";
import type {Bundle, Reply, Sent} from "../test/browserBuild";
import {feedEntry, HIGHER, queueItems, reviewWorkspace, screenLocation, screenPath, screensApi, screensEntry, SELF,
  settleReview} from "../dashboard/screensTestSupport";
import type {ScreenWho} from "../dashboard/screensTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(screensEntry); }, 60000);

type Options = NonNullable<Parameters<typeof screensApi>[0]>;

async function openReview(path: string, options: Options = {}, who: ScreenWho = "ben") {
  const api = screensApi(options);
  const opened = await openPage(code, api.reply, {path: screenPath(path, who), width: 1280, height: 800,
    colorScheme: "dark"});
  return {...opened, log: api.log};
}

const NOT_PENDING = "This proposal isn't pending any more, or you can't open it.";
const DETAILS_FAILED = "Unable to load the proposal details. Check your connection and try again.";
const QUEUE_FAILED = "Unable to load the review queue. Check your connection and try again.";
const LOOKUP = "tab=all&offset=0&limit=100";
const rows = (page: Page) => page.locator('ul[aria-label="Proposals"] > li');
const drawer = (page: Page) => page.getByRole("complementary", {name: "Proposal details"});
const button = (page: Page, name: string) => drawer(page).getByRole("button", {name, exact: true});
const openRow = (page: Page, title: string) =>
  page.getByRole("button", {name: `Open proposal ${title}`, exact: true}).click();
const tab = (page: Page, name: string) => page.getByRole("tab", {name, exact: true});
const decisions = (sent: readonly Sent[]) => sent.filter(item => item.method === "POST" && item.path.endsWith("/review"));
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
const withItem = (id: keyof typeof queueItems, value: object) => ({...(queueItems[id] as object), ...value});
const queue = (tabName: string, items: readonly unknown[]): Reply => ({json: {tab: tabName, items, next_offset: null}});

function deferred(): {readonly promise: Promise<Reply>; readonly resolve: (reply: Reply) => void} {
  let resolve: (reply: Reply) => void = () => undefined;
  const promise = new Promise<Reply>(done => { resolve = done; });
  return {promise, resolve};
}

const events = (entry: unknown): Reply => ({contentType: "text/event-stream",
  body: `event: change\ndata: ${JSON.stringify(entry)}\n\nevent: reconnect\ndata: {}\n\n`});

// The queues as the server lists them, less what has been decided.
function decidingQueue() {
  const decided = new Set<string>();
  const lists: Readonly<Record<string, readonly (keyof typeof queueItems)[]>> = {awaiting: ["q1"], mine: ["q1", "q2"],
    all: ["q1", "q2", "q3", "q4", "q5"]};
  return {decided, queue: (tabName: string): Reply =>
    queue(tabName, (lists[tabName] ?? []).filter(id => !decided.has(id)).map(id => queueItems[id]))};
}

describe("the review drawer", () => {
  it("opens a proposal with its changes, citation, source date and the proposer's Team label", async () => {
    // Given ben on the awaiting tab.
    const {browser, page, errors, log} = await openReview("/review");
    try {
      await browserExpect(rows(page)).toHaveCount(1);
      await settleReview(log);
      // When he opens the proposal.
      await openRow(page, "Tan Wei Ming uses +65 8777 8888");
      // Then the URL names it and the drawer shows its details.
      await browserExpect.poll(() => screenLocation(page)).toBe("/review?proposal=q1");
      const details = drawer(page);
      await browserExpect(details.getByRole("heading", {level: 2, name: "Tan Wei Ming uses +65 8777 8888"})).toBeVisible();
      await browserExpect(details.getByText("Proposed by ana · Intel unit Singapore APAC (T0003)", {exact: true}))
        .toBeVisible();
      await browserExpect(details.getByText("Source date: 2026-11-01", {exact: true})).toBeVisible();
      await browserExpect(details.getByText("On approval", {exact: true})).toBeVisible();
      await browserExpect(details.getByText("Link Tan Wei Ming → +65 8777 8888 as USES", {exact: true})).toBeVisible();
      await browserExpect(details.locator("blockquote")).toHaveText("seen using +65 8777 8888");
      await browserExpect(details.getByRole("link", {name: "Open source document", exact: true}))
        .toHaveAttribute("href", "/sources/JD-TEXT-t1");
      // And the cited sources are listed by title.
      await browserExpect(details.getByText("Sources cited", {exact: true})).toBeVisible();
      await browserExpect(details.getByRole("link", {name: "Open source document Surveillance log 12", exact: true}))
        .toHaveAttribute("href", "/sources/JD-TEXT-t1");
      // And he may approve or reject it.
      await browserExpect(button(page, "Approve")).toBeEnabled();
      await browserExpect(button(page, "Reject")).toBeEnabled();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("approves after one click, says so, and the proposal leaves every tab", async () => {
    // Given ben with q1 open, and a server whose queues drop what was decided.
    const lists = decidingQueue();
    const {browser, page, errors, log, sent} = await openReview("/review?proposal=q1", {queue: lists.queue,
      review: (id, body) => { lists.decided.add(id); return {json: {id, status: (body as {decision: string}).decision}}; }});
    try {
      await browserExpect(button(page, "Approve")).toBeEnabled();
      await settleReview(log);
      // When he approves it.
      await button(page, "Approve").click();
      // Then one decision is sent and he is told.
      await browserExpect(page.getByText("Proposal approved", {exact: true})).toBeVisible();
      expect(decisions(sent)).toEqual([{method: "POST", path: "/api/proposals/q1/review", body: {decision: "approved"}}]);
      expect(log.reviews).toEqual([{id: "q1", body: {decision: "approved"}}]);
      // And the drawer closes and the proposal leaves the list.
      await browserExpect(drawer(page)).toHaveCount(0);
      await browserExpect.poll(() => screenLocation(page)).toBe("/review");
      await browserExpect(page.locator('[data-proposal-id="q1"]')).toHaveCount(0);
      // And no other tab lists it.
      for (const name of ["All visible", "My proposals"]) {
        await tab(page, name).click();
        await browserExpect(rows(page).first()).toBeVisible();
        await browserExpect(page.locator('[data-proposal-id="q1"]')).toHaveCount(0);
      }
      expect(decisions(sent)).toHaveLength(1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("rejects the same way", async () => {
    // Given ben with q1 open.
    const lists = decidingQueue();
    const {browser, page, errors, log, sent} = await openReview("/review?proposal=q1", {queue: lists.queue,
      review: (id, body) => { lists.decided.add(id); return {json: {id, status: (body as {decision: string}).decision}}; }});
    try {
      await browserExpect(button(page, "Reject")).toBeEnabled();
      await settleReview(log);
      // When he rejects it.
      await button(page, "Reject").click();
      // Then one rejection is sent, he is told, and the proposal leaves the list.
      await browserExpect(page.getByText("Proposal rejected", {exact: true})).toBeVisible();
      expect(decisions(sent)).toEqual([{method: "POST", path: "/api/proposals/q1/review", body: {decision: "rejected"}}]);
      await browserExpect(drawer(page)).toHaveCount(0);
      await browserExpect(page.locator('[data-proposal-id="q1"]')).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows a disabled Approve with the exact reason and no Reject to a reader who can't approve", async () => {
    // Given vic on All visible, where the server says a higher Team must approve qx.
    const vic = await openReview("/review?tab=all", {queue: tabName => queue(tabName, [queueItems.qx])}, "vic");
    try {
      const {page, log, sent} = vic;
      await browserExpect(rows(page)).toHaveCount(1);
      await settleReview(log);
      // When he opens it.
      await openRow(page, "Not yours to approve");
      // Then Approve is disabled and there is no Reject.
      const approve = button(page, "Approve");
      await browserExpect(approve).toBeDisabled();
      await browserExpect(approve).toHaveAttribute("aria-disabled", "true");
      await browserExpect(button(page, "Reject")).toHaveCount(0);
      // And its tooltip gives the server's reason exactly.
      await approve.hover();
      await browserExpect(page.locator('[data-slot="tooltip-content"]')).toHaveText(HIGHER);
      // And clicking it anyway sends nothing.
      await approve.click({force: true});
      await sleep(500);
      expect(decisions(sent)).toEqual([]);
      expect(vic.errors).toEqual([]);
    } finally { await vic.browser.close(); }
    // Given ana on My proposals, where the server says she proposed q1 herself.
    const ana = await openReview("/review?tab=mine",
      {queue: tabName => queue(tabName, [withItem("q1", {can_approve: false, reason: SELF})])}, "ana");
    try {
      const {page, log, sent} = ana;
      await browserExpect(rows(page)).toHaveCount(1);
      await settleReview(log);
      await openRow(page, "Tan Wei Ming uses +65 8777 8888");
      // Then the tooltip says so.
      await button(page, "Approve").hover();
      await browserExpect(page.locator('[data-slot="tooltip-content"]')).toHaveText(SELF);
      await browserExpect(button(page, "Reject")).toHaveCount(0);
      expect(decisions(sent)).toEqual([]);
      expect(ana.errors).toEqual([]);
    } finally { await ana.browser.close(); }
  }, 30000);

  it("shows the server's refusal and keeps the proposal pending", async () => {
    // Given ben with a type change he may approve, which the server refuses.
    const refusal = "Another type change was approved first; propose again";
    const {browser, page, errors, log, sent} = await openReview("/review", {
      queue: tabName => queue(tabName, [queueItems.q4]),
      review: () => ({status: 409, json: {detail: refusal}})});
    try {
      await browserExpect(rows(page)).toHaveCount(1);
      await settleReview(log);
      await openRow(page, "Change Shipment");
      // Then the drawer shows the type change, its reason and a way to the schema.
      const details = drawer(page);
      await browserExpect(details.getByText("Type change", {exact: true})).toBeVisible();
      await browserExpect(details.getByText("Change the object type shipment", {exact: true})).toBeVisible();
      await browserExpect(details.getByText("Why: Track incoterms", {exact: true})).toBeVisible();
      await browserExpect(details.getByRole("link", {name: "Open Schema", exact: true}))
        .toHaveAttribute("href", "/schema?tab=types");
      // When he approves it.
      await button(page, "Approve").click();
      // Then the server's sentence shows and the proposal stays open and listed.
      await browserExpect(details.getByRole("alert")).toHaveText(refusal);
      expect(decisions(sent)).toHaveLength(1);
      await browserExpect(page.locator('[data-proposal-id="q4"]')).toHaveCount(1);
      await browserExpect(details).toBeVisible();
      await browserExpect(button(page, "Approve")).toBeEnabled();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows a property choice with the old and new value, the reason and its source date", async () => {
    // Given ben with a property choice a higher Team must approve.
    const {browser, page, errors, log} = await openReview("/review?tab=all",
      {queue: tabName => queue(tabName, [withItem("q2", {can_approve: false, reason: HIGHER})])});
    try {
      await browserExpect(rows(page)).toHaveCount(1);
      await settleReview(log);
      await openRow(page, "Use “Malaysian” for Nationality");
      // Then the drawer shows the property, both values, the reason and the source date.
      const details = drawer(page);
      for (const line of ["nationality for Tan Wei Ming", "Was: Singaporean", "Now: Malaysian",
        "Reason: CNB record is newer", "Source date: 2022-01-01"]) {
        await browserExpect(details.getByText(line, {exact: true})).toBeVisible();
      }
      // And only the disabled Approve is offered.
      await browserExpect(details.getByRole("button", {name: "Approve", exact: true})).toHaveCount(1);
      await browserExpect(button(page, "Approve")).toBeDisabled();
      await browserExpect(button(page, "Reject")).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("names the trigger or answer that drafted a proposal, without conversation or turn ids", async () => {
    // Given ben on All visible.
    const {browser, page, errors, log} = await openReview("/review?tab=all");
    try {
      await browserExpect(rows(page)).toHaveCount(5);
      await settleReview(log);
      // When he opens the trigger's task.
      await openRow(page, "Check the cited manifest");
      // Then the drawer names the trigger and the user it acted for.
      await browserExpect(drawer(page).getByText("Drafted by trigger flag_high_value for reviewer-a", {exact: true}))
        .toBeVisible();
      // When he opens the task drafted from an assistant answer.
      await openRow(page, "Follow up the call");
      // Then the drawer says so, without the conversation or turn.
      await browserExpect(drawer(page).getByText("Drafted from an assistant answer", {exact: true})).toBeVisible();
      const text = await page.locator("body").textContent() ?? "";
      expect(text).not.toContain("conversation-7");
      expect(text).not.toContain("turn-9");
      // When he opens a person's own proposal.
      await openRow(page, "Tan Wei Ming uses +65 8777 8888");
      // Then no drafting line shows.
      await browserExpect(drawer(page).getByRole("heading", {level: 2, name: "Tan Wei Ming uses +65 8777 8888"}))
        .toBeVisible();
      await browserExpect(drawer(page).getByText(/Drafted/)).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("opens a deep-linked proposal from another tab and says when it is no longer pending", async () => {
    // Given ben opening a link to q3 on My proposals, which lists q1 and q2 only.
    const {browser, page, errors, log} = await openReview("/review?tab=mine&proposal=q3");
    try {
      // Then the proposal is looked up among all he can see and opened.
      await browserExpect(drawer(page).getByRole("heading", {level: 2, name: "Check the cited manifest"})).toBeVisible();
      await settleReview(log);
      expect(log.queues).toContain("tab=all&offset=0&limit=100");
      await browserExpect(tab(page, "My proposals")).toHaveAttribute("aria-selected", "true");
      // When he opens a link to a proposal that is no longer pending.
      await page.goto(`${origin}${screenPath("/review?proposal=gone", "ben")}`);
      // Then the drawer says so.
      await browserExpect(drawer(page).getByText(NOT_PENDING, {exact: true})).toBeVisible();
      await settleReview(log);
      // When he closes it.
      await drawer(page).getByRole("button", {name: "Close proposal details", exact: true}).click();
      // Then the drawer goes and the URL drops the proposal.
      await browserExpect(drawer(page)).toHaveCount(0);
      await browserExpect.poll(() => screenLocation(page)).toBe("/review");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("looks a deep-linked proposal up again after a reload and says when it has left the queue", async () => {
    // Given ben on a link to q3 from My proposals, which q3 is not on, and one gated stream answer.
    let decided = false;
    const first = deferred();
    let streams = 0;
    const stream = (): Promise<Reply> => {
      streams += 1;
      return streams === 1 ? first.promise : new Promise<Reply>(() => undefined);
    };
    const lists: Readonly<Record<string, readonly (keyof typeof queueItems)[]>> = {awaiting: ["q1"], mine: ["q1", "q2"]};
    const all = (): readonly (keyof typeof queueItems)[] => decided ? ["q1", "q2"] : ["q1", "q2", "q3"];
    const lister = (tabName: string): Reply =>
      queue(tabName, (tabName === "all" ? all() : lists[tabName] ?? []).map(id => queueItems[id]));
    const {browser, page, errors, log} = await openReview("/review?tab=mine&proposal=q3", {queue: lister, stream});
    try {
      await browserExpect(drawer(page).getByRole("heading", {level: 2, name: "Check the cited manifest"})).toBeVisible();
      await settleReview(log);
      const lookups = () => log.queues.filter(search => search === LOOKUP).length;
      const before = lookups();
      // When q3 is decided elsewhere and the feed reports a workspace change.
      decided = true;
      first.resolve(events(feedEntry("ana", {cause: {kind: "proposal", id: "q3"}, topics: ["workspace"]})));
      // Then the proposal is looked up again and the drawer says it is no longer pending, with no decision buttons.
      await browserExpect(drawer(page).getByText(NOT_PENDING, {exact: true})).toBeVisible({timeout: 5000});
      expect(lookups()).toBeGreaterThan(before);
      await browserExpect(button(page, "Approve")).toHaveCount(0);
      await browserExpect(button(page, "Reject")).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("says the queue could not be loaded when a deep-linked proposal's queue read fails", async () => {
    // Given ben opening a link to q1 on Awaiting while every queue read fails until the test lets it through.
    let failing = true;
    const lister = (tabName: string): Reply => failing ? {status: 500, json: {}}
      : queue(tabName, tabName === "awaiting" ? [queueItems.q1] : [queueItems.q1, queueItems.q2]);
    const {browser, page, errors, log} = await openReview("/review?tab=awaiting&proposal=q1", {queue: lister});
    try {
      // Then the drawer says the queue could not be loaded instead of loading for ever.
      await browserExpect(drawer(page).getByRole("alert")).toHaveText(QUEUE_FAILED, {timeout: 5000});
      await browserExpect(drawer(page).getByText("Loading proposal…", {exact: true})).toHaveCount(0);
      await settleReview(log);
      // When the queue reads again and he clicks Retry beside the list.
      failing = false;
      await page.locator("section").getByRole("button", {name: "Retry", exact: true}).first().click();
      // Then the drawer opens the proposal.
      await browserExpect(drawer(page).getByRole("heading", {level: 2, name: "Tan Wei Ming uses +65 8777 8888"}))
        .toBeVisible();
      await browserExpect(drawer(page).getByRole("alert")).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("reads the workspace once more when it lacks the open proposal, then offers Retry", async () => {
    // Given ben opening q1 while every workspace read lacks q1 until the test adds it back.
    let complete = false;
    const workspace = (): Reply => ({json: complete ? reviewWorkspace : {...(reviewWorkspace as object),
      proposals: (reviewWorkspace as {proposals: {id: string}[]}).proposals.filter(item => item.id !== "q1")}});
    const {browser, page, errors, log} = await openReview("/review?proposal=q1", {workspace});
    try {
      await browserExpect(drawer(page).getByRole("heading", {level: 2, name: "Tan Wei Ming uses +65 8777 8888"}))
        .toBeVisible();
      // Then, after one more read, the drawer says the details could not be loaded and offers Retry.
      await browserExpect(drawer(page).getByRole("alert")).toHaveText(DETAILS_FAILED, {timeout: 5000});
      await settleReview(log);
      const reads = () => log.paths.filter(path => path === "/api/workspace").length;
      const settled = reads();
      await sleep(1500);
      expect(reads()).toBe(settled);
      // When the workspace holds q1 again and he clicks Retry.
      complete = true;
      await drawer(page).getByRole("button", {name: "Retry", exact: true}).click();
      // Then its details show.
      await browserExpect(drawer(page).getByText("Source date: 2026-11-01", {exact: true})).toBeVisible();
      await browserExpect(drawer(page).getByRole("alert")).toHaveCount(0);
      expect(reads()).toBe(settled + 1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

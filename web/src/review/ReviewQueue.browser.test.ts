import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, openPage, origin} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";
import {feedEntry, queueItems, screenLocation, screenPath, screensApi, screensEntry, screenView,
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

const AWAITING = "tab=awaiting&offset=0&limit=50";
const TABS = ["Awaiting my approval", "My proposals", "All visible", "Tasks", "Notes", "Activity log"];
const rows = (page: Page) => page.locator('ul[aria-label="Proposals"] > li');
const tab = (page: Page, name: string) => page.getByRole("tab", {name, exact: true});
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
const page50 = (offset: number, n: number) => Array.from({length: n}, (_, index) =>
  ({...(queueItems.q1 as object), id: `r${offset + index}`, title: `Proposal ${offset + index}`}));
const queue = (tabName: string, items: readonly unknown[], next: number | null = null): Reply =>
  ({json: {tab: tabName, items, next_offset: next}});

function deferred(): {readonly promise: Promise<Reply>; readonly resolve: (reply: Reply) => void} {
  let resolve: (reply: Reply) => void = () => undefined;
  const promise = new Promise<Reply>(done => { resolve = done; });
  return {promise, resolve};
}

const events = (entry: unknown): Reply => ({contentType: "text/event-stream",
  body: `event: change\ndata: ${JSON.stringify(entry)}\n\nevent: reconnect\ndata: {}\n\n`});

describe("the review queue", () => {
  it("shows the six tabs and keeps the tab in the URL", async () => {
    // Given ben on Review.
    const {browser, page, errors, log} = await openReview("/review");
    try {
      await browserExpect(rows(page)).toHaveCount(1);
      await settleReview(log);
      // Then the six tabs show, Awaiting my approval selected, and only that queue was read.
      await browserExpect(page.getByRole("tab")).toHaveText(TABS);
      await browserExpect(tab(page, "Awaiting my approval")).toHaveAttribute("aria-selected", "true");
      expect(log.queues.length).toBeGreaterThan(0);
      expect(log.queues.every(search => search === AWAITING)).toBe(true);
      // When he opens My proposals.
      await tab(page, "My proposals").click();
      // Then the URL names the tab and his proposals are read.
      await browserExpect.poll(() => screenLocation(page)).toBe("/review?tab=mine");
      await browserExpect.poll(() => log.queues.includes("tab=mine&offset=0&limit=50")).toBe(true);
      // When he goes back.
      await page.goBack();
      // Then Awaiting my approval is selected again.
      await browserExpect.poll(() => screenLocation(page)).toBe("/review");
      await browserExpect(tab(page, "Awaiting my approval")).toHaveAttribute("aria-selected", "true");
      // When the URL names an unknown tab.
      await page.goto(`${origin}${screenPath("/review?tab=bogus", "ben")}`);
      // Then Awaiting my approval shows and the URL is left as it is.
      await browserExpect(tab(page, "Awaiting my approval")).toHaveAttribute("aria-selected", "true");
      await settleReview(log);
      expect(await screenLocation(page)).toBe("/review?tab=bogus");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("lists only items ben can approve on the awaiting tab", async () => {
    // Given a server that also lists an item ben can't approve on the awaiting tab.
    const both = [queueItems.q1, queueItems.qx];
    const {browser, page, errors, log} = await openReview("/review", {queue: tabName => queue(tabName, both)});
    try {
      await browserExpect(rows(page).first()).toBeVisible();
      await settleReview(log);
      // Then the awaiting tab lists only the one he can approve.
      await browserExpect(rows(page)).toHaveCount(1);
      await browserExpect(rows(page).first()).toHaveAttribute("data-proposal-id", "q1");
      // When he opens All visible.
      await tab(page, "All visible").click();
      // Then the other item is listed too.
      await browserExpect(page.locator('[data-proposal-id="qx"]')).toHaveAttribute("data-can-approve", "false");
      await browserExpect(rows(page)).toHaveCount(2);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("pages the queue with next_offset", async () => {
    // Given 51 awaiting proposals, 50 on the first page.
    const api = {queue: (tabName: string, offset: number): Reply => offset === 0
      ? queue(tabName, page50(0, 50), 50) : queue(tabName, page50(50, 1))};
    const {browser, page, errors, log} = await openReview("/review", api);
    try {
      await browserExpect(rows(page)).toHaveCount(50);
      const settled = await settleReview(log);
      // When ben loads more proposals.
      await page.getByRole("button", {name: "Load more proposals", exact: true}).click();
      // Then exactly one request asks for the next page, which is appended.
      await browserExpect(rows(page)).toHaveCount(51);
      expect(log.queues.slice(settled)).toEqual(["tab=awaiting&offset=50&limit=50"]);
      await browserExpect(page.getByRole("button", {name: "Load more proposals", exact: true})).toHaveCount(0);
      // And nothing else is requested.
      await sleep(1000);
      await browserExpect(rows(page)).toHaveCount(51);
      expect(log.queues.length).toBe(settled + 1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows each tab's empty state", async () => {
    // Given empty queues.
    const {browser, page, errors, log} = await openReview("/review", {queue: tabName => queue(tabName, [])});
    try {
      // Then each queue tab says it is empty in its own words.
      await browserExpect(page.getByText("Nothing is waiting for your approval.", {exact: true})).toBeVisible();
      await settleReview(log);
      await tab(page, "My proposals").click();
      await browserExpect(page.getByText("You have no pending proposals.", {exact: true})).toBeVisible();
      await tab(page, "All visible").click();
      await browserExpect(page.getByText("No pending proposals you can see.", {exact: true})).toBeVisible();
      await browserExpect(rows(page)).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("registers the review view with the visible proposals' targets and the open proposal", async () => {
    // Given ben on All visible, listing the link and the property proposals on Tan Wei Ming.
    const two = [queueItems.q1, queueItems.q2];
    const {browser, page, errors, log} = await openReview("/review?tab=all", {queue: tabName => queue(tabName, two)});
    try {
      await browserExpect(rows(page)).toHaveCount(2);
      await settleReview(log);
      // Then the view names their objects and no open proposal.
      const named = async () => {
        const view = await screenView(page) as {object_ids: string[]; focus_id: string | null; view: string} | null;
        return view && {view: view.view, object_ids: view.object_ids, focus_id: view.focus_id};
      };
      await browserExpect.poll(named, {timeout: 2000})
        .toEqual({view: "review", object_ids: ["p01", "ph1"], focus_id: null});
      // When he opens q1.
      await page.getByRole("button", {name: "Open proposal Tan Wei Ming uses +65 8777 8888", exact: true}).click();
      // Then the view focuses it.
      await browserExpect.poll(named, {timeout: 2000})
        .toEqual({view: "review", object_ids: ["p01", "ph1"], focus_id: "q1"});
      // When he opens Tasks.
      await tab(page, "Tasks").click();
      // Then the view names nothing.
      await browserExpect.poll(named, {timeout: 2000}).toEqual({view: "review", object_ids: [], focus_id: null});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("reloads the queue once when the change feed reports a workspace change, and not for other topics", async () => {
    // Given a queue that lists q1 until the test empties it, and two gated stream answers.
    let emptied = false;
    const first = deferred(), second = deferred();
    let streams = 0;
    const stream = (): Promise<Reply> => {
      streams += 1;
      if (streams === 1) return first.promise;
      if (streams === 2) return second.promise;
      return new Promise<Reply>(() => undefined);
    };
    const {browser, page, errors, log} = await openReview("/review",
      {queue: tabName => queue(tabName, emptied ? [] : [queueItems.q1]), stream});
    try {
      await browserExpect(rows(page)).toHaveCount(1);
      const settled = await settleReview(log);
      expect(settled).toBeGreaterThanOrEqual(1);
      // When the proposal is decided elsewhere and the feed reports a workspace change.
      emptied = true;
      first.resolve(events(feedEntry("ana", {cause: {kind: "proposal", id: "q9"}, topics: ["workspace"]})));
      // Then the queue is read once more and q1 leaves the list.
      await browserExpect.poll(() => log.queues.length, {timeout: 2000}).toBe(settled + 1);
      expect(log.queues.at(-1)).toBe(AWAITING);
      await browserExpect(rows(page)).toHaveCount(0);
      await browserExpect(page.getByText("Nothing is waiting for your approval.", {exact: true})).toBeVisible();
      await sleep(1000);
      expect(log.queues.length).toBe(settled + 1);
      // When the feed reports a change to records only.
      await browserExpect.poll(() => log.streams.length, {timeout: 5000}).toBeGreaterThanOrEqual(2);
      second.resolve(events(feedEntry("ana", {cause: {kind: "dataset_revision", id: "R2"}, topics: ["records"]})));
      // Then nothing is reloaded.
      await sleep(1500);
      expect(log.queues.length).toBe(settled + 1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, openPage} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";
import {feedEntry, screenPath, screensApi, screensEntry} from "./screensTestSupport";
import type {ScreensLog} from "./screensTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(screensEntry); }, 60000);

type Options = NonNullable<Parameters<typeof screensApi>[0]>;

async function openActivity(options: Options) {
  const api = screensApi(options);
  const opened = await openPage(code, api.reply, {path: screenPath("/", "ben"), width: 1280, height: 800,
    colorScheme: "dark"});
  return {...opened, log: api.log};
}

const section = (page: Page) => page.getByRole("region", {name: "Recent activity"});
const rows = (page: Page) => page.locator('ol[aria-label="Recent activity entries"] > li');
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

const approval = (records: readonly object[]) => feedEntry("ben", {cause: {kind: "proposal", id: "p1"}, records,
  topics: ["records", "workspace"]});
const live = feedEntry("live-reviewer", {cause: {kind: "trigger", id: "T1"}, topics: ["triggers"]});
const events = (entry: unknown) =>
  `event: change\ndata: ${JSON.stringify(entry)}\n\nevent: reconnect\ndata: {}\n\n`;

// The first stream answers once both history reads (mount and restart) are in; later ones never answer.
function streamAfterHistory(log: () => ScreensLog) {
  let streams = 0;
  return async (): Promise<Reply> => {
    if (streams++ > 0) return new Promise<Reply>(() => undefined);
    while (log().befores.length < 2) await sleep(50);
    await sleep(300);
    return {body: events(live), contentType: "text/event-stream"};
  };
}

describe("the dashboard's recent activity", () => {
  it("lists history newest first, prepends a live entry once and pages older entries", async () => {
    // Given two history entries with an older page behind them, and one live entry after them.
    let log: ScreensLog | undefined;
    const history = (before: string): Reply => before === "head"
      ? {json: {entries: [approval([{kind: "object", id: "S001", operation: "updated"},
        {kind: "link", id: "L1", operation: "created"}]), feedEntry("importer")], older: "c:older"}}
      : {json: {entries: [feedEntry("archivist", {at: "2026-11-01T09:00:00Z"})], older: null}};
    const opened = await openActivity({history, stream: streamAfterHistory(() => log as ScreensLog)});
    log = opened.log;
    const {browser, page, errors} = opened;
    try {
      // Then the live entry comes first, then the history in the server's order.
      await browserExpect(rows(page)).toHaveCount(3);
      await browserExpect(rows(page).nth(0)).toContainText("live-reviewer");
      await browserExpect(rows(page).nth(0)).toContainText("Trigger");
      const second = rows(page).nth(1);
      await browserExpect(second).toContainText("ben");
      await browserExpect(second).toContainText("Approved proposal");
      await browserExpect(second).toContainText("1 object, 1 link");
      await browserExpect(second).toHaveAttribute("data-cause-id", "p1");
      await browserExpect(rows(page).nth(2)).toContainText("importer");
      // When ben loads older activity.
      await page.getByRole("button", {name: "Load older", exact: true}).click();
      // Then the older page is appended and nothing older is offered.
      await browserExpect(rows(page)).toHaveCount(4);
      await browserExpect(rows(page).nth(3)).toContainText("archivist");
      await browserExpect(page.getByRole("button", {name: "Load older", exact: true})).toHaveCount(0);
      expect(log.befores).toEqual(["head:25", "head:25", "c:older:25"]);
      // And no sequence number or cursor is shown.
      expect(await section(page).textContent()).not.toMatch(/seq|cursor|c:older/i);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("links changed objects to the graph and leaves deleted ones as text", async () => {
    // Given an approval that updated one object, deleted another and created a link.
    const history = (): Reply => ({json: {entries: [approval([{kind: "object", id: "S001", operation: "updated"},
      {kind: "object", id: "S003", operation: "deleted"}, {kind: "link", id: "L1", operation: "created"}])],
    older: null}});
    const {browser, page, errors} = await openActivity({history});
    try {
      await browserExpect(rows(page)).toHaveCount(1);
      // When ben opens the record summary.
      await rows(page).first().locator("summary").click();
      // Then the updated object links to the graph.
      await browserExpect(page.getByRole("link", {name: "Show object S001 on the graph", exact: true}))
        .toHaveAttribute("href", "/graph?seed=S001");
      // And the deleted object and the link are text only.
      await browserExpect(rows(page).first().getByText("S003", {exact: true})).toBeVisible();
      await browserExpect(page.getByRole("link", {name: "Show object S003 on the graph"})).toHaveCount(0);
      await browserExpect(rows(page).first().getByText("L1", {exact: true})).toBeVisible();
      await browserExpect(rows(page).first().getByRole("link", {name: /L1/})).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the empty state and the history error", async () => {
    // Given no activity.
    const empty = await openActivity({history: () => ({json: {entries: [], older: null}})});
    try {
      // Then the empty state says what will appear.
      await browserExpect(empty.page.getByRole("heading", {level: 3, name: "No activity yet", exact: true}))
        .toBeVisible();
      await browserExpect(empty.page.getByText("Approved changes and new proposals appear here.")).toBeVisible();
      expect(empty.errors).toEqual([]);
    } finally { await empty.browser.close(); }
    // Given a busy server.
    const busy = await openActivity({history: () => ({status: 503, json: {detail: "Busy"}})});
    try {
      // Then the server's sentence shows.
      await browserExpect(section(busy.page).getByRole("alert").filter({hasText: "Busy"})).toBeVisible();
      expect(busy.errors).toEqual([]);
    } finally { await busy.browser.close(); }
  }, 30000);
});

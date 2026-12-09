import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, openPage} from "../test/browserBuild";
import type {Bundle, Reply, Sent} from "../test/browserBuild";
import {reviewWorkspace, screenPath, screensApi, screensEntry, settleReview} from "../dashboard/screensTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(screensEntry); }, 60000);

type Options = NonNullable<Parameters<typeof screensApi>[0]>;

async function openTab(path: string, options: Options = {}) {
  const api = screensApi(options);
  const opened = await openPage(code, api.reply, {path: screenPath(path, "ana"), width: 1280, height: 800,
    colorScheme: "dark"});
  return {...opened, log: api.log};
}

const dialog = (page: Page) => page.getByRole("dialog", {name: "Propose a change"});
const workspaceReads = (paths: readonly string[]) => paths.filter(path => path === "/api/workspace").length;
const proposalPosts = (sent: readonly Sent[]) =>
  sent.filter(item => item.method === "POST" && item.path === "/api/proposals");
const audit = (n: number) => Array.from({length: n}, (_, index) => ({id: `a${index + 1}`, actor: "ben",
  operation: `event.${index + 1}`, target_id: "q1", created_at: `2026-11-20T08:${String(index).padStart(2, "0")}:00Z`}));
const withAudit = (events: readonly unknown[]): Reply => ({json: {...(reviewWorkspace as object), audit: events}});

describe("the review tabs", () => {
  it("lists the readable tasks and proposes a new task", async () => {
    // Given ana on the Tasks tab.
    const {browser, page, errors, log, sent} = await openTab("/review?tab=tasks");
    try {
      const table = page.getByRole("table", {name: "Tasks"});
      await browserExpect(table.locator("tbody tr")).toHaveCount(2);
      await settleReview(log);
      // Then each task shows its title, status and assignee.
      const first = table.locator("tbody tr").nth(0), second = table.locator("tbody tr").nth(1);
      await browserExpect(first).toContainText("Interview the harbour master");
      await browserExpect(first).toContainText("Open");
      await browserExpect(first).toContainText("ana");
      await browserExpect(second).toContainText("Pull the phone records");
      await browserExpect(second).toContainText("Done");
      await browserExpect(second).toContainText("ben");
      // And no queue was read.
      expect(log.queues).toEqual([]);
      // When she proposes a task.
      await page.getByRole("button", {name: "Propose a task", exact: true}).click();
      // Then the proposal dialog opens on Create task, and nothing is sent.
      const action = dialog(page).getByLabel("Action", {exact: true});
      await browserExpect(action).toHaveValue("create_task");
      await browserExpect(action.locator("option:checked")).toHaveText("Create task");
      expect(proposalPosts(sent)).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("saves a note and lists notes newest first", async () => {
    // Given ana on the Notes tab, and a server that saves one note and is then busy.
    let saves = 0;
    const note = (body: unknown): Reply => saves++ === 0
      ? {json: {id: "n3", body: (body as {body: string}).body, author: "ana", created_at: "2026-11-21T10:00:00Z"}}
      : {status: 503, json: {detail: "Busy"}};
    const {browser, page, errors, log} = await openTab("/review?tab=notes", {note});
    try {
      const notes = page.getByText(/sighting/);
      await browserExpect(notes).toHaveCount(2);
      await settleReview(log);
      // Then the newest note comes first with its author.
      await browserExpect(notes.nth(0)).toHaveText("Second sighting.");
      await browserExpect(notes.nth(1)).toHaveText("First sighting at Jurong.");
      await browserExpect(page.getByText(/^ben · /)).toBeVisible();
      // And Save note waits for text.
      const field = page.getByLabel("Record an observation", {exact: true});
      const save = page.getByRole("button", {name: "Save note", exact: true});
      await browserExpect(save).toBeDisabled();
      // When she writes and saves a note.
      const reads = workspaceReads(log.paths);
      await field.fill("Third sighting.");
      await save.click();
      // Then it is posted, she is told, the field clears and the workspace is read again.
      await browserExpect(page.getByText("Note saved", {exact: true})).toBeVisible();
      expect(log.notes).toEqual([{body: "Third sighting."}]);
      await browserExpect(field).toHaveValue("");
      await browserExpect.poll(() => workspaceReads(log.paths)).toBeGreaterThan(reads);
      // When the next note meets a busy server.
      await field.fill("Fourth sighting.");
      await save.click();
      // Then the server's sentence shows and the text is kept.
      await browserExpect(page.getByRole("alert").filter({hasText: "Busy"})).toBeVisible();
      await browserExpect(field).toHaveValue("Fourth sighting.");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("lists the activity log newest first and pages it", async () => {
    // Given a workspace with 60 audit events.
    const many = await openTab("/review?tab=activity", {workspace: () => withAudit(audit(60))});
    try {
      const {page, log} = many;
      const entries = page.locator('ol[aria-label="Activity log"] > li');
      // Then the newest 50 show, the last event first.
      await browserExpect(entries).toHaveCount(50);
      await settleReview(log);
      await browserExpect(entries.first()).toContainText("event.60");
      await browserExpect(entries.first()).toContainText("ben");
      await browserExpect(entries.last()).toContainText("event.11");
      // When she shows older activity.
      await page.getByRole("button", {name: "Show older activity", exact: true}).click();
      // Then all 60 show and nothing older is offered.
      await browserExpect(entries).toHaveCount(60);
      await browserExpect(entries.last()).toContainText("event.1");
      await browserExpect(page.getByRole("button", {name: "Show older activity", exact: true})).toHaveCount(0);
      expect(many.errors).toEqual([]);
    } finally { await many.browser.close(); }
    // Given a workspace without audit events.
    const none = await openTab("/review?tab=activity", {workspace: () => withAudit([])});
    try {
      // Then the log says so.
      await browserExpect(none.page.getByText("No activity yet.", {exact: true})).toBeVisible();
      await settleReview(none.log);
      expect(none.errors).toEqual([]);
    } finally { await none.browser.close(); }
  }, 30000);
});

import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {feedEntry} from "../dashboard/screensTestSupport";
import {bundle} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";
import {
  HIGHER, SELF, UUID, WATCH_NEW_PEOPLE, automationEntry, definitionsLocation, expectGated, firingJson, liveChanges,
  openAutomation, posts, snapshot, triggerEntryJson, viewProbe,
} from "./automationTestSupport";
import type {AutomationState} from "./automationTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(automationEntry); }, 60000);

const LABEL = "Watch new people";
const row = (page: Page) => page.getByRole("group", {name: `Trigger ${LABEL}`, exact: true});
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
const v2 = {...WATCH_NEW_PEOPLE, version: 2, description: "Watches every person record."};

function saved(extra: object = {}, author: "ana" | "gil" = "ana"): Partial<AutomationState> {
  return {triggers: [triggerEntryJson(WATCH_NEW_PEOPLE, extra)],
    versions: {watch_new_people: [{definition: WATCH_NEW_PEOPLE, created_by: author}]}};
}

function activeWithDraft(): Partial<AutomationState> {
  return {triggers: [triggerEntryJson(WATCH_NEW_PEOPLE, {active_version: 1, latest_version: 2, status: "active",
    activated_by: "gil", revision: 3, draft: v2})],
  versions: {watch_new_people: [{definition: WATCH_NEW_PEOPLE, created_by: "ana"}, {definition: v2, created_by: "ana"}]}};
}

const approvalGets = (gets: readonly string[]) => [...new Set(gets.filter(item => item.endsWith("/approval")))].sort();

describe("the automation page", () => {
  it("saves a new trigger with the exact definition", async () => {
    // Given ana on /automation with no triggers.
    const {browser, page, errors, log} = await openAutomation(code, "/automation");
    try {
      await browserExpect(page.getByRole("heading", {level: 2, name: "Triggers", exact: true})).toBeVisible();
      await browserExpect(page.getByText("No triggers yet.", {exact: true})).toBeVisible();
      // When she fills in a new trigger and saves it.
      await page.getByRole("button", {name: "New trigger", exact: true}).click();
      const form = page.getByRole("form", {name: "New trigger"});
      await form.getByLabel("Label", {exact: true}).fill(LABEL);
      await browserExpect(form.getByLabel("Id", {exact: true})).toHaveValue("watch_new_people");
      await form.getByLabel("Object type", {exact: true}).selectOption({label: "Person"});
      await browserExpect(form.getByRole("radio", {name: "Enters this set"})).toBeChecked();
      await form.getByLabel("Action", {exact: true}).selectOption({label: "Create task"});
      await form.getByLabel("Proposal title", {exact: true}).fill("Review the new person");
      await form.getByRole("button", {name: "Save version", exact: true}).click();
      // Then exactly one save is sent with a request id and the exact definition.
      await browserExpect(page.getByRole("status").filter({hasText: `Saved version 1 of ${LABEL}.`})).toBeVisible();
      const saves = posts(log, "/api/triggers/watch_new_people/versions");
      expect(saves).toHaveLength(1);
      const body = saves[0]?.body as {request_id: string; definition: unknown};
      expect(Object.keys(body).sort()).toEqual(["definition", "request_id"]);
      expect(body.request_id).toMatch(UUID);
      expect(body.definition).toEqual(WATCH_NEW_PEOPLE);
      // And the saved trigger is listed, not yet active.
      await browserExpect(form).toHaveCount(0);
      await browserExpect(row(page)).toContainText("Inactive");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("focuses the field a refusal names", async () => {
    // Given a server that refuses the first save at the proposal title.
    const refuse = (_id: string, _who: string, _body: unknown, attempt: number): Reply | undefined => attempt === 1
      ? {status: 422, json: {detail: {path: "definition.effect.title", message: "Give the proposal a shorter title"}}}
      : undefined;
    const {browser, page, errors, log} = await openAutomation(code, "/automation", "ana", {save: refuse});
    try {
      // When ana saves a complete new trigger.
      await page.getByRole("button", {name: "New trigger", exact: true}).click();
      const form = page.getByRole("form", {name: "New trigger"});
      await form.getByLabel("Label", {exact: true}).fill(LABEL);
      await form.getByLabel("Object type", {exact: true}).selectOption({label: "Person"});
      await form.getByLabel("Action", {exact: true}).selectOption({label: "Create task"});
      await form.getByLabel("Proposal title", {exact: true}).fill("Review the new person");
      await form.getByRole("button", {name: "Save version", exact: true}).click();
      // Then the field the refusal names has the focus and the server's message.
      const title = form.getByLabel("Proposal title", {exact: true});
      await browserExpect(title).toBeFocused();
      await browserExpect(title).toHaveAccessibleDescription("Give the proposal a shorter title");
      // When she saves the same definition again.
      await form.getByRole("button", {name: "Save version", exact: true}).click();
      await browserExpect(form).toHaveCount(0);
      // Then the retry reuses the first request id.
      const ids = posts(log, "/versions").map(item => (item.body as {request_id: string}).request_id);
      expect(ids).toHaveLength(2);
      expect(ids[0]).toMatch(UUID);
      expect(ids[1]).toBe(ids[0]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows ana Activate disabled with You proposed this change", async () => {
    // Given version 1 of a trigger ana saved.
    const {browser, page, errors, log} = await openAutomation(code, "/automation", "ana", {state: saved()});
    try {
      // Then its Activate is inert with the server's reason, and clicking it sends nothing.
      await browserExpect(row(page)).toContainText("Inactive");
      await expectGated(page, row(page), "Activate version 1", SELF);
      await sleep(300);
      expect(posts(log, "/activation")).toEqual([]);
      // And no Deactivate or Resume is offered, and only the latest version's eligibility is asked.
      await browserExpect(row(page).getByRole("button", {name: /Deactivate|Resume/})).toHaveCount(0);
      expect(approvalGets(log.gets)).toEqual(["/api/triggers/watch_new_people/versions/1/approval"]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("lets ben activate the latest version against the current pointer", async () => {
    // Given version 1 of a trigger ana saved, opened by ben.
    const {browser, page, errors, log} = await openAutomation(code, "/automation", "ben", {state: saved()});
    try {
      // When ben activates it.
      await row(page).getByRole("button", {name: "Activate version 1", exact: true}).click();
      // Then the activation names the version and the current pointer, with a fresh request id.
      await browserExpect.poll(() => posts(log, "/api/triggers/watch_new_people/activation").length).toBe(1);
      const body = posts(log, "/activation")[0]?.body as Record<string, unknown>;
      expect(body).toEqual({request_id: expect.stringMatching(UUID), version: 1, expected_active_version: null});
      // And the trigger reads as active, activated by ben.
      await browserExpect(page.getByText(`Version 1 of ${LABEL} is active`, {exact: true})).toBeVisible();
      await browserExpect(row(page)).toContainText("Activated by ben · version 1");
      await browserExpect(row(page)).not.toContainText("Inactive");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("lets ben resume a paused trigger and then deactivate it against the active pointer", async () => {
    // Given a trigger active at version 1 that paused, opened by ben.
    const {browser, page, errors, log} = await openAutomation(code, "/automation", "ben",
      {state: saved({active_version: 1, status: "paused", paused_reason: "flood", activated_by: "gil"})});
    try {
      await browserExpect(row(page).getByText("Paused: too many firings", {exact: true})).toBeVisible();
      // When ben resumes it.
      await row(page).getByRole("button", {name: `Resume ${LABEL}`, exact: true}).click();
      // Then exactly one activation names the active version and the current pointer.
      await browserExpect.poll(() => posts(log, "/api/triggers/watch_new_people/activation").length).toBe(1);
      expect(posts(log, "/activation")[0]?.body).toEqual({request_id: expect.stringMatching(UUID), version: 1,
        expected_active_version: 1});
      await browserExpect(row(page)).not.toContainText("Paused");
      // When he deactivates it.
      await row(page).getByRole("button", {name: `Deactivate ${LABEL}`, exact: true}).click();
      // Then a second activation clears the version against the same pointer.
      await browserExpect.poll(() => posts(log, "/activation").length).toBe(2);
      const bodies = posts(log, "/activation").map(item => item.body as {request_id: string});
      expect(bodies[1]).toEqual({request_id: expect.stringMatching(UUID), version: null, expected_active_version: 1});
      expect(bodies[1]?.request_id).not.toBe(bodies[0]?.request_id);
      await browserExpect(row(page)).toContainText("Inactive");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows vic Activate and Deactivate disabled with the higher-Team reason", async () => {
    // Given a trigger active at version 1 with version 2 saved, opened by vic.
    const {browser, page, errors, log} = await openAutomation(code, "/automation", "vic", {state: activeWithDraft()});
    try {
      await browserExpect(row(page)).toContainText("Version 2 is saved but not active");
      await browserExpect(row(page)).toContainText("Activated by gil · version 1");
      // Then Activate version 2 and Deactivate are both inert with the higher-Team reason.
      await expectGated(page, row(page), "Activate version 2", HIGHER);
      await expectGated(page, row(page), "Deactivate", HIGHER);
      await sleep(300);
      // And nothing is sent, after asking eligibility for the latest and the active version.
      expect(log.sent).toEqual([]);
      expect(approvalGets(log.gets)).toEqual(["/api/triggers/watch_new_people/versions/1/approval",
        "/api/triggers/watch_new_people/versions/2/approval"]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the server's refusal verbatim and keeps the trigger", async () => {
    // Given a trigger whose pointer moved on the server, opened by ben.
    const stale = (): Reply => ({status: 409, json: {detail: "The trigger changed; reload"}});
    const {browser, page, errors} = await openAutomation(code, "/automation", "ben",
      {state: activeWithDraft(), activate: stale});
    try {
      // When ben activates version 2.
      await row(page).getByRole("button", {name: "Activate version 2", exact: true}).click();
      // Then the server's sentence shows beside the trigger, which stays listed.
      await browserExpect(row(page).getByRole("alert")).toHaveText("The trigger changed; reload");
      await browserExpect(row(page)).toContainText("Version 2 is saved but not active");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("reloads the triggers when the change feed reports a trigger change", async () => {
    // Given ben on /automation with an active trigger and a live change feed.
    const live = liveChanges();
    const {browser, page, errors, log, state} = await openAutomation(code, "/automation", "ben",
      {state: saved({active_version: 1, status: "active", activated_by: "ben"}), stream: live.stream});
    try {
      await browserExpect(row(page)).toContainText("Activated by ben · version 1");
      const reads = () => log.gets.filter(item => item === "/api/triggers").length;
      const before = reads();
      // When the trigger pauses and the feed reports a records change, then a trigger change.
      Object.assign(state.triggers[0] ?? {}, {status: "paused", paused_reason: "flood"});
      live.emit([feedEntry("system", {topics: ["records"]}),
        feedEntry("system", {cause: {kind: "trigger", id: "watch_new_people"}, topics: ["triggers"]})]);
      // Then the list is read once more and shows the pause.
      await browserExpect(row(page).getByText("Paused: too many firings", {exact: true})).toBeVisible();
      await sleep(1000);
      expect(reads()).toBe(before + 1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("opens a trigger from the URL with its firings and registers the automation view", async () => {
    // Given 60 firings of an active trigger, the newest proposing p1 for record P1.
    const firings = [firingJson("g0", {object_id: "P1", proposal_id: "p1", detail: "Proposal drafted for review"}),
      ...Array.from({length: 59}, (_, index) => firingJson(`g${index + 1}`, {object_id: "P2", outcome: "skipped",
        detail: "Rate limit reached"}))];
    const state = {...saved({active_version: 1, status: "active", activated_by: "ben"}),
      firings: {watch_new_people: firings}};
    const route = "/automation?trigger=watch_new_people";
    const {browser, page, errors, log} = await openAutomation(code, route, "ben", {state});
    try {
      // Then the linked trigger's firings are open, 50 at first.
      await browserExpect(row(page).getByRole("button", {name: `Firings for ${LABEL}`, exact: true}))
        .toHaveAttribute("aria-expanded", "true");
      const table = page.getByRole("table", {name: `Firings of ${LABEL}`, exact: true});
      await browserExpect(table.locator("tbody tr")).toHaveCount(50);
      await browserExpect(table).toContainText("Proposed");
      await browserExpect(table).toContainText("Skipped");
      expect(log.gets).toContain("/api/triggers/watch_new_people/firings?limit=50");
      // And the view names the automation screen and the focused trigger.
      await browserExpect.poll(() => viewProbe(page), {timeout: 3000})
        .toEqual(snapshot("automation", "Automation", route, "watch_new_people"));
      // And a record opens on the graph and a proposal in the review.
      await browserExpect(table.getByRole("link", {name: "Show on the graph"}).first())
        .toHaveAttribute("href", "/graph?seed=P1");
      await browserExpect(table.getByRole("link", {name: "Open proposal"})).toHaveAttribute("href",
        "/review?tab=all&proposal=p1");
      // When ben asks for more.
      await page.getByRole("button", {name: "Show more", exact: true}).click();
      // Then up to 100 firings are read and no more is offered.
      await browserExpect(table.locator("tbody tr")).toHaveCount(60);
      expect(log.gets).toContain("/api/triggers/watch_new_people/firings?limit=100");
      await browserExpect(page.getByRole("button", {name: "Show more", exact: true})).toHaveCount(0);
      // When he follows the proposal link.
      await table.getByRole("link", {name: "Open proposal"}).click();
      // Then the review opens on that proposal.
      await browserExpect.poll(() => definitionsLocation(page)).toBe("/review?tab=all&proposal=p1");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("keeps the linked records it reads and says so", async () => {
    // Given version 1 of a trigger that watches people linked to P1.
    const linked = {...WATCH_NEW_PEOPLE, watch: {...(WATCH_NEW_PEOPLE.watch as object),
      linked_to: [{link_type: "knows", object_id: "P1", direction: "out"}]}};
    const state = {triggers: [triggerEntryJson(linked)],
      versions: {watch_new_people: [{definition: linked, created_by: "ana" as const}]}};
    const {browser, page, errors, log} = await openAutomation(code, "/automation", "ana", {state});
    try {
      // When ana starts a new version.
      await row(page).getByRole("button", {name: `New version of ${LABEL}`, exact: true}).click();
      const form = page.getByRole("form", {name: `New version of ${LABEL}`});
      // Then the form says that saving keeps only the linked records she can open.
      await browserExpect(form.getByText("Saving keeps only the linked records you can open.", {exact: true}))
        .toBeVisible();
      // When she changes the description and saves.
      await form.getByLabel("Description", {exact: true}).fill("Watches every person record.");
      await form.getByRole("button", {name: "Save version", exact: true}).click();
      // Then version 2 keeps the linked records as read.
      await browserExpect(page.getByRole("status").filter({hasText: `Saved version 2 of ${LABEL}.`})).toBeVisible();
      const body = posts(log, "/versions")[0]?.body as {definition: Record<string, unknown>};
      expect(body.definition).toEqual({...linked, version: 2, description: "Watches every person record."});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

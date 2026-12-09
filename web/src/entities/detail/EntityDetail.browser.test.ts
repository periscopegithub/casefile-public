import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, openPage, origin} from "../../test/browserBuild";
import type {Bundle, Reply} from "../../test/browserBuild";
import {proposalPosts} from "../../proposals/proposalsTestSupport";
import {currentLocation} from "../entitiesTestSupport";
import {currentView, detailApi, detailEntry, manyTimeline} from "./detailTestSupport";

const LOAD_FAILED = "Unable to load entity. Check your connection and try again.";

let code: Bundle;
beforeAll(async () => { code = await bundle(detailEntry); }, 60000);

async function openDetail(path: string, api = detailApi()) {
  const opened = await openPage(code, api.reply, {path, width: 1280, height: 800, colorScheme: "dark"});
  return {...opened, log: api.log};
}

const h1 = (page: Page, name: string) => page.getByRole("heading", {level: 1, name, exact: true});
const proposal = (page: Page) => page.getByRole("dialog", {name: "Propose a change"});
const count = (paths: readonly string[], path: string) => paths.filter(item => item === path).length;

async function expectNotFound(page: Page) {
  await browserExpect(h1(page, "Not found")).toBeVisible();
  await browserExpect(page.getByText("There is no page at this address, or you can't open it.")).toBeVisible();
  await browserExpect(page.getByRole("link", {name: "Go to the dashboard"})).toHaveAttribute("href", "/");
  await browserExpect(page.getByRole("button", {name: "Propose change"})).toHaveCount(0);
  await browserExpect(page.getByText("Tan Wei Ming")).toHaveCount(0);
}

describe("the entity detail page", () => {
  it("shows the breadcrumb, the tinted icon, the type badge, the actions and the tabs, and no delete", async () => {
    // Given ana opening Tan Wei Ming's page.
    const {browser, page, errors} = await openDetail("/entities/person/p01");
    try {
      // Then the breadcrumb leads back to the entities and the Person list.
      await browserExpect(h1(page, "Tan Wei Ming")).toBeVisible();
      const crumbs = page.getByRole("navigation", {name: "Breadcrumb"});
      await browserExpect(crumbs.getByRole("link", {name: "Entities", exact: true})).toHaveAttribute("href", "/entities");
      await browserExpect(crumbs.getByRole("link", {name: "Person", exact: true}))
        .toHaveAttribute("href", "/entities?type=person");
      await browserExpect(crumbs.locator('[aria-current="page"]')).toHaveText("Tan Wei Ming");
      // And the plus proposes a new person.
      await browserExpect(page.getByRole("button", {name: "Propose a new Person"})).toBeVisible();
      // And the header shows the type badge, Propose change and Open in Graph.
      await browserExpect(page.locator('[data-slot="badge"]').filter({hasText: /^Person$/})).toHaveCount(1);
      await browserExpect(page.getByRole("button", {name: "Propose change"})).toBeVisible();
      await browserExpect(page.getByRole("link", {name: "Open in Graph"})).toHaveAttribute("href", "/graph?seed=p01");
      // And the Overview tab is selected, next to Timeline.
      await browserExpect(page.getByRole("tab", {name: "Overview"})).toHaveAttribute("aria-selected", "true");
      await browserExpect(page.getByRole("tab", {name: "Timeline"})).toHaveAttribute("aria-selected", "false");
      // And nothing offers to delete or remove the entity.
      for (const role of ["button", "link", "menuitem"] as const) {
        await browserExpect(page.getByRole(role, {name: /^(delete|remove)\b/i})).toHaveCount(0);
      }
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("loads the object and its timeline once each", async () => {
    // Given ana opening Tan Wei Ming's page.
    const {browser, page, errors, log} = await openDetail("/entities/person/p01");
    try {
      await browserExpect(h1(page, "Tan Wei Ming")).toBeVisible();
      await browserExpect(page.getByText("Relationships (4)")).toBeVisible();
      // Then the object and the timeline were each requested once, and nothing was written.
      expect(count(log.paths, "/api/objects/p01")).toBe(1);
      expect(count(log.paths, "/api/objects/p01/timeline")).toBe(1);
      expect(log.proposals).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows Not found for a hidden or unknown id and for a type that does not match", async () => {
    // Given an id the server does not show ana.
    const {browser, page, errors} = await openDetail("/entities/person/zz");
    try {
      // Then the page says Not found and offers no proposal.
      await expectNotFound(page);
      // When a known entity is opened under another type.
      await page.goto(`${origin}/entities/phone/p01`);
      // Then the page says Not found as well.
      await expectNotFound(page);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
    // Given a server that shows the object but not its timeline.
    const hidden = await openDetail("/entities/person/p01", detailApi({timeline: () =>
      ({status: 404, json: {detail: "Object not found"}})}));
    try {
      // Then the page says Not found.
      await expectNotFound(hidden.page);
      expect(hidden.errors).toEqual([]);
    } finally { await hidden.browser.close(); }
  }, 30000);

  it("switches to the Timeline tab through the URL and back", async () => {
    // Given Tan Wei Ming's page.
    const {browser, page, errors} = await openDetail("/entities/person/p01");
    try {
      await browserExpect(h1(page, "Tan Wei Ming")).toBeVisible();
      // When the Timeline tab is clicked.
      await page.getByRole("tab", {name: "Timeline"}).click();
      // Then the URL names the tab and the timeline lists the links newest first.
      await browserExpect.poll(() => currentLocation(page)).toBe("/entities/person/p01?tab=timeline");
      const rows = page.getByRole("tabpanel").locator("[data-link-id]");
      await browserExpect(rows).toHaveCount(4);
      expect(await rows.evaluateAll(items => items.map(item => item.getAttribute("data-link-id"))))
        .toEqual(["l1", "l2", "l3", "l4"]);
      await browserExpect(rows.first()).toContainText("2025-06-10");
      // When the browser goes back.
      await page.goBack();
      // Then Overview shows under the bare URL.
      await browserExpect.poll(() => currentLocation(page)).toBe("/entities/person/p01");
      await browserExpect(page.getByRole("tab", {name: "Overview"})).toHaveAttribute("aria-selected", "true");
      // When the page opens with an unknown tab.
      await page.goto(`${origin}/entities/person/p01?tab=bogus`);
      // Then Overview shows and the URL is left as it is.
      await browserExpect(page.getByRole("tab", {name: "Overview"})).toHaveAttribute("aria-selected", "true");
      await browserExpect(page.getByRole("table", {name: "Entity details"})).toBeVisible();
      expect(await currentLocation(page)).toBe("/entities/person/p01?tab=bogus");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("registers the entities.detail view with the focus and the related ids", async () => {
    // Given Tan Wei Ming's page.
    const {browser, page, errors} = await openDetail("/entities/person/p01");
    try {
      // Then the view names the entity and the three distinct entities it links to.
      await browserExpect.poll(() => currentView(page), {timeout: 2000}).toEqual({view: "entities.detail",
        title: "Tan Wei Ming", route: "/entities/person/p01", type_id: "person", query: "", sort: null, order: null, page: 1,
        object_ids: ["ph1", "ph2", "o1"], focus_id: "p01", selection_ids: [], graph: null});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
    // Given an entity linked to 55 distinct entities.
    const many = await openDetail("/entities/person/p01", detailApi({timeline: () => ({json: manyTimeline(60)})}));
    try {
      // Then the view names the first 50 of them.
      await browserExpect.poll(async () => ((await currentView(many.page)) as {object_ids?: unknown[]} | null)
        ?.object_ids?.length, {timeout: 2000}).toBe(50);
      expect(many.errors).toEqual([]);
    } finally { await many.browser.close(); }
  }, 30000);

  it("opens the proposal dialog for this entity from Propose change and a new-entity proposal from the plus", async () => {
    // Given Tan Wei Ming's page.
    const {browser, page, errors, sent} = await openDetail("/entities/person/p01");
    try {
      // When Propose change is clicked.
      await page.getByRole("button", {name: "Propose change"}).click();
      // Then the dialog offers the types that can take a person, in server order.
      await browserExpect(proposal(page)).toBeVisible();
      await browserExpect(proposal(page).getByLabel("Action", {exact: true}).locator("option")).toHaveText([
        "Merge records", "Unmerge record", "Create link", "Cite meeting (custom)", "Record employment (custom)"]);
      // When the dialog is cancelled.
      await proposal(page).getByRole("button", {name: "Cancel"}).click();
      await browserExpect(proposal(page)).toHaveCount(0);
      // When the plus is clicked.
      await page.getByRole("button", {name: "Propose a new Person"}).click();
      // Then the dialog proposes a new object of type Person, and nothing is sent.
      await browserExpect(proposal(page)).toBeVisible();
      await browserExpect(proposal(page).getByLabel("Action", {exact: true})).toHaveValue("create_object");
      await browserExpect(proposal(page).getByLabel("Object type", {exact: true})).toHaveValue("person");
      expect(proposalPosts(sent)).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("says the entity failed to load and retries", async () => {
    // Given a busy server.
    let answer: Reply = {status: 503, json: {detail: "Busy"}};
    const {browser, page, errors, log} = await openDetail("/entities/person/p01", detailApi({object: () => answer}));
    try {
      // Then the server's sentence shows with Retry.
      await browserExpect(page.getByRole("alert").filter({hasText: "Busy"})).toBeVisible();
      const retry = page.getByRole("button", {name: "Retry"});
      await browserExpect(retry).toBeVisible();
      await browserExpect(page.getByRole("button", {name: "Propose change"})).toHaveCount(0);
      // When Retry is clicked.
      const objects = count(log.paths, "/api/objects/p01"), timelines = count(log.paths, "/api/objects/p01/timeline");
      answer = "abort";
      await retry.click();
      // Then both requests are sent again, and a failed connection gets the page's own sentence.
      await browserExpect.poll(() => count(log.paths, "/api/objects/p01")).toBe(objects + 1);
      await browserExpect.poll(() => count(log.paths, "/api/objects/p01/timeline")).toBe(timelines + 1);
      await browserExpect(page.getByRole("alert").filter({hasText: LOAD_FAILED})).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

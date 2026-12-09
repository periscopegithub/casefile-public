import {expect as browserExpect, type Locator, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, openPage, origin} from "../../test/browserBuild";
import type {Bundle, Reply, Sent} from "../../test/browserBuild";
import {browserToday, proposalPosts} from "../../proposals/proposalsTestSupport";
import {detailApi, detailEntry} from "./detailTestSupport";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const TIMELINE_FAILED = "Unable to load relationships. Check your connection and try again.";

let code: Bundle;
beforeAll(async () => { code = await bundle(detailEntry); }, 60000);

async function openPanel(api = detailApi()) {
  const opened = await openPage(code, api.reply, {path: "/entities/person/p01", width: 1280, height: 800,
    colorScheme: "dark"});
  await browserExpect(opened.page.getByRole("heading", {level: 1, name: "Tan Wei Ming"})).toBeVisible();
  return {...opened, log: api.log};
}

const panel = (page: Page): Locator => page.locator('[data-slot="card"]').filter({hasText: /^Relationships/});
const links = (page: Page) => panel(page).locator("[data-link-id]");
const linkIds = (page: Page) => links(page).evaluateAll(items => items.map(item => item.getAttribute("data-link-id")));
const proposal = (page: Page) => page.getByRole("dialog", {name: "Propose a change"});
const bodies = (sent: readonly Sent[]) => proposalPosts(sent).map(item => item.body as Record<string, unknown>);

describe("the relationships panel", () => {
  it("groups relationships by the other end's type with the arrow, name, badge, label and source", async () => {
    // Given Tan Wei Ming's four links.
    const {browser, page, errors} = await openPanel();
    try {
      // Then the title counts them and the organization group comes before the phone group.
      await browserExpect(panel(page).getByText("Relationships (4)", {exact: true})).toBeVisible();
      await browserExpect(links(page)).toHaveCount(4);
      expect(await linkIds(page)).toEqual(["l3", "l1", "l2", "l4"]);
      const text = await panel(page).textContent() ?? "";
      expect(text.indexOf("Organization")).toBeGreaterThan(-1);
      expect(text.indexOf("Organization")).toBeLessThan(text.indexOf("Phone"));
      // And each row shows the direction, the other end as a link, its type, the link label and the source.
      const l1 = panel(page).locator('[data-link-id="l1"]');
      await browserExpect(l1).toHaveAttribute("data-direction", "outgoing");
      await browserExpect(l1.getByRole("link", {name: "+65 8777 8888"})).toHaveAttribute("href", "/entities/phone/ph1");
      await browserExpect(l1.locator('[data-slot="badge"]').filter({hasText: /^Phone$/})).toHaveCount(1);
      await browserExpect(l1).toContainText("USES");
      await browserExpect(l1).toContainText("CNB Surveillance");
      await browserExpect(panel(page).locator('[data-link-id="l4"]')).toHaveAttribute("data-direction", "incoming");
      await browserExpect(panel(page).locator('[data-link-id="l3"]').getByRole("link", {name: "Dragon Shipping"}))
        .toHaveAttribute("href", "/entities/organization/o1");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("filters by link label", async () => {
    // Given Tan Wei Ming's links with three labels.
    const {browser, page, errors} = await openPanel();
    try {
      const filter = panel(page).getByLabel("Filter relationships by label");
      // Then the filter offers every label once after All labels.
      await browserExpect(filter.locator("option")).toHaveText(["All labels", "USES", "OWNS", "BELONGS_TO"]);
      // When USES is chosen.
      await filter.selectOption({label: "USES"});
      // Then only the USES links show, and the title still counts every link.
      await browserExpect(links(page)).toHaveCount(2);
      expect(await linkIds(page)).toEqual(["l1", "l2"]);
      await browserExpect(panel(page).getByText("Relationships (4)", {exact: true})).toBeVisible();
      // When All labels is chosen again.
      await filter.selectOption({label: "All labels"});
      // Then every link shows again.
      await browserExpect(links(page)).toHaveCount(4);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("opens Add relationship for this entity", async () => {
    // Given Tan Wei Ming's page.
    const {browser, page, errors} = await openPanel();
    try {
      // When Add relationship is clicked.
      await panel(page).getByRole("button", {name: "Add relationship"}).click();
      // Then the wizard opens at its first step.
      const wizard = page.getByRole("dialog", {name: "Add relationship"});
      await browserExpect(wizard).toBeVisible();
      await browserExpect(wizard.getByText("Step 1 of 4 — Select target type", {exact: true})).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("prefills retire_link from Propose retiring", async () => {
    // Given Tan Wei Ming's page.
    const {browser, page, errors, sent} = await openPanel();
    try {
      const today = await browserToday(page);
      // When Propose retiring is clicked on his USES link to the Geylang phone.
      await page.getByRole("button", {name: "Propose retiring USES with +65 8777 8888"}).click();
      // Then the dialog proposes Retire link for that link, titled, with today's source date.
      const dialog = proposal(page);
      await browserExpect(dialog).toBeVisible();
      await browserExpect(dialog.getByLabel("Action", {exact: true})).toHaveValue("retire_link");
      const link = dialog.getByLabel("Link", {exact: true});
      await browserExpect(link).toHaveValue("l1");
      await browserExpect(link.locator("option:checked")).toHaveText("USES · Tan Wei Ming → +65 8777 8888");
      await browserExpect(dialog.getByLabel("Title", {exact: true})).toHaveValue("Retire USES: Tan Wei Ming → +65 8777 8888");
      await browserExpect(dialog.getByLabel("Source date", {exact: true})).toHaveValue(today);
      // When a reason is given and the proposal submitted.
      await dialog.getByLabel("Reason", {exact: true}).fill("Wrong handset");
      await dialog.getByRole("button", {name: "Submit for approval"}).click();
      // Then the retirement is sent with the source date.
      await browserExpect.poll(() => proposalPosts(sent).length).toBe(1);
      expect(bodies(sent)[0]).toStrictEqual({title: "Retire USES: Tan Wei Ming → +65 8777 8888", action: "retire_link",
        action_version: null, parameters: {link: "l1", reason: "Wrong handset"}, evidence_ids: [], source_date: today,
        expected_version: 7, idempotency_key: expect.stringMatching(UUID)});
      await browserExpect(dialog).toHaveCount(0);
      // When Propose retiring is clicked on the incoming BELONGS_TO link.
      await page.getByRole("button", {name: "Propose retiring BELONGS_TO with +65 8777 8888"}).click();
      // Then the title reads from the phone to Tan Wei Ming.
      await browserExpect(proposal(page).getByLabel("Title", {exact: true}))
        .toHaveValue("Retire BELONGS_TO: +65 8777 8888 → Tan Wei Ming");
      await proposal(page).getByRole("button", {name: "Cancel"}).click();
      await browserExpect(proposal(page)).toHaveCount(0);
      expect(proposalPosts(sent)).toHaveLength(1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the empty state with Add relationship", async () => {
    // Given an entity without links.
    let timeline: Reply = {json: {items: [], truncated: false}};
    const {browser, page, errors} = await openPanel(detailApi({timeline: () => timeline}));
    try {
      // Then the card says so and still offers Add relationship.
      await browserExpect(panel(page).getByText("Relationships", {exact: true})).toBeVisible();
      await browserExpect(panel(page).getByText("No relationships yet")).toBeVisible();
      await browserExpect(panel(page).getByRole("button", {name: "Add relationship"})).toBeVisible();
      await browserExpect(panel(page).getByLabel("Filter relationships by label")).toHaveCount(0);
      // When the timeline request is refused as busy.
      timeline = {status: 503, json: {detail: "Busy"}};
      await page.goto(`${origin}/entities/person/p01`);
      // Then the card shows the server's sentence and Retry, while the details card still renders.
      await browserExpect(page.getByRole("alert").filter({hasText: "Busy"})).toBeVisible();
      await browserExpect(page.getByRole("button", {name: "Retry"})).toBeVisible();
      await browserExpect(page.getByRole("table", {name: "Entity details"})).toBeVisible();
      // When Retry fails to connect.
      timeline = "abort";
      await page.getByRole("button", {name: "Retry"}).click();
      // Then the card gives its own sentence.
      await browserExpect(page.getByRole("alert").filter({hasText: TIMELINE_FAILED})).toBeVisible();
      await browserExpect(page.getByRole("table", {name: "Entity details"})).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

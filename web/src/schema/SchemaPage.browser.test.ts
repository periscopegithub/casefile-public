import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {liveChanges} from "../automation/automationTestSupport";
import {feedEntry} from "../dashboard/screensTestSupport";
import {bundle, origin} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {shipmentV1} from "./schemaFixtures";
import {
  HIGHER, QUEUE_LIMIT, TYPE_CHANGE_TITLE, UUID, definitionsLocation, openSchema, schemaEntry, snapshot, viewProbe,
} from "./schemaTestSupport";
import type {DefinitionsLog} from "./schemaTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(schemaEntry); }, 60000);

const SHIPMENT = "/schema?tab=types&kind=object&type=shipment";
const typeList = (page: Page) => page.getByRole("navigation", {name: "Type list"});
const group = (page: Page, name: string) => page.getByRole("group", {name, exact: true});
const article = (page: Page) => page.getByRole("article", {name: `Type change ${TYPE_CHANGE_TITLE}`, exact: true});
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
const sentTo = (log: DefinitionsLog, path: string) => log.sent.filter(item => item.method === "POST" && item.path === path);

const propertyDefaults = {nullable: false, description: "", value_type: null};
const shipmentV2 = {id: "shipment", version: 2, label: "Shipment", description: "", implements: [], properties: [
  ...shipmentV1.properties.map(item => ({...propertyDefaults, deprecated: item.name === "description", ...item})),
  {name: "incoterm", label: "Incoterm", kind: "text", ...propertyDefaults, deprecated: false}]};

describe("the schema page", () => {
  it("shows Types by default and Action types through the URL", async () => {
    // Given ana on /schema.
    const {browser, page, errors} = await openSchema(code, "/schema");
    try {
      // Then the two tabs show with Types selected and the type list.
      expect(await page.getByRole("tab").allTextContents()).toEqual(["Types", "Action types"]);
      await browserExpect(page.getByRole("tab", {name: "Types", exact: true})).toHaveAttribute("aria-selected", "true");
      await browserExpect(typeList(page).getByRole("button", {name: /^Shipment/})).toBeVisible();
      // When she opens Action types.
      await page.getByRole("tab", {name: "Action types", exact: true}).click();
      // Then the URL names the tab and the action types show.
      await browserExpect.poll(() => definitionsLocation(page)).toBe("/schema?tab=actions");
      await browserExpect(page.getByRole("heading", {name: "Custom types", exact: true})).toBeVisible();
      await browserExpect(page.getByRole("heading", {name: "Built-in types", exact: true})).toBeVisible();
      // When she goes back.
      await page.goBack();
      // Then Types is selected again.
      await browserExpect.poll(() => definitionsLocation(page)).toBe("/schema");
      await browserExpect(page.getByRole("tab", {name: "Types", exact: true})).toHaveAttribute("aria-selected", "true");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("selects a type through the URL and registers the schema view", async () => {
    // Given ana on a link to the shipment object type.
    const {browser, page, errors} = await openSchema(code, SHIPMENT);
    try {
      // Then shipment is selected and the view names it as the type and the focus.
      await browserExpect(page.getByRole("heading", {level: 2, name: "Shipment", exact: true})).toBeVisible();
      await browserExpect(typeList(page).getByRole("button", {name: /^Shipment/})).toHaveAttribute("aria-pressed", "true");
      await browserExpect.poll(() => viewProbe(page), {timeout: 3000})
        .toEqual(snapshot("schema", "Schema · Types", SHIPMENT, "shipment", "shipment"));
      // When she chooses the ships link type.
      await typeList(page).getByRole("button", {name: /^Ships/}).click();
      // Then the URL names the link type and the view focuses it without a type id.
      const ships = "/schema?tab=types&kind=link&type=ships";
      await browserExpect.poll(() => definitionsLocation(page)).toBe(ships);
      await browserExpect(page.getByRole("heading", {level: 2, name: "Ships", exact: true})).toBeVisible();
      await browserExpect.poll(() => viewProbe(page), {timeout: 3000})
        .toEqual(snapshot("schema", "Schema · Types", ships, "ships"));
      // When she opens an action type link.
      const action = "/schema?tab=actions&action=record_employment";
      await page.goto(`${origin}${action}&as=ana`);
      // Then the view names the Action types tab and focuses the action type.
      await browserExpect.poll(() => viewProbe(page), {timeout: 3000})
        .toEqual(snapshot("schema", "Schema · Action types", action, "record_employment"));
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("proposes shipment v2 after previewing its impact", async () => {
    // Given ana on the shipment type.
    const {browser, page, errors, log} = await openSchema(code, SHIPMENT);
    try {
      // When she proposes a new version that adds incoterm and deprecates description.
      await page.getByRole("button", {name: "Propose new version", exact: true}).click();
      await page.getByRole("button", {name: "Add property", exact: true}).click();
      const added = group(page, "New property");
      await added.getByLabel("Label", {exact: true}).fill("Incoterm");
      await browserExpect(added.getByLabel("Name", {exact: true})).toHaveValue("incoterm");
      await group(page, "Property description").getByLabel("Deprecated").check();
      await page.getByLabel("Why", {exact: true}).fill("Track incoterms");
      await page.getByRole("button", {name: "Preview impact", exact: true}).click();
      // Then the preview asks about the exact change and shows its impact.
      await browserExpect(page.getByText("Constraining: 2 visible records will be flagged", {exact: true})).toBeVisible();
      await browserExpect(page.getByText("Pending proposals that will go stale: p4")).toBeVisible();
      await browserExpect(page.getByRole("link", {name: /HL-2/})).toHaveAttribute("href", "/graph?seed=S2");
      const change = {subject: "object_type", type_kind: "object", type_id: "shipment", base_version: 1, status: null,
        reason: "Track incoterms", definition: shipmentV2};
      expect(sentTo(log, "/api/types/preview").map(item => item.body)).toEqual([change]);
      // When she submits it for review.
      await page.getByRole("button", {name: "Submit for review", exact: true}).click();
      // Then exactly one change_type proposal is sent against workspace version 7.
      await browserExpect(page.getByRole("status").filter({hasText: "Proposal sent for review."})).toBeVisible();
      await browserExpect(page.getByRole("link", {name: "Open Review", exact: true})).toHaveAttribute("href",
        "/review?tab=mine");
      const proposals = sentTo(log, "/api/proposals");
      expect(proposals).toHaveLength(1);
      expect(proposals[0]?.body).toEqual({title: "Change Shipment to v2", action: "change_type",
        idempotency_key: expect.stringMatching(UUID), expected_version: 7, evidence_ids: [], type_change: change});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("proposes a status change", async () => {
    // Given ana on the shipment type.
    const {browser, page, errors, log} = await openSchema(code, SHIPMENT);
    try {
      // When she proposes to deprecate it.
      await page.getByRole("button", {name: "Propose status change", exact: true}).click();
      const form = page.getByRole("form", {name: "Status of Shipment"});
      await browserExpect(form.getByLabel("New status", {exact: true})).toHaveValue("deprecated");
      await form.getByLabel("Why", {exact: true}).fill("Replaced by consignment");
      await form.getByRole("button", {name: "Submit for review", exact: true}).click();
      // Then one status proposal is sent with no definition.
      await browserExpect(page.getByRole("status").filter({hasText: "Proposal sent for review."})).toBeVisible();
      expect(sentTo(log, "/api/proposals").map(item => item.body)).toEqual([{title: "Deprecate Shipment",
        action: "change_type", idempotency_key: expect.stringMatching(UUID), expected_version: 7, evidence_ids: [],
        type_change: {subject: "status", type_kind: "object", type_id: "shipment", base_version: 1, definition: null,
          status: "deprecated", reason: "Replaced by consignment"}}]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows a pending type change's diff and live impact", async () => {
    // Given a review queue whose 101st item is ana's pending shipment change, opened by ben.
    const {browser, page, errors, log} = await openSchema(code, "/schema", "ben", {state: {fillers: QUEUE_LIMIT}});
    try {
      // Then every page of the queue is read and the change is listed with its diff.
      await browserExpect(page.getByRole("heading", {name: "Pending type changes (1)", exact: true})).toBeVisible();
      await browserExpect(article(page)).toContainText("Object type shipment: v1 → v2");
      await browserExpect(article(page)).toContainText("Added incoterm");
      await browserExpect(article(page)).toContainText("Why: Track incoterms");
      expect(log.queues.every(params => params.get("tab") === "all" && params.get("limit") === String(QUEUE_LIMIT)))
        .toBe(true);
      expect([...new Set(log.queues.map(params => params.get("offset")))].sort()).toEqual(["100", null]);
      // When ben opens the live impact.
      await article(page).getByText("Impact on records you can see", {exact: true}).click();
      // Then the change is previewed as proposed and counted only over what he can read.
      await browserExpect(article(page).getByText("Constraining: 2 visible records will be flagged", {exact: true}))
        .toBeVisible();
      await browserExpect(article(page).getByText("Counts cover only the records you can read.", {exact: true}))
        .toBeVisible();
      const asked = sentTo(log, "/api/types/preview").map(item => item.body as Record<string, unknown>);
      expect(asked).toHaveLength(1);
      expect(asked[0]).toMatchObject({subject: "object_type", type_kind: "object", type_id: "shipment", base_version: 1,
        status: null, reason: "Track incoterms", definition: {id: "shipment", version: 2}});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("lets ben approve a pending type change and shows vic the reason", async () => {
    // Given ana's pending shipment change, opened by ben.
    const ben = await openSchema(code, "/schema", "ben");
    try {
      // When ben approves it.
      await article(ben.page).getByRole("button", {name: "Approve", exact: true}).click();
      // Then the decision is sent and the change leaves the list.
      await browserExpect(ben.page.getByText("Proposal approved", {exact: true})).toBeVisible();
      expect(sentTo(ben.log, "/api/proposals/tc1/review").map(item => item.body)).toEqual([{decision: "approved"}]);
      await browserExpect(article(ben.page)).toHaveCount(0);
      expect(ben.errors).toEqual([]);
    } finally { await ben.browser.close(); }
    // Given the same change, opened by vic.
    const vic = await openSchema(code, "/schema", "vic");
    try {
      // Then Approve is inert with the higher-Team reason, and clicking it sends nothing.
      const approve = article(vic.page).getByRole("button", {name: "Approve", exact: true});
      await browserExpect(approve).toHaveAttribute("aria-disabled", "true");
      await approve.hover();
      await browserExpect(vic.page.locator('[data-slot="tooltip-content"]')).toHaveText(HIGHER);
      await approve.click({force: true});
      await sleep(300);
      expect(vic.log.sent).toEqual([]);
      expect(vic.errors).toEqual([]);
    } finally { await vic.browser.close(); }
  }, 30000);

  it("reloads the registry on a types change", async () => {
    // Given ben on /schema with a live change feed.
    const live = liveChanges();
    const {browser, page, errors, log, state} = await openSchema(code, "/schema", "ben", {stream: live.stream});
    try {
      const reads = () => log.gets.filter(item => item === "/api/types").length;
      const before = reads();
      await browserExpect(typeList(page).getByRole("button", {name: /^Port/})).toHaveCount(0);
      // When a Port type is approved and the feed reports a types change.
      const port = {kind: "object", id: "port", label: "Port", status: "active", latest_version: 1, versions: [1],
        definition: {id: "port", version: 1, label: "Port", properties: []}};
      (state.types["object_types"] as unknown[]).push(port);
      live.emit([feedEntry("ben", {cause: {kind: "proposal", id: "p9"}, topics: ["types"]})]);
      // Then the registry is read again and lists Port.
      await browserExpect(typeList(page).getByRole("button", {name: /^Port/})).toBeVisible();
      expect(reads()).toBeGreaterThan(before);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("focuses the control a refusal points at and shows the message beside it", async () => {
    // Given a server that refuses the proposal at the third property's kind.
    const refuse = () => ({status: 422, json: {detail: {path: "definition.properties.2.kind",
      message: "declared_crates cannot change from integer to text", rule: "kind"}}});
    const {browser, page, errors} = await openSchema(code, SHIPMENT, "ana", {propose: refuse});
    try {
      await page.getByRole("button", {name: "Propose new version", exact: true}).click();
      await page.getByLabel("Why").fill("Track incoterms");
      await page.getByRole("button", {name: "Submit for review"}).click();
      const kind = page.locator("#type-properties-2-kind");
      await browserExpect(kind).toBeFocused();
      await browserExpect(kind).toHaveAccessibleDescription("declared_crates cannot change from integer to text");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

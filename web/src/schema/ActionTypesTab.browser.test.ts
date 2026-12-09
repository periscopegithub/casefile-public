import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {expectGated} from "../automation/automationTestSupport";
import {bundle} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";
import {HIGHER, SELF, UUID, openSchema, posts, schemaEntry} from "./schemaTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(schemaEntry); }, 60000);

const ACTIONS = "/schema?tab=actions";
const typeRow = (page: Page, label: string) => page.getByRole("group", {name: `Action type ${label}`, exact: true});
const editor = (page: Page) => page.getByLabel("Definition (JSON)", {exact: true});
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

describe("the action types tab", () => {
  it("names each control after its type and starts a new version from the saved draft", async () => {
    // Given ben on Action types, with record_employment v2 saved beside active v1 and a server that refuses the save.
    const refuse = (): Reply => ({status: 422, json: {detail: {path: "definition.edits.0.type",
      message: "Unknown link type owns"}}});
    const {browser, page, errors, log} = await openSchema(code, ACTIONS, "ben", {saveAction: refuse});
    try {
      // Then the draft note and each control name the type.
      await browserExpect(page.getByText("Draft v2 is saved; proposals use v1 until it is activated.")).toBeVisible();
      await browserExpect(page.getByRole("button", {name: "Activate v2 of Record employment"})).toBeVisible();
      await browserExpect(page.getByRole("button", {name: "Deactivate Record employment"})).toBeVisible();
      await browserExpect(page.getByRole("button", {name: "Log for Create link"})).toBeVisible();
      // When he starts a new version.
      await page.getByRole("button", {name: "New version of Record employment"}).click();
      // Then the editor starts from the saved draft.
      await browserExpect(editor(page)).toHaveValue(/"label": "Record employment \(v2\)"/);
      // When he saves it and the server refuses.
      await page.getByRole("button", {name: "Save version"}).click();
      // Then the refusal names the path.
      await browserExpect(page.getByRole("alert")).toContainText("definition.edits.0.type");
      // When he activates v2.
      await page.getByRole("button", {name: "Activate v2 of Record employment"}).click();
      // Then the activation names v2 against the active v1.
      await browserExpect.poll(() => log.sent.length).toBe(2);
      expect(log.sent[1]).toEqual({method: "POST", path: "/api/action-types/record_employment/activation",
        body: {request_id: expect.stringMatching(UUID), version: 2, expected_active_version: 1}});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("saves a JSON definition with a fresh request id", async () => {
    // Given ana on Action types.
    const {browser, page, errors, log} = await openSchema(code, ACTIONS, "ana");
    try {
      // When she starts a new type.
      await page.getByRole("button", {name: "New type", exact: true}).click();
      // Then the template has an approver review and no proposer roles.
      await browserExpect(editor(page)).toHaveValue(/"review": "approver"/);
      expect(await editor(page).inputValue()).not.toContain("proposers");
      // When the definition is not JSON, or has no id.
      await editor(page).fill("{");
      await page.getByRole("button", {name: "Save version", exact: true}).click();
      await browserExpect(page.getByRole("alert")).toHaveText("The definition is not valid JSON.");
      await editor(page).fill('{"label": "No id"}');
      await page.getByRole("button", {name: "Save version", exact: true}).click();
      await browserExpect(page.getByRole("alert")).toHaveText("id: give the type an id.");
      // Then nothing is sent.
      expect(log.sent).toEqual([]);
      // When she saves the template, then a second new type.
      await page.getByRole("button", {name: "New type", exact: true}).click();
      const template = JSON.parse(await editor(page).inputValue()) as Record<string, unknown>;
      await page.getByRole("button", {name: "Save version", exact: true}).click();
      await browserExpect(editor(page)).toHaveCount(0);
      await page.getByRole("button", {name: "New type", exact: true}).click();
      await editor(page).fill(JSON.stringify({...template, id: "record_meeting", label: "Record meeting"}));
      await page.getByRole("button", {name: "Save version", exact: true}).click();
      await browserExpect(editor(page)).toHaveCount(0);
      // Then each save is sent once with the exact definition and its own request id.
      const first = posts(log, "/api/action-types/record_relationship/versions");
      const second = posts(log, "/api/action-types/record_meeting/versions");
      expect(first.map(item => (item.body as {definition: unknown}).definition)).toEqual([template]);
      expect(second).toHaveLength(1);
      const ids = [...first, ...second].map(item => (item.body as {request_id: string}).request_id);
      expect(ids.every(id => UUID.test(id))).toBe(true);
      expect(new Set(ids).size).toBe(2);
      // And the new types are listed as custom types.
      await browserExpect(typeRow(page, "Record relationship")).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows ana Activate disabled with the reason and lets ben activate", async () => {
    // Given record_employment: ana saved v2; gil saved the active v1.
    const ana = await openSchema(code, ACTIONS, "ana");
    try {
      // Then ana's Activate v2 is inert with You proposed this change, and Deactivate with the higher-Team reason.
      const row = typeRow(ana.page, "Record employment");
      await expectGated(ana.page, row, "Activate v2", SELF);
      await expectGated(ana.page, row, "Deactivate", HIGHER);
      await sleep(300);
      expect(ana.log.sent).toEqual([]);
      expect(ana.errors).toEqual([]);
    } finally { await ana.browser.close(); }
    // Given the same type, opened by ben.
    const ben = await openSchema(code, ACTIONS, "ben");
    try {
      // When ben activates v2.
      await typeRow(ben.page, "Record employment").getByRole("button", {name: "Activate v2 of Record employment"}).click();
      // Then v2 is activated against v1 and the list shows it active.
      await browserExpect.poll(() => posts(ben.log, "/activation").length).toBe(1);
      expect(posts(ben.log, "/activation")[0]?.body).toEqual({request_id: expect.stringMatching(UUID), version: 2,
        expected_active_version: 1});
      await browserExpect(typeRow(ben.page, "Record employment (v2)")).toContainText("active v2");
      expect(ben.errors).toEqual([]);
    } finally { await ben.browser.close(); }
  }, 30000);

  it("shows vic Activate and Deactivate disabled with the higher-Team reason and sends nothing", async () => {
    // Given record_employment: ana saved v2 beside the active v1, opened by vic, who cannot approve either.
    const {browser, page, errors, log} = await openSchema(code, ACTIONS, "vic");
    try {
      const row = typeRow(page, "Record employment");
      // Then Activate v2 and Deactivate are inert, each with Only a higher Team or a global approver can approve this change.
      await expectGated(page, row, "Activate v2", HIGHER);
      await expectGated(page, row, "Deactivate", HIGHER);
      // And eligibility was asked for exactly the offered versions.
      expect(log.gets).toContain("/api/action-types/record_employment/versions/2/approval");
      expect(log.gets).toContain("/api/action-types/record_employment/versions/1/approval");
      // And no write is sent.
      await sleep(300);
      expect(log.sent).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("lists built-in types with their review and no activation", async () => {
    // Given ben on Action types.
    const {browser, page, errors, log} = await openSchema(code, ACTIONS, "ben");
    try {
      // Then each built-in reads its id and review and offers only its log.
      const task = typeRow(page, "Create task"), link = typeRow(page, "Create link");
      await browserExpect(task).toContainText("create_task · review: automatic");
      await browserExpect(link).toContainText("create_link · review: approver");
      for (const row of [task, link]) {
        await browserExpect(row.getByRole("button")).toHaveCount(1);
        await browserExpect(row.getByRole("button", {name: /^Log for /})).toBeVisible();
      }
      // And no eligibility is asked for a built-in.
      expect(log.gets.filter(path => /\/action-types\/create_(task|link)\//.test(path))).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows a type's proposal log", async () => {
    // Given ben on Action types.
    const {browser, page, errors} = await openSchema(code, ACTIONS, "ben");
    try {
      // When he opens record_employment's log.
      await page.getByRole("button", {name: "Log for Record employment", exact: true}).click();
      // Then each proposal reads with its version, status, proposer and reviewer.
      const record = page.locator('[aria-label="record_employment log"]');
      await browserExpect(record.getByRole("heading", {name: "Log · record_employment", exact: true})).toBeVisible();
      await browserExpect(record).toContainText("Hire Ada · v1 · approved · proposed by ana · reviewed by ben");
      // When he opens a log with no proposals.
      await page.getByRole("button", {name: "Log for Create task", exact: true}).click();
      // Then it says so.
      await browserExpect(page.locator('[aria-label="create_task log"]')).toContainText("No proposals yet.");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

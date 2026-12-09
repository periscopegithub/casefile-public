import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {DECISION, datasetJson, HIGHER, insightsEntry, insightsLocation, mappingJson, openInsights, params, posts,
  readyState, revisionJson, runJson, SELF, UUID} from "./insightsTestSupport";
import type {InsightsLog} from "./insightsTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(insightsEntry); }, 60000);

const ACKNOWLEDGE = "I inspected this exact result, input, source lineage and historical quality report.";
const OPEN = "/insights?summary=balances&dataset=accounts";
const APPROVE = "/api/summaries/balances/runs/run-1/approve";
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
const run = (page: Page, id = "run-1") => page.getByRole("article", {name: `Summary run ${id}`, exact: true});
const heading = (page: Page, text: string) => page.getByRole("heading", {name: text, exact: true});

async function expectGated(page: Page, reason: string, log: InsightsLog) {
  const publish = run(page).getByRole("button", {name: "Publish summary result", exact: true});
  await browserExpect(publish).toHaveAttribute("aria-disabled", "true");
  await browserExpect(run(page).getByRole("button", {name: "Reject summary result", exact: true})).toHaveCount(0);
  await browserExpect(page.getByRole("checkbox", {name: ACKNOWLEDGE})).toHaveCount(0);
  expect(log.gets).toContain("/api/summaries/balances/runs/run-1/approval");
  await publish.hover();
  await browserExpect(page.locator('[data-slot="tooltip-content"]')).toHaveText(reason);
  await publish.click({force: true});
  await sleep(500);
  expect(posts(log, APPROVE)).toEqual([]);
}

describe("the summary flow", () => {
  it("creates a summary, saves a definition and queues a preview with the workspace version", async () => {
    // Given ana, no summaries, and the approved Accounts dataset revision with its mapping.
    const state = {datasets: [datasetJson()], revisions: {accounts: [revisionJson()]}, mappings: {accounts: [mappingJson()]}};
    const {browser, page, errors, log} = await openInsights(code, "/insights", "ana", {state});
    try {
      await browserExpect(page.getByText("No summaries yet. Create one, then save a definition for an approved dataset.",
        {exact: true})).toBeVisible();
      // When she creates the Balances summary.
      const form = page.getByRole("form", {name: "New summary"});
      await form.getByLabel("Summary name").fill("Balances");
      await form.getByRole("button", {name: "Create summary", exact: true}).click();
      // Then exactly its name is sent, she is told, and the summary opens without a dataset.
      await browserExpect.poll(() => posts(log, "/api/summaries").length).toBe(1);
      expect(posts(log, "/api/summaries")[0]?.body).toEqual({name: "Balances", request_id: expect.stringMatching(UUID)});
      await browserExpect(page.getByText("Summary created", {exact: true})).toBeVisible();
      await browserExpect.poll(async () => params(await insightsLocation(page)).get("summary")).toBe("s-1");
      await browserExpect(page.getByRole("heading", {level: 2, name: "Balances", exact: true})).toBeVisible();
      await browserExpect(page.getByText("Choose the dataset this summary counts.", {exact: true})).toBeVisible();
      // When she chooses the dataset.
      await page.getByLabel("Dataset", {exact: true}).selectOption("accounts");
      await browserExpect.poll(async () => params(await insightsLocation(page)).get("dataset")).toBe("accounts");
      // And she groups by currency, keeps the row count and adds a sum of balances.
      await page.getByRole("button", {name: "Add grouping", exact: true}).click();
      await page.getByLabel("Grouping 1", {exact: true}).selectOption("currency");
      await page.getByRole("button", {name: "Add measure", exact: true}).click();
      await page.getByLabel("Measure 2 name", {exact: true}).fill("Balance");
      await page.getByLabel("Measure 2 operation", {exact: true}).selectOption("sum");
      await page.getByLabel("Measure 2 property", {exact: true}).selectOption("balance_minor");
      await page.getByRole("button", {name: "Save new definition version", exact: true}).click();
      // Then exactly that definition is saved for the dataset.
      await browserExpect.poll(() => posts(log, "/api/summaries/s-1/versions").length).toBe(1);
      expect(posts(log, "/api/summaries/s-1/versions")[0]?.body).toEqual({dataset_id: "accounts", group_by: ["currency"],
        measures: [{op: "count", name: "Rows"}, {op: "sum", name: "Balance", property: "balance_minor",
          currency_property: null}], request_id: expect.stringMatching(UUID)});
      // When she queues a preview of the approved revision.
      await page.getByLabel("Approved input revision", {exact: true}).selectOption("input-1");
      await page.getByRole("button", {name: "Queue summary preview", exact: true}).click();
      // Then the preview binds the definition, the revision and the workspace version 7.
      await browserExpect.poll(() => posts(log, "/api/summaries/s-1/runs").length).toBe(1);
      const body = posts(log, "/api/summaries/s-1/runs")[0]?.body as Record<string, unknown>;
      expect(body).toEqual({definition_version: 1, input_revision_id: "input-1", expected_version: 7,
        request_id: expect.stringMatching(UUID)});
      expect(body).not.toHaveProperty("expected_case_version");
      // And the queued run shows.
      await browserExpect(heading(page, "Definition v1 · queued").or(heading(page, "Definition v1 · ready"))).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows ana Publish disabled with You proposed this change", async () => {
    // Given ana, who prepared the ready run.
    const {browser, page, errors, log} = await openInsights(code, OPEN, "ana", {state: readyState("ana")});
    try {
      await browserExpect(heading(page, "Definition v1 · ready")).toBeVisible();
      // Then Publish is inert with the server's reason, and nothing else is offered.
      await expectGated(page, SELF, log);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("lets ben publish with the exact decision bindings", async () => {
    // Given ben, who may approve ana's ready run.
    const {browser, page, errors, log} = await openInsights(code, OPEN, "ben", {state: readyState("ana")});
    try {
      const publish = run(page).getByRole("button", {name: "Publish summary result", exact: true});
      // Then Publish waits for the acknowledgement.
      await browserExpect(publish).toBeDisabled();
      // When he acknowledges the exact result and publishes it.
      await page.getByRole("checkbox", {name: ACKNOWLEDGE}).check();
      await browserExpect(publish).toBeEnabled();
      await publish.click();
      // Then the decision carries exactly the run's nine bindings, the acknowledgement and a request id.
      await browserExpect.poll(() => posts(log, APPROVE).length).toBe(1);
      expect(posts(log, APPROVE)[0]?.body).toEqual({definition_version: 1, input_revision_id: "input-1",
        expected_version: 7, engine_version: "1", ...DECISION, acknowledged: true, request_id: expect.stringMatching(UUID)});
      // And he is told, and the run is published.
      await browserExpect(page.getByText("Summary result published", {exact: true})).toBeVisible();
      await browserExpect(heading(page, "Definition v1 · published")).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows vic the higher-Team reason", async () => {
    // Given vic, whose Team may not approve ana's run.
    const {browser, page, errors, log} = await openInsights(code, OPEN, "vic", {state: readyState("ana")});
    try {
      await browserExpect(heading(page, "Definition v1 · ready")).toBeVisible();
      // Then Publish is inert with the higher-Team reason.
      await expectGated(page, HIGHER, log);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("polls a queued preview until it is ready", async () => {
    // Given ana's queued preview, which the server finishes five seconds after its first read.
    const state = {...readyState("ana"), runs: {balances: [runJson("queued")]}};
    const {browser, page, errors, log} = await openInsights(code, OPEN, "ana", {state, readyAfterMs: 5000});
    try {
      // Then it is first shown as a persistent job.
      await browserExpect(heading(page, "Definition v1 · queued")).toBeVisible();
      await browserExpect(page.getByText("Persistent preview job job-1 is queued. This view polls while work is active.",
        {exact: true})).toBeVisible();
      const before = log.gets.filter(path => path === "/api/summaries/balances/runs").length;
      // And without a reload or a change it becomes ready, read again by polling.
      await browserExpect(heading(page, "Definition v1 · ready")).toBeVisible({timeout: 10000});
      expect(log.gets.filter(path => path === "/api/summaries/balances/runs").length).toBeGreaterThan(before);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("downloads a contributing row's original upload", async () => {
    // Given vic reading the published run.
    const state = {...readyState("ana"), runs: {balances: [runJson("published")]}};
    const {browser, page, errors, log} = await openInsights(code, OPEN, "vic", {state});
    try {
      await browserExpect(heading(page, "Definition v1 · published")).toBeVisible();
      // When he inspects the balance contributions.
      await run(page).getByRole("button", {name: "Inspect Balance contributions (1)", exact: true}).click();
      // Then the contributing row shows its exact source excerpt.
      await browserExpect(page.getByText('A-1,"9007199254740993.001",USD', {exact: true}).first()).toBeVisible();
      // When he downloads its original upload.
      const waiting = page.waitForEvent("download");
      await page.getByRole("button", {name: "Download original upload · accounts · row 1", exact: true}).first().click();
      const download = await waiting;
      // Then the upload is read from its unscoped path and saved under its fallback name.
      expect(log.gets).toContain("/api/datasets/accounts/uploads/u-1/source");
      expect(download.suggestedFilename()).toMatch(/^u-1-original/);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

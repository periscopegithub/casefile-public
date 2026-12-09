import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, origin} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {bytes, dataEntry, dataLocation, dataPath, datasetJson, filler, HIGHER, mappingJson, openData, peopleJson,
  readyRevision, SELF, uploadJson, UUID} from "./dataTestSupport";
import type {DataLog} from "./dataTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(dataEntry); }, 60000);

const INSPECTED = "I have inspected this revision and its exact review bindings.";
const STALE = "Stale preview: the workspace version has changed. Refresh and prepare a new preview before approval.";
const STALE_REFUSAL = "Preview is stale; create a new preview against the current workspace";
const RETRY = "If a response was lost, retry the same action; it reuses its request ID.";
const NOT_UTF8 = "Upload must be UTF-8";
const DECISION_KEYS = ["reference_manifest", "pipeline", "engine_version", "output_sha256", "source_sha256",
  "mapping_version", "preview_digest", "expected_version", "request_id", "acknowledged", "quality_policy_version",
  "quality_report_digest", "acknowledged_warning_ids"];

const reviewing = (revisions: readonly unknown[] = [readyRevision()]) => ({state: {
  datasets: [datasetJson()], uploads: {"d-1": [uploadJson()]}, mappings: {"d-1": [mappingJson()]},
  revisions: {"d-1": [...revisions]},
}});
const article = (page: Page, number: number) => page.getByRole("article", {name: `Revision ${number}`, exact: true});
const heading = (page: Page, text: string) => page.getByRole("heading", {name: text, exact: true});
const posts = (log: DataLog, suffix: string) =>
  log.sent.filter(item => item.method === "POST" && item.path.endsWith(suffix));
const params = (location: string) => new URLSearchParams(location.split("?")[1] ?? "");
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

async function expectGated(page: Page, number: number, reason: string, log: DataLog) {
  const approve = article(page, number).getByRole("button", {name: "Approve revision", exact: true});
  await browserExpect(approve).toHaveAttribute("aria-disabled", "true");
  await browserExpect(article(page, number).getByRole("button", {name: "Reject revision", exact: true})).toHaveCount(0);
  await browserExpect(page.getByRole("checkbox", {name: INSPECTED})).toHaveCount(0);
  await approve.hover();
  await browserExpect(page.locator('[data-slot="tooltip-content"]')).toHaveText(reason);
  await approve.click({force: true});
  await sleep(500);
  expect(posts(log, "/approve")).toEqual([]);
}

describe("the dataset flow", () => {
  it("creates a dataset, uploads a file, maps it and prepares a preview", async () => {
    // Given ana on the Datasets tab with no datasets.
    const {browser, page, errors, log} = await openData(code, "/data");
    try {
      // When she opens the New dataset dialog.
      await page.getByRole("button", {name: "New dataset", exact: true}).click();
      const dialog = page.getByRole("dialog", {name: "New dataset"});
      await browserExpect(dialog).toBeVisible();
      // Then a deprecated type is not offered.
      const typeSelect = dialog.getByLabel("Existing type");
      await browserExpect(typeSelect.locator("option", {hasText: "Person · v1"})).toHaveCount(1);
      await browserExpect(typeSelect.locator("option", {hasText: "Old person"})).toHaveCount(0);
      // When she creates People v1 as a Person dataset.
      await dialog.getByLabel("Dataset name").fill("People v1");
      await dialog.getByLabel("Dataset kind").selectOption({label: "Objects"});
      await typeSelect.selectOption({label: "Person · v1"});
      await dialog.getByRole("button", {name: "Create dataset", exact: true}).click();
      // Then the dataset is created with exactly the form's fields and opened.
      await browserExpect.poll(() => posts(log, "/api/datasets").length).toBe(1);
      expect(posts(log, "/api/datasets")[0]?.body).toEqual({name: "People v1", kind: "object", type_id: "person",
        type_version: 1, request_id: expect.stringMatching(UUID)});
      await browserExpect.poll(async () => params(await dataLocation(page)).get("dataset")).toBe("d-1");
      // When she uploads a JSON array of people.
      await page.getByLabel("CSV or JSON file").setInputFiles({name: "people-v1.json", mimeType: "application/json",
        buffer: peopleJson()});
      await page.getByRole("button", {name: "Upload source", exact: true}).click();
      // Then the file is sent under its name and media type.
      await browserExpect.poll(() => posts(log, "/api/datasets/d-1/uploads").length).toBe(1);
      const upload = posts(log, "/api/datasets/d-1/uploads")[0];
      expect(params(upload?.search ?? "").get("filename")).toBe("people-v1.json");
      expect(upload?.contentType).toMatch(/^application\/json/);
      // When she maps the identity, the display name, nationality and an ignored field.
      await page.getByLabel("Stable source ID field").selectOption("source_id");
      await page.getByLabel("Display name field").selectOption("display_name");
      await page.getByLabel("Map nationality").selectOption({label: "Nationality · text · nullable"});
      await page.getByLabel("Map metadata").selectOption({label: "Explicitly ignore"});
      await page.getByRole("button", {name: "Save mapping version", exact: true}).click();
      // Then the exact recipe is saved and its version is selected at once.
      await browserExpect.poll(() => posts(log, "/api/datasets/d-1/mappings").length).toBe(1);
      expect(posts(log, "/api/datasets/d-1/mappings")[0]?.body).toEqual({source_id_field: "source_id",
        display_name_field: "display_name", properties: {nationality: "nationality"}, ignored_fields: ["metadata"],
        source: null, target: null, request_id: expect.stringMatching(UUID)});
      const saved = page.getByLabel("Saved mapping version");
      await browserExpect(saved).toHaveValue("1");
      await browserExpect(saved.locator("option:checked")).toHaveText(/^Version 1/);
      // When she asks for a preview.
      await page.getByRole("button", {name: "Validate and preview", exact: true}).click();
      // Then the preview binds the upload, the mapping and the workspace version.
      await browserExpect.poll(() => posts(log, "/api/datasets/d-1/previews").length).toBe(1);
      expect(posts(log, "/api/datasets/d-1/previews")[0]?.body).toEqual({upload_id: "u-1", mapping_version: 1,
        expected_version: 7, pipeline: null, request_id: expect.stringMatching(UUID)});
      // And the revision is queued, then ready for review.
      await browserExpect(heading(page, "Revision 1 · Queued")).toBeVisible();
      await browserExpect(heading(page, "Revision 1 · Ready for review")).toBeVisible({timeout: 5000});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows a disabled Approve with the exact reason to the person who prepared the revision", async () => {
    // Given ana, who prepared the ready revision.
    const {browser, page, errors, log} = await openData(code, "/data?tab=datasets&dataset=d-1", "ana", reviewing());
    try {
      await browserExpect(heading(page, "Revision 1 · Ready for review")).toBeVisible();
      // Then Approve is inert with the server's reason, and nothing else is offered.
      await expectGated(page, 1, SELF, log);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("approves a revision with its exact bindings once inspected", async () => {
    // Given ben, who may approve ana's ready revision.
    const {browser, page, errors, log} = await openData(code, "/data?tab=datasets&dataset=d-1", "ben", reviewing());
    try {
      const approve = article(page, 1).getByRole("button", {name: "Approve revision", exact: true});
      // Then Approve waits for the inspection acknowledgement.
      await browserExpect(approve).toBeDisabled();
      // When he acknowledges and approves.
      await page.getByRole("checkbox", {name: INSPECTED}).check();
      await browserExpect(approve).toBeEnabled();
      await approve.click();
      // Then the decision carries exactly the revision's review bindings.
      await browserExpect.poll(() => posts(log, "/api/datasets/d-1/revisions/r-1/approve").length).toBe(1);
      const body = posts(log, "/api/datasets/d-1/revisions/r-1/approve")[0]?.body as Record<string, unknown>;
      expect(body).toMatchObject({source_sha256: "a".repeat(64), mapping_version: 1, preview_digest: "b".repeat(64),
        expected_version: 7, acknowledged: true, pipeline: null, quality_report_digest: null,
        acknowledged_warning_ids: []});
      expect(body.request_id).toMatch(UUID);
      expect(Object.keys(body).filter(key => !DECISION_KEYS.includes(key))).toEqual([]);
      // And he is told, and the revision is approved by him.
      await browserExpect(page.getByText("Revision approved", {exact: true})).toBeVisible();
      await browserExpect(heading(page, "Revision 1 · Approved")).toBeVisible();
      await browserExpect(page.getByText(/^Decision by ben/)).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("rejects a revision and shows the server's refusal verbatim", async () => {
    // Given ben, two ready revisions, and a server that refuses approval of the second as stale.
    const second = readyRevision({id: "r-2", number: 2, request_id: "00000000-0000-4000-8000-000000000033"});
    const {browser, page, errors, log} = await openData(code, "/data?tab=datasets&dataset=d-1", "ben", {
      ...reviewing([readyRevision(), second]),
      decide: path => path.endsWith("/revisions/r-2/approve") ? {status: 409, json: {detail: STALE_REFUSAL}} : undefined,
    });
    try {
      // When he acknowledges and rejects the first.
      const first = article(page, 1);
      await browserExpect(first.getByRole("button", {name: "Reject revision", exact: true})).toBeDisabled();
      await first.getByRole("checkbox", {name: INSPECTED}).check();
      await first.getByRole("button", {name: "Reject revision", exact: true}).click();
      // Then he is told it was rejected.
      await browserExpect(page.getByText("Revision rejected", {exact: true})).toBeVisible();
      await browserExpect(heading(page, "Revision 1 · Rejected")).toBeVisible();
      expect(posts(log, "/api/datasets/d-1/revisions/r-1/reject")).toHaveLength(1);
      // When he approves the second and the server refuses.
      const other = article(page, 2);
      await other.getByRole("checkbox", {name: INSPECTED}).check();
      await other.getByRole("button", {name: "Approve revision", exact: true}).click();
      // Then the server's sentence shows verbatim and the revision is unchanged.
      await browserExpect(page.getByRole("alert").filter({hasText: STALE_REFUSAL}).first()).toBeVisible();
      await browserExpect(page.getByText(STALE_REFUSAL, {exact: true})).toBeVisible();
      // And the retry advice shows, because the decision carries a request ID.
      await browserExpect(page.getByText(RETRY, {exact: true})).toBeVisible();
      await browserExpect(heading(page, "Revision 2 · Ready for review")).toBeVisible();
      expect(posts(log, "/api/datasets/d-1/revisions/r-2/approve")).toHaveLength(1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("marks a preview stale when the workspace version moved on", async () => {
    // Given ben, a revision prepared at version 7 and a workspace at version 8.
    const options = reviewing();
    const {browser, page, errors, log} = await openData(code, "/data?tab=datasets&dataset=d-1", "ben",
      {state: {...options.state, version: 8}});
    try {
      // Then the stale sentence shows.
      await browserExpect(page.getByText(STALE, {exact: true})).toBeVisible();
      // And Approve stays disabled after acknowledgement.
      await page.getByRole("checkbox", {name: INSPECTED}).check();
      await browserExpect(article(page, 1).getByRole("button", {name: "Approve revision", exact: true})).toBeDisabled();
      expect(posts(log, "/approve")).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the read-only Team's reason", async () => {
    // Given vic, whose Team reads but can't approve.
    const {browser, page, errors, log} = await openData(code, "/data?tab=datasets&dataset=d-1", "vic", reviewing());
    try {
      await browserExpect(heading(page, "Revision 1 · Ready for review")).toBeVisible();
      // Then Approve is inert with the higher-Team reason.
      await expectGated(page, 1, HIGHER, log);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("lists datasets with their latest runs and opens one", async () => {
    // Given two datasets, one with a ready revision.
    const {browser, page, errors, log} = await openData(code, "/data", "ana", {state: {
      datasets: [datasetJson(), datasetJson({id: "d-2", name: "Officers v1"})],
      uploads: {"d-1": [uploadJson()]}, mappings: {"d-1": [mappingJson()]}, revisions: {"d-1": [readyRevision()]},
    }});
    try {
      // Then each row names its type, runs and policy.
      const table = page.getByRole("table", {name: "Datasets"});
      const row = table.locator('tr[data-dataset-id="d-1"]');
      await browserExpect(row).toContainText("People v1");
      await browserExpect(row).toContainText("Objects · Person · v1");
      await browserExpect(row).toContainText("Revision 1 · Ready for review");
      await browserExpect(row).toContainText("Not evaluated");
      await browserExpect(table.locator('tr[data-dataset-id="d-2"]')).toContainText("Officers v1");
      // When she opens People v1.
      await page.getByRole("button", {name: "Open dataset People v1", exact: true}).click();
      // Then the URL names it and its section shows.
      await browserExpect.poll(async () => params(await dataLocation(page)).get("dataset")).toBe("d-1");
      await browserExpect(page.getByRole("region", {name: "Dataset People v1"})).toBeVisible();
      await browserExpect(row).toHaveAttribute("aria-selected", "true");
      // When a revision that does not exist is linked.
      await page.goto(`${origin}${dataPath("/data?tab=datasets&dataset=d-1&revision=r-9")}`);
      // Then the screen says so.
      await browserExpect(page.getByText("There is no revision with this ID, or you can't open it.", {exact: true}))
        .toBeVisible();
      expect(log.sent).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows an upload refusal verbatim without the request-ID retry advice", async () => {
    // Given ana on a dataset without uploads, and a server that refuses the bytes.
    const {browser, page, errors, log} = await openData(code, "/data?tab=datasets&dataset=d-1", "ana", {
      state: {datasets: [datasetJson()]},
      upload: () => ({status: 400, json: {detail: NOT_UTF8}}),
    });
    try {
      // When she uploads a file and the server refuses it.
      await page.getByLabel("CSV or JSON file").setInputFiles({name: "people-v1.json", mimeType: "application/json",
        buffer: peopleJson()});
      await page.getByRole("button", {name: "Upload source", exact: true}).click();
      // Then the server's sentence shows verbatim.
      await browserExpect(page.getByRole("alert").filter({hasText: NOT_UTF8}).first()).toBeVisible();
      await browserExpect(page.getByText(NOT_UTF8, {exact: true})).toBeVisible();
      expect(posts(log, "/api/datasets/d-1/uploads")).toHaveLength(1);
      // And no retry advice shows, because an upload carries no request ID.
      await browserExpect(page.getByText(RETRY, {exact: true})).toHaveCount(0);
      // When she then chooses another file.
      await page.getByLabel("CSV or JSON file").setInputFiles({name: "people-v2.json", mimeType: "application/json",
        buffer: peopleJson()});
      // Then the earlier refusal no longer shows.
      await browserExpect(page.getByText(NOT_UTF8, {exact: true})).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("refuses a path-like or oversized upload before sending it", async () => {
    // Given ana on a dataset without uploads.
    const {browser, page, errors, log} = await openData(code, "/data?tab=datasets&dataset=d-1", "ana",
      {state: {datasets: [datasetJson()]}});
    try {
      const input = page.getByLabel("CSV or JSON file");
      const send = page.getByRole("button", {name: "Upload source", exact: true});
      for (const [file, problem] of [
        [{name: "people-big.json", mimeType: "application/json", buffer: filler(3 * 1024 * 1024)},
          "Choose a file no larger than 2 MiB."],
        [{name: "people-v1.zip", mimeType: "application/zip", buffer: bytes("PK")},
          "Choose a local .csv or .json file, not a path, archive or URL."],
      ] as const) {
        // When she chooses a file the server would refuse.
        await input.setInputFiles(file);
        if (await send.isEnabled()) await send.click();
        // Then the problem shows and nothing is sent.
        await browserExpect(page.getByText(problem, {exact: true})).toBeVisible();
      }
      await sleep(300);
      expect(posts(log, "/uploads")).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

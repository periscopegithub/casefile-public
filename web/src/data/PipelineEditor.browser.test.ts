import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, origin} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {dataEntry, dataLocation, dataPath, datasetJson, openData, pipelineJson, pipelineVersionJson, settleData,
  uploadJson, UUID, viewProbe} from "./dataTestSupport";
import type {DataLog} from "./dataTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(dataEntry); }, 60000);

const NO_DATASET = "Choose a dataset with an uploaded file. The editor checks each step against that file's fields.";
const JOIN_NOT_READY = "Choose an available approved reference and valid output fields before saving or previewing this recipe.";
const MOVED_AHEAD = "Step 1: first_clean is unavailable. Move its producing step earlier or choose an existing field.";

const people = uploadJson({fields: ["source_id", "first_name", "last_name"], row_count: 1,
  sample_rows: [{number: 1, locator: "row 1", values: {source_id: "001", first_name: " Mira ", last_name: " Tan "}}]});
const state = (extra: object = {}) => ({state: {
  datasets: [datasetJson(), datasetJson({id: "d-2", name: "Officers v1"})], uploads: {"d-1": [people]}, ...extra,
}});
const posts = (log: DataLog, path: string) => log.sent.filter(item => item.method === "POST" && item.path === path);
const params = (location: string) => new URLSearchParams(location.split("?")[1] ?? "");
const save = (page: Page) => page.getByRole("button", {name: "Save pipeline version", exact: true});
const focusOf = async (page: Page) => (await viewProbe(page) as {focus_id?: unknown} | null)?.focus_id;

async function newPipeline(page: Page, name: string) {
  await page.getByLabel("Named pipeline").selectOption({label: "Create a named pipeline"});
  await page.getByLabel("Pipeline name").fill(name);
}

async function addStep(page: Page, op: string) {
  await page.getByLabel("Add transformation").selectOption(op);
}

describe("the pipeline editor", () => {
  it("asks for a dataset with an upload first", async () => {
    // Given ana on the Pipelines tab with no dataset chosen.
    const {browser, page, errors} = await openData(code, "/data?tab=pipelines", "ana", state());
    try {
      // Then she is asked for a dataset with an upload.
      await browserExpect(page.getByText(NO_DATASET, {exact: true})).toBeVisible();
      // When she chooses a dataset without uploads.
      await page.getByLabel("Dataset", {exact: true}).selectOption({label: "Officers v1 · Objects"});
      // Then she is sent to upload a file first.
      await browserExpect(page.getByText("Upload a source file to this dataset first.", {exact: true})).toBeVisible();
      await browserExpect(page.getByRole("link", {name: "Open the Datasets tab", exact: true}))
        .toHaveAttribute("href", "/data?tab=datasets&dataset=d-2");
      await browserExpect(page.getByRole("region", {name: "Transformation pipeline"})).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("creates a named pipeline and saves an ordered version", async () => {
    // Given ana on the Pipelines tab of a dataset with an upload.
    const {browser, page, errors, log} = await openData(code, "/data?tab=pipelines&dataset=d-1", "ana", state());
    try {
      // When she creates People cleanup with one trim step and saves it.
      await newPipeline(page, "People cleanup");
      await addStep(page, "trim");
      await page.getByLabel("Input field").first().selectOption("first_name");
      await page.getByLabel("New output field").first().fill("first_clean");
      await save(page).click();
      // Then the pipeline and its ordered version are sent.
      await browserExpect.poll(() => posts(log, "/api/pipelines/p-1/versions").length).toBe(1);
      expect(posts(log, "/api/pipelines").map(item => item.body)).toEqual([{name: "People cleanup",
        request_id: expect.stringMatching(UUID)}]);
      expect(posts(log, "/api/pipelines/p-1/versions")[0]?.body).toEqual({steps: [{op: "trim", field: "first_name",
        output: "first_clean"}], request_id: expect.stringMatching(UUID)});
      // And the saved version is selected, linked and in view.
      await browserExpect(page.getByText("Selected immutable version 1. Editing creates a new draft.", {exact: true}))
        .toBeVisible();
      await browserExpect.poll(async () => params(await dataLocation(page)).get("pipeline")).toBe("p-1");
      await browserExpect.poll(() => focusOf(page)).toBe("p-1");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("reorders and removes steps and blocks a consumer moved ahead of its producer", async () => {
    // Given ana drafting a trim and a concat of its output.
    const {browser, page, errors} = await openData(code, "/data?tab=pipelines&dataset=d-1", "ana", state());
    try {
      await newPipeline(page, "People cleanup");
      await addStep(page, "trim");
      await page.getByLabel("Input field").first().selectOption("first_name");
      await page.getByLabel("New output field").first().fill("first_clean");
      await addStep(page, "concat");
      await page.getByLabel("Input 1", {exact: true}).selectOption("first_clean");
      await page.getByLabel("New output field").nth(1).fill("full_name");
      await browserExpect(save(page)).toBeEnabled();
      // When she moves the concat ahead of the trim.
      await page.getByRole("button", {name: "Move step 2 up", exact: true}).click();
      // Then the missing input is named and saving is blocked.
      await browserExpect(page.getByText(MOVED_AHEAD, {exact: true})).toBeVisible();
      await browserExpect(save(page)).toBeDisabled();
      // When she removes the misplaced step.
      await page.getByRole("button", {name: "Remove step 1", exact: true}).click();
      // Then the problem is gone and the trim can be saved.
      await browserExpect(page.getByText(MOVED_AHEAD, {exact: true})).toHaveCount(0);
      await browserExpect(page.getByRole("button", {name: "Remove step 2", exact: true})).toHaveCount(0);
      await browserExpect(save(page)).toBeEnabled();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("needs an approved reference before a join recipe can be saved", async () => {
    // Given ana drafting a join.
    const {browser, page, errors, log} = await openData(code, "/data?tab=pipelines&dataset=d-1", "ana", state());
    try {
      await newPipeline(page, "Bank enrichment");
      await addStep(page, "join");
      // Then she is told to choose an approved reference first.
      await browserExpect(page.getByText(JOIN_NOT_READY, {exact: true})).toBeVisible();
      await browserExpect(save(page)).toBeDisabled();
      await browserExpect.poll(() => log.gets.filter(path => path.startsWith("/api/join-references")).length)
        .toBeGreaterThan(0);
      // When she pins Institutions and includes its country as a new field.
      await page.getByLabel("Approved reference revision").selectOption({label: "Institutions · revision 1 · 2 rows"});
      await page.getByRole("checkbox", {name: "Include country", exact: true}).check();
      await page.getByLabel("Derived output for country").fill("bank_country");
      // Then the recipe can be saved.
      await browserExpect(page.getByText(JOIN_NOT_READY, {exact: true})).toHaveCount(0);
      await browserExpect(save(page)).toBeEnabled();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("keeps a deep-linked pipeline and drops an unknown one", async () => {
    // Given a saved pipeline p-1 with version 1, and a recorder of every location the page shows.
    const {browser, page, errors, log} = await openData(code, "/data?tab=pipelines&dataset=d-1", "ana",
      state({pipelines: [pipelineJson()], versions: {"p-1": [pipelineVersionJson()]}}));
    try {
      await page.addInitScript(() => {
        const seen: string[] = [], urls: string[] = [];
        Object.assign(window, {seenLocations: seen, seenUrls: urls});
        const record = () => {
          const text = document.getElementById("location-probe")?.textContent ?? null;
          if (text !== null && seen.at(-1) !== text) seen.push(text);
        };
        new MutationObserver(record).observe(document, {subtree: true, childList: true, characterData: true});
        for (const name of ["pushState", "replaceState"] as const) {
          const original = history[name].bind(history);
          history[name] = (data: unknown, unused: string, url?: string | URL | null) => {
            if (url !== undefined && url !== null) urls.push(String(url));
            original(data, unused, url);
          };
        }
      });
      // When the pipeline is deep-linked.
      await page.goto(`${origin}${dataPath("/data?tab=pipelines&dataset=d-1&pipeline=p-1")}`);
      await browserExpect(page.getByLabel("Named pipeline")).toBeVisible();
      await settleData(log);
      // Then it stays selected, linked and in view, and no location ever dropped it.
      expect(params(await dataLocation(page)).get("pipeline")).toBe("p-1");
      await browserExpect(page.getByLabel("Named pipeline")).toHaveValue("p-1");
      await browserExpect.poll(() => focusOf(page)).toBe("p-1");
      const seen = await page.evaluate(() => (window as unknown as {seenLocations: string[]}).seenLocations);
      const urls = await page.evaluate(() => (window as unknown as {seenUrls: string[]}).seenUrls);
      expect(seen.length).toBeGreaterThan(0);
      expect(seen.filter(location => !location.includes("pipeline=p-1"))).toEqual([]);
      expect(urls.filter(url => !url.includes("pipeline=p-1"))).toEqual([]);
      // When an unknown pipeline is deep-linked.
      const listed = log.gets.filter(path => path === "/api/pipelines").length;
      await page.goto(`${origin}${dataPath("/data?tab=pipelines&dataset=d-1&pipeline=p-zz")}`);
      await browserExpect.poll(() => log.gets.filter(path => path === "/api/pipelines").length).toBeGreaterThan(listed);
      // Then once the list has loaded the link drops it and nothing is in focus.
      await browserExpect.poll(() => dataLocation(page)).toBe("/data?tab=pipelines&dataset=d-1");
      await browserExpect.poll(() => focusOf(page)).toBeNull();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

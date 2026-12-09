import {expect as browserExpect} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, origin} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {dataEntry, dataLocation, dataPath, datasetJson, dataView, mappingJson, openData, pipelineJson,
  pipelineVersionJson, reopen, revisionJson, uploadJson, viewProbe} from "./dataTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(dataEntry); }, 60000);

const linked = {
  datasets: [datasetJson({id: "d1"})],
  uploads: {d1: [uploadJson({id: "u1", dataset_id: "d1"})]},
  mappings: {d1: [mappingJson({dataset_id: "d1"})]},
  revisions: {d1: [revisionJson({id: "r1", dataset_id: "d1", upload_id: "u1"})]},
  pipelines: [pipelineJson({id: "p1"})],
  versions: {p1: [pipelineVersionJson({pipeline_id: "p1"})]},
};

describe("the data page", () => {
  it("shows the four tabs and keeps the tab in the URL", async () => {
    // Given ana on /data.
    const {browser, page, errors} = await openData(code, "/data");
    try {
      // Then the page heading and the four tabs show, with Datasets selected.
      await browserExpect(page.getByRole("heading", {level: 1, name: "Data", exact: true})).toBeVisible();
      expect(await page.getByRole("tab").allTextContents()).toEqual(["Datasets", "Pipelines", "Quality", "Imports"]);
      await browserExpect(page.getByRole("tab", {name: "Datasets", exact: true})).toHaveAttribute("aria-selected", "true");
      // When she opens Pipelines.
      await page.getByRole("tab", {name: "Pipelines", exact: true}).click();
      // Then the URL names the tab.
      await browserExpect.poll(() => dataLocation(page)).toBe("/data?tab=pipelines");
      await browserExpect(page.getByRole("tab", {name: "Pipelines", exact: true})).toHaveAttribute("aria-selected", "true");
      // When she goes back.
      await page.goBack();
      // Then she is on Datasets again.
      await browserExpect.poll(() => dataLocation(page)).toBe("/data");
      await browserExpect(page.getByRole("tab", {name: "Datasets", exact: true})).toHaveAttribute("aria-selected", "true");
      // When an unknown tab is linked.
      await page.goto(`${origin}${dataPath("/data?tab=zzz")}`);
      // Then Datasets shows and the link is not rewritten.
      await browserExpect(page.getByRole("tab", {name: "Datasets", exact: true})).toHaveAttribute("aria-selected", "true");
      await browserExpect.poll(() => dataLocation(page)).toBe("/data?tab=zzz");
      await new Promise(resolve => setTimeout(resolve, 500));
      expect(await dataLocation(page)).toBe("/data?tab=zzz");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("registers the data view with the tab and its focus", async () => {
    // Given ana and a dataset d1 with an upload, a revision r1 and a pipeline p1.
    const {browser, page, errors, log} = await openData(code, "/data", "ana", {state: linked});
    try {
      // Then the plain page registers the Datasets view without a focus.
      await browserExpect.poll(() => viewProbe(page), {timeout: 3000}).toEqual(dataView("/data", "Data · Datasets", null));
      const linkedViews: readonly (readonly [string, string, string | null])[] = [
        ["/data?tab=datasets&dataset=d1&revision=r1", "Data · Datasets", "r1"],
        ["/data?tab=pipelines&dataset=d1&pipeline=p1", "Data · Pipelines", "p1"],
        ["/data?tab=quality&dataset=d1", "Data · Quality", "d1"],
        ["/data?tab=imports", "Data · Imports", null],
      ];
      for (const [route, title, focus] of linkedViews) {
        // When each deep link is opened.
        await reopen(page, route, "ana", log);
        // Then the view names the tab and the focused id.
        await browserExpect.poll(() => viewProbe(page), {timeout: 3000}).toEqual(dataView(route, title, focus));
      }
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("sends no request for a tab that is not shown", async () => {
    // Given ana on the Imports tab.
    const {browser, page, errors, log} = await openData(code, "/data?tab=imports");
    try {
      await browserExpect(page.getByRole("tab", {name: "Imports", exact: true})).toHaveAttribute("aria-selected", "true");
      // Then nothing of the other tabs is read.
      const others = log.gets.filter(path => ["/api/operations", "/api/pipelines", "/api/datasets"]
        .some(prefix => path === prefix || path.startsWith(`${prefix}/`) || path.startsWith(`${prefix}?`)));
      expect(others).toEqual([]);
      expect(log.gets.some(path => path.startsWith("/api/imports/state"))).toBe(true);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

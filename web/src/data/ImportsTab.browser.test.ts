import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {dataEntry, openData, SEED_WARNINGS, seedBatch, SELF, TEAM_CANNOT_APPROVE} from "./dataTestSupport";
import type {DataLog} from "./dataTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(dataEntry); }, 60000);

const PATH = "/data?tab=imports";
const NOTICE = "The graph already holds data; imports need an empty graph.";
const GRANT = "Grant the 15 seed sources to the approving Team to review this import.";
const CHANGED = "Workspace changed since preview; create a fresh preview";
const APPROVE_ACK = "I reviewed the mappings, changes and limitations and approve this import.";
const ROLLBACK_ACK = "I understand rollback removes this batch’s imported records and confirm rollback.";
const posts = (log: DataLog, path: string) => log.sent.filter(item => item.method === "POST" && item.path === path);
const button = (page: Page, name: string) => page.getByRole("button", {name, exact: true});
const batchArticle = (page: Page, id: string) => page.getByRole("article", {name: `Import ${id}`, exact: true});
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

function countOf(page: Page, label: string) {
  const counts = page.locator('dl[aria-label="Import counts"]');
  return counts.locator("dt", {hasText: new RegExp(`^${label}$`)}).locator("xpath=following-sibling::dd[1]");
}

describe("the imports tab", () => {
  it("shows only the notice when the graph already holds data", async () => {
    // Given ana on a graph that holds data and no earlier imports.
    const {browser, page, errors, log} = await openData(code, PATH);
    try {
      // Then only the notice shows.
      await browserExpect(page.getByRole("status").filter({hasText: NOTICE})).toHaveText(NOTICE);
      await browserExpect(button(page, "Preview the seed import")).toHaveCount(0);
      await browserExpect(page.getByRole("heading", {name: "Earlier imports"})).toHaveCount(0);
      expect(posts(log, "/api/imports/preview")).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("previews the seed import on an empty graph and asks for the 15 seed sources when the batch isn't listed", async () => {
    // Given ben on an empty graph, where a new batch is not yet readable by his Team.
    const {browser, page, errors, log} = await openData(code, PATH, "ben", {state: {graphEmpty: true},
      listed: () => false});
    try {
      await browserExpect(page.getByRole("heading", {name: "Ontograph seed import", exact: true})).toBeVisible();
      // When he previews the seed import.
      await button(page, "Preview the seed import").click();
      // Then the preview is sent without a body.
      await browserExpect.poll(() => posts(log, "/api/imports/preview").length).toBe(1);
      expect(posts(log, "/api/imports/preview")[0]?.body).toBeNull();
      // And he is asked to grant the seed sources, and sees the batch summary without a decision.
      await browserExpect(page.getByRole("status").filter({hasText: GRANT})).toHaveText(GRANT);
      await browserExpect(countOf(page, "Objects")).toHaveText("165");
      for (const warning of SEED_WARNINGS) await browserExpect(page.getByText(warning, {exact: true})).toBeVisible();
      await browserExpect(button(page, "Approve import")).toHaveCount(0);
      // And no download is offered, because the server answers 404 for a batch his Team can't read.
      await browserExpect(button(page, "Download source SQL")).toHaveCount(0);
      await browserExpect(button(page, "Download canonical JSON")).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("approves a listed batch for an eligible approver and shows a refusal verbatim", async () => {
    // Given ben on an empty graph and cara's ready batch.
    const ready = {state: {graphEmpty: true, batches: [seedBatch("cara")]}};
    const first = await openData(code, PATH, "ben", ready);
    try {
      const {page, log} = first;
      const batch = batchArticle(page, "b-1");
      await browserExpect(batch.getByRole("button", {name: "Approve import", exact: true})).toBeDisabled();
      // When he acknowledges and approves it.
      await batch.getByRole("checkbox", {name: APPROVE_ACK}).check();
      await batch.getByRole("button", {name: "Approve import", exact: true}).click();
      // Then exactly the preview's bindings are sent and he is told.
      await browserExpect.poll(() => posts(log, "/api/imports/b-1/approve").length).toBe(1);
      expect(posts(log, "/api/imports/b-1/approve")[0]?.body).toEqual({source_sha256: "a".repeat(64),
        expected_version: 7, acknowledged: true});
      await browserExpect(page.getByText("Import approved", {exact: true})).toBeVisible();
      expect(first.errors).toEqual([]);
    } finally { await first.browser.close(); }
    // Given the same batch and a server that answers the workspace changed.
    const second = await openData(code, PATH, "ben", {state: {graphEmpty: true, batches: [seedBatch("cara")]},
      decide: path => path.endsWith("/approve") ? {status: 409, json: {detail: CHANGED}} : undefined});
    try {
      const {page, log} = second;
      const batch = batchArticle(page, "b-1");
      // When he approves it.
      await batch.getByRole("checkbox", {name: APPROVE_ACK}).check();
      await batch.getByRole("button", {name: "Approve import", exact: true}).click();
      // Then the server's sentence shows verbatim and the batch stays ready.
      await browserExpect(page.getByRole("alert").filter({hasText: CHANGED}).first()).toBeVisible();
      await browserExpect(page.getByText(CHANGED, {exact: true})).toBeVisible();
      await browserExpect(batch.getByRole("heading", {name: "Ready for review"})).toBeVisible();
      expect(posts(log, "/api/imports/b-1/approve")).toHaveLength(1);
      expect(second.errors).toEqual([]);
    } finally { await second.browser.close(); }
  }, 45000);

  it("shows a disabled Approve import with the exact reason to the previewer", async () => {
    // Given ben, who previewed the listed batch himself.
    const {browser, page, errors, log} = await openData(code, PATH, "ben",
      {state: {graphEmpty: true, batches: [seedBatch("ben")]}});
    try {
      const approve = batchArticle(page, "b-1").getByRole("button", {name: "Approve import", exact: true});
      // Then Approve import is inert with the server's reason and no acknowledgement is asked.
      await browserExpect(approve).toHaveAttribute("aria-disabled", "true");
      await browserExpect(page.getByRole("checkbox", {name: APPROVE_ACK})).toHaveCount(0);
      await approve.hover();
      await browserExpect(page.locator('[data-slot="tooltip-content"]')).toHaveText(SELF);
      await approve.click({force: true});
      await sleep(500);
      expect(posts(log, "/api/imports/b-1/approve")).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("downloads the source SQL and canonical JSON under their seed names", async () => {
    // Given ben and a listed batch.
    const {browser, page, errors} = await openData(code, PATH, "ben",
      {state: {graphEmpty: true, batches: [seedBatch("cara")]}});
    try {
      const batch = batchArticle(page, "b-1");
      for (const [label, name] of [["Download source SQL", "ontograph-seed-source.sql"],
        ["Download canonical JSON", "ontograph-seed-canonical.json"]] as const) {
        // When he downloads each file.
        const download = page.waitForEvent("download");
        await batch.getByRole("button", {name: label, exact: true}).click();
        // Then it is saved under its seed name.
        expect((await download).suggestedFilename()).toBe(name);
      }
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows a disabled Preview with the reason to a Team that can't approve", async () => {
    for (const who of ["vic", "ana"] as const) {
      // Given a reader whose Team can't approve, on an empty graph.
      const {browser, page, errors, log} = await openData(code, PATH, who, {state: {graphEmpty: true}});
      try {
        const preview = button(page, "Preview the seed import");
        // Then Preview is inert with the server's reason.
        await browserExpect(preview).toHaveAttribute("aria-disabled", "true");
        await preview.hover();
        await browserExpect(page.locator('[data-slot="tooltip-content"]')).toHaveText(TEAM_CANNOT_APPROVE);
        await preview.click({force: true});
        await sleep(500);
        expect(posts(log, "/api/imports/preview")).toEqual([]);
        expect(errors).toEqual([]);
      } finally { await browser.close(); }
    }
  }, 45000);

  it("offers only rollback for earlier imports on a graph that holds data", async () => {
    // Given ben on a graph that holds data, a ready batch b-1 and an approved batch b-2.
    const {browser, page, errors, log} = await openData(code, PATH, "ben", {state: {graphEmpty: false, batches: [
      seedBatch("cara", {id: "b-1", status: "ready"}),
      seedBatch("cara", {id: "b-2", status: "approved", reviewed_by: "ben", reviewed_at: "2026-11-24T09:00:00+00:00"}),
    ]}});
    try {
      // Then the notice shows above the earlier imports.
      await browserExpect(page.getByRole("status").filter({hasText: NOTICE})).toHaveText(NOTICE);
      await browserExpect(page.getByRole("heading", {level: 3, name: "Earlier imports", exact: true})).toBeVisible();
      // And the ready batch is a summary with its downloads only.
      const ready = batchArticle(page, "b-1");
      await browserExpect(ready.getByRole("button", {name: "Download source SQL", exact: true})).toBeVisible();
      await browserExpect(ready.getByRole("button", {name: "Download canonical JSON", exact: true})).toBeVisible();
      await browserExpect(ready.getByRole("button", {name: "Approve import", exact: true})).toHaveCount(0);
      await browserExpect(ready.getByRole("checkbox")).toHaveCount(0);
      // And only the approved batch offers rollback, after one eligibility read.
      const approved = batchArticle(page, "b-2");
      await browserExpect(approved.getByRole("button", {name: "Roll back import", exact: true})).toBeVisible();
      await browserExpect(approved.getByRole("checkbox", {name: ROLLBACK_ACK})).toBeVisible();
      expect(log.gets.filter(path => path.startsWith("/api/imports/b-1/approval"))).toEqual([]);
      expect(log.gets.filter(path => path.startsWith("/api/imports/b-2/approval"))).toHaveLength(1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, openPage} from "../../test/browserBuild";
import type {Bundle, Sent} from "../../test/browserBuild";
import {proposalPosts} from "../../proposals/proposalsTestSupport";
import {detailApi, detailEntry} from "./detailTestSupport";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const HEADERS = ["Property", "Value", "Source", "Source date", "Security"];

let code: Bundle;
beforeAll(async () => { code = await bundle(detailEntry); }, 60000);

async function openFields() {
  const api = detailApi();
  const opened = await openPage(code, api.reply, {path: "/entities/person/p01", width: 1280, height: 800,
    colorScheme: "dark"});
  await browserExpect(table(opened.page)).toBeVisible();
  return {...opened, log: api.log};
}

const table = (page: Page) => page.getByRole("table", {name: "Entity details"});
const row = (page: Page, key: string) => table(page).locator(`tbody tr[data-row="${key}"]`);
const groupRows = (page: Page, property: string) => table(page).locator(`tbody tr[data-row][data-property="${property}"]`);
const proposal = (page: Page) => page.getByRole("dialog", {name: "Propose a change"});
const bodies = (sent: readonly Sent[]) => proposalPosts(sent).map(item => item.body as Record<string, unknown>);

async function cellsOf(page: Page, key: string): Promise<string[]> {
  return row(page, key).locator("td").evaluateAll(cells => cells.map(cell => cell.textContent?.trim() ?? ""));
}

async function cellUnder(page: Page, key: string, header: string): Promise<string> {
  const headers = (await table(page).locator("thead th").allTextContents()).map(text => text.trim());
  const index = headers.indexOf(header);
  browserExpect(index, `column ${header}`).toBeGreaterThan(-1);
  return (await cellsOf(page, key))[index] ?? "";
}

describe("the entity fields card", () => {
  it("shows Property, Value, Source, Source date and Security for the readable candidates only", async () => {
    // Given Tan Wei Ming's details card.
    const {browser, page, errors} = await openFields();
    try {
      // Then the columns are Property, Value, Source, Source date and Security, then the actions.
      const headers = (await table(page).locator("thead th").allTextContents()).map(text => text.trim());
      expect(headers.slice(0, 5)).toEqual(HEADERS);
      expect(headers).toHaveLength(6);
      // And the displayed nationality shows its value, source, date and security.
      expect([await cellUnder(page, "a-nat-1", "Property"), await cellUnder(page, "a-nat-1", "Value"),
        await cellUnder(page, "a-nat-1", "Source"), await cellUnder(page, "a-nat-1", "Source date"),
        await cellUnder(page, "a-nat-1", "Security")]).toEqual(["Nationality", "Singaporean", "ICA", "2024-05-01", "2"]);
      // And a property with no readable value has no row, and nothing hints at hidden values.
      await browserExpect(groupRows(page, "gender")).toHaveCount(0);
      await browserExpect(table(page).getByText("Gender")).toHaveCount(0);
      expect(await page.locator("main, body").first().textContent()).not.toMatch(/hidden|restricted|redacted/i);
      // And the ID Type the user's Team recorded shows its source with empty date and security.
      const idType = table(page).locator('tbody tr[data-row][data-property="idType"]');
      await browserExpect(idType).toHaveCount(1);
      expect([await cellUnder(page, "displayed:idType", "Value"), await cellUnder(page, "displayed:idType", "Source"),
        await cellUnder(page, "displayed:idType", "Source date"), await cellUnder(page, "displayed:idType", "Security")])
        .toEqual(["NRIC", "Intel unit Singapore APAC (T0003)", "", ""]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("colours conflicting rows amber", async () => {
    // Given Tan Wei Ming's details card and the amber of the design tokens.
    const {browser, page, errors} = await openFields();
    try {
      const amber = await page.evaluate(() => {
        const probe = document.createElement("span");
        probe.className = "text-amber-500";
        document.body.append(probe);
        const color = getComputedStyle(probe).color;
        probe.remove();
        return color;
      });
      // When every nationality is shown (the undated Thai value is the fourth row).
      await page.getByRole("button", {name: "Show all 4 values for Nationality"}).click();
      // Then the Malaysian and Thai values are marked as conflicts in amber.
      for (const [key, text] of [["a-nat-3", "Malaysian"], ["a-nat-4", "Thai"], ["a-dob-2", "1978-06-21"]] as const) {
        const conflict = row(page, key).locator('[data-conflict="true"]');
        await browserExpect(conflict, key).toHaveCount(1);
        await browserExpect(conflict).toContainText(text);
        expect(await conflict.evaluate(element => getComputedStyle(element).color), key).toBe(amber);
      }
      // And the Singaporean values are not.
      for (const key of ["a-nat-1", "a-nat-2", "a-dob-1"]) {
        await browserExpect(row(page, key).locator('[data-conflict="true"]'), key).toHaveCount(0);
      }
      // And the displayed rows are highlighted.
      await browserExpect(row(page, "a-nat-1")).toHaveAttribute("data-primary", "true");
      await browserExpect(row(page, "a-nat-2")).not.toHaveAttribute("data-primary", "true");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("collapses a property with 4 values behind Show all (4) and opens every group with Expand all", async () => {
    // Given Tan Wei Ming's four nationality candidates.
    const {browser, page, errors} = await openFields();
    try {
      // Then three rows show behind Show all (4).
      await browserExpect(groupRows(page, "nationality")).toHaveCount(3);
      const showAll = page.getByRole("button", {name: "Show all 4 values for Nationality"});
      await browserExpect(showAll).toHaveText("Show all (4)");
      // And the two dates of birth need no Show all.
      await browserExpect(groupRows(page, "dateOfBirth")).toHaveCount(2);
      await browserExpect(page.getByRole("button", {name: /values for Date of Birth$/})).toHaveCount(0);
      // When Show all is clicked.
      await showAll.click();
      // Then all four show and the button offers to show less.
      await browserExpect(groupRows(page, "nationality")).toHaveCount(4);
      await browserExpect(page.getByRole("button", {name: "Show fewer values for Nationality"})).toHaveText("Show less");
      await page.getByRole("button", {name: "Show fewer values for Nationality"}).click();
      await browserExpect(groupRows(page, "nationality")).toHaveCount(3);
      // When Expand all is clicked.
      const expand = page.getByRole("button", {name: "Expand all property groups"});
      await browserExpect(expand).toHaveText("Expand all");
      await expand.click();
      // Then every group is full and the button offers to collapse them.
      await browserExpect(groupRows(page, "nationality")).toHaveCount(4);
      await browserExpect(page.getByRole("button", {name: "Collapse all property groups"})).toHaveText("Collapse all");
      await page.getByRole("button", {name: "Collapse all property groups"}).click();
      await browserExpect(groupRows(page, "nationality")).toHaveCount(3);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows aliases, notes and the free-form properties grid", async () => {
    // Given Tan Wei Ming's details card.
    const {browser, page, errors} = await openFields();
    try {
      // Then the aliases read as one list.
      expect(await cellUnder(page, "a-ali", "Property")).toBe("Aliases");
      expect(await cellUnder(page, "a-ali", "Value")).toBe("The Dragon, Ah Ming");
      // And the notes show under the table.
      await browserExpect(page.getByText("Notes", {exact: true})).toBeVisible();
      await browserExpect(page.getByText("Heads the cross-border syndicate.")).toBeVisible();
      // And the free-form properties show as pairs.
      const grid = page.locator('dl[aria-label="Properties"]');
      await browserExpect(grid.locator("dt")).toHaveText(["riskLevel", "surveillanceActive"]);
      await browserExpect(grid.locator("dd")).toHaveText(["critical", "true"]);
      // And neither notes nor properties are table rows.
      await browserExpect(groupRows(page, "notes")).toHaveCount(0);
      await browserExpect(groupRows(page, "properties")).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("opens a pin proposal prefilled with the candidate from Use this value", async () => {
    // Given Tan Wei Ming's details card.
    const {browser, page, errors, sent} = await openFields();
    try {
      // Then neither a displayed value nor the Team's own value offers Use this value.
      await browserExpect(row(page, "a-nat-1").getByRole("button", {name: /^Use this value/})).toHaveCount(0);
      await browserExpect(row(page, "displayed:idType").getByRole("button", {name: /^Use this value/})).toHaveCount(0);
      // When Use this value is clicked on the Malaysian nationality.
      await page.getByRole("button", {name: "Use this value for Nationality: Malaysian"}).click();
      // Then a pin proposal opens with the candidate, without a source date or proof.
      const dialog = proposal(page);
      await browserExpect(dialog).toBeVisible();
      const value = dialog.locator('dl[aria-label="Proposed value"]');
      await browserExpect(value.locator("dt")).toHaveText(["Property", "Value", "Source", "Source date"]);
      await browserExpect(value.locator("dd")).toHaveText(["Nationality", "Malaysian", "CNB Surveillance", "2022-01-01"]);
      await browserExpect(dialog.getByLabel("Title", {exact: true})).toHaveValue("Use “Malaysian” for Nationality");
      await browserExpect(dialog.locator('input[type="date"]')).toHaveCount(0);
      await browserExpect(dialog.getByRole("button", {name: "Attach proof"})).toHaveCount(0);
      // When a reason is given and the pin submitted.
      await dialog.getByLabel("Reason", {exact: true}).fill("CNB record is newer");
      await dialog.getByRole("button", {name: "Submit for approval"}).click();
      // Then one pin proposal is sent, citing the candidate's own proof at the entity's version.
      await browserExpect.poll(() => proposalPosts(sent).length).toBe(1);
      expect(bodies(sent)[0]).toStrictEqual({title: "Use “Malaysian” for Nationality", action: "select_property_value",
        action_version: null, target_id: "p01", parameters: {}, evidence_ids: ["JD-TEXT-t1"],
        property_selection: {assertion_id: "a-nat-3", expected_object_version: 3, reason: "CNB record is newer"},
        expected_version: 7, idempotency_key: expect.stringMatching(UUID)});
      await browserExpect(dialog).toHaveCount(0);
      await browserExpect(page.getByText("Proposal sent for approval")).toBeVisible();
      // When the SPF candidate, which has no proof, is pinned.
      await page.getByRole("button", {name: "Use this value for Nationality: Singaporean"}).click();
      await proposal(page).getByLabel("Reason", {exact: true}).fill("SPF confirmed it");
      await proposal(page).getByRole("button", {name: "Submit for approval"}).click();
      // Then it cites nothing.
      await browserExpect.poll(() => proposalPosts(sent).length).toBe(2);
      expect(bodies(sent)[1]).toMatchObject({action: "select_property_value", evidence_ids: [],
        property_selection: {assertion_id: "a-nat-2", expected_object_version: 3, reason: "SPF confirmed it"}});
      expect(bodies(sent)[1]).not.toHaveProperty("source_date");
      // And the retired ID Number, which shows no value, has no displayed row and offers its candidate.
      await browserExpect(table(page).locator('tbody tr[data-property="idNumber"][data-primary="true"]')).toHaveCount(0);
      await browserExpect(table(page).locator('tbody tr[data-property="idNumber"][class~="bg-muted/30"]')).toHaveCount(0);
      await browserExpect(page.getByRole("button", {name: "Use this value for ID Number (retired): S7812345A"}))
        .toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

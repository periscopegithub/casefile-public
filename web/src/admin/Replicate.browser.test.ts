import {expect as browserExpect, type Locator, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {LABELS, accessT0002Bare, extendedChart, mixedPreview, noChangePreview} from "./adminFixtures";
import {adminEntry, dialog, expectGated, expectSameLook, nonGets, openAdmin, tickedLabels, toast} from "./adminTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(adminEntry); }, 60000);

const T0003 = "/admin/teams/T0003";
const OWN = "Own team — always readable";
const REVIEW = "Review access change";
const NO_PARENT = "This Team has no parent.";
const NO_TEAMS_BELOW = "This Team has no Teams below it.";
const ACCESS_CHANGED = "Someone changed this Team's access; reload.";
const replicateT0003 = {method: "POST", path: "/api/admin/teams/T0003/access/replicate", body: {mode: "parent"}};
const column = (scope: Locator, name: "Was" | "Now") => scope.getByRole("list", {name, exact: true});

async function ready(page: Page, label: string): Promise<void> {
  await browserExpect(page.getByRole("heading", {level: 2, name: label, exact: true})).toBeVisible();
  await browserExpect(page.getByRole("checkbox", {name: "SPF", exact: true})).toBeVisible();
}

async function replicate(page: Page, name: "Replicate parent" | "Replicate all children"): Promise<Locator> {
  const button = page.getByRole("button", {name, exact: true});
  await browserExpect(button).toBeEnabled();
  await browserExpect(button).not.toHaveAttribute("aria-disabled", "true");
  await button.click();
  const review = dialog(page, REVIEW);
  await browserExpect(review).toBeVisible();
  return review;
}

describe("Replicate parent and Replicate all children", () => {
  it("disables Replicate parent for the root with its reason", async () => {
    // Given the root Team's setup.
    const {browser, page, sent, errors} = await openAdmin(code, "/admin/teams/T0001");
    try {
      await ready(page, LABELS.T0001);
      // Then Replicate parent is disabled with its reason and a click sends nothing.
      await expectGated(page, page.locator("#root"), "Replicate parent", NO_PARENT);
      await browserExpect(dialog(page, REVIEW)).toHaveCount(0);
      expect(nonGets(sent)).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("disables Replicate all children without active Teams below with its reason", async () => {
    // Given T0003's setup, which has no Team below it.
    const intel = await openAdmin(code, T0003);
    try {
      await ready(intel.page, LABELS.T0003);
      // Then Replicate all children is disabled with its reason.
      await expectGated(intel.page, intel.page.locator("#root"), "Replicate all children", NO_TEAMS_BELOW);
      // And it looks like the enabled Replicate parent, only dimmed.
      const replicateButton = (name: string) => intel.page.getByRole("button", {name, exact: true});
      await expectSameLook(replicateButton("Replicate all children"), replicateButton("Replicate parent"));
      expect(nonGets(intel.sent)).toEqual([]);
      expect(intel.errors).toEqual([]);
    } finally { await intel.browser.close(); }
    // Given T0004's setup in the extended chart, whose only child is removed.
    const crime = await openAdmin(code, "/admin/teams/T0004", {chart: extendedChart});
    try {
      await ready(crime.page, LABELS.T0004);
      // Then Replicate all children is disabled with the same reason.
      await expectGated(crime.page, crime.page.locator("#root"), "Replicate all children", NO_TEAMS_BELOW);
      expect(nonGets(crime.sent)).toEqual([]);
      expect(crime.errors).toEqual([]);
    } finally { await crime.browser.close(); }
  }, 30000);

  it("previews Replicate parent and renders Was and Now with the added and removed markings and counts", async () => {
    // Given T0003's setup and a parent preview that adds CNB Surveillance and removes MAS Tip-off.
    const {browser, page, sent, errors} = await openAdmin(code, T0003, {previews: {"T0003:parent": mixedPreview}});
    try {
      await ready(page, LABELS.T0003);
      // When Replicate parent is clicked.
      const review = await replicate(page, "Replicate parent");
      // Then the preview is asked for with mode parent.
      expect(nonGets(sent)).toEqual([replicateT0003]);
      await browserExpect(review.getByText(
        "Replicate parent: the parent Team's sources replace this Team's selection.", {exact: true})).toBeVisible();
      // And Was strikes the removed source in red and leaves the kept one plain.
      const was = column(review, "Was");
      await browserExpect(was.getByRole("listitem")).toHaveCount(2);
      await browserExpect(was.getByRole("listitem").nth(0)).toContainText("MAS Tip-off");
      await browserExpect(was.locator("del")).toHaveCount(1);
      await browserExpect(was.locator("del")).toHaveText("MAS Tip-off");
      await browserExpect(was.locator("del")).toHaveClass(/\btext-destructive\b/);
      await browserExpect(was.getByRole("listitem").nth(1)).toHaveText("SPF");
      // And Now marks the added source in green and leaves the kept one plain.
      const now = column(review, "Now");
      await browserExpect(now.getByRole("listitem")).toHaveCount(2);
      const added = now.getByRole("listitem").nth(0);
      await browserExpect(added).toContainText("CNB Surveillance");
      await browserExpect(added.getByText("+ added", {exact: true})).toHaveClass(/\btext-emerald-400\b/);
      await browserExpect(now.getByText("+ added", {exact: true})).toHaveCount(1);
      await browserExpect(now.getByRole("listitem").nth(1)).toHaveText("SPF");
      // And the summary counts both.
      await browserExpect(review.getByText("1 added, 1 removed", {exact: true})).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("confirms with the now ids and the preview's access version", async () => {
    // Given the mixed parent preview for T0003.
    const {browser, page, sent, errors} = await openAdmin(code, T0003, {previews: {"T0003:parent": mixedPreview}});
    try {
      await ready(page, LABELS.T0003);
      const review = await replicate(page, "Replicate parent");
      // When Confirm is clicked.
      await review.getByRole("button", {name: "Confirm", exact: true}).click();
      // Then the now ids are saved with the preview's access version.
      await browserExpect(toast(page, "Access updated")).toBeVisible();
      expect(nonGets(sent)).toEqual([replicateT0003, {method: "PUT", path: "/api/admin/teams/T0003/access",
        body: {expected_access_version: 3, source_ids: ["seed-cnb-surveillance", "seed-spf"]}}]);
      // And the dialog closes and the card shows Now.
      await browserExpect(dialog(page, REVIEW)).toHaveCount(0);
      await browserExpect.poll(() => tickedLabels(page)).toEqual([OWN, "CNB Surveillance", "SPF"]);
      await browserExpect(page.getByRole("button", {name: "Save access", exact: true})).toBeDisabled();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("Cancel closes the dialog and sends nothing", async () => {
    // Given the mixed parent preview for T0003.
    const {browser, page, sent, errors} = await openAdmin(code, T0003, {previews: {"T0003:parent": mixedPreview}});
    try {
      await ready(page, LABELS.T0003);
      const review = await replicate(page, "Replicate parent");
      // When Cancel is clicked.
      await review.getByRole("button", {name: "Cancel", exact: true}).click();
      // Then the dialog closes, the card is unchanged and only the preview was asked for.
      await browserExpect(dialog(page, REVIEW)).toHaveCount(0);
      await page.waitForTimeout(300);
      expect(nonGets(sent)).toEqual([replicateT0003]);
      expect(await tickedLabels(page)).toEqual([OWN, "CNB Surveillance", "SPF"]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows No changes with only Close when nothing would change", async () => {
    // Given a parent preview that changes nothing.
    const {browser, page, sent, errors} = await openAdmin(code, T0003, {previews: {"T0003:parent": noChangePreview}});
    try {
      await ready(page, LABELS.T0003);
      const review = await replicate(page, "Replicate parent");
      // Then the dialog says so and offers only Close.
      await browserExpect(review.getByRole("status")).toHaveText("No changes — the selection already matches.");
      await browserExpect(review.getByRole("button")).toHaveCount(1);
      await browserExpect(review.getByRole("button")).toHaveAccessibleName("Close");
      await browserExpect(column(review, "Was")).toHaveCount(0);
      // When Close is clicked.
      await review.getByRole("button", {name: "Close", exact: true}).click();
      // Then the dialog closes and nothing else is sent.
      await browserExpect(dialog(page, REVIEW)).toHaveCount(0);
      await page.waitForTimeout(300);
      expect(nonGets(sent)).toEqual([replicateT0003]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the 409 toast when the access changed before Confirm", async () => {
    // Given a server where someone else changed T0003's access before Confirm.
    const {browser, page, sent, errors} = await openAdmin(code, T0003, {previews: {"T0003:parent": mixedPreview},
      refuse: (method, path) => method === "PUT" && path === "/api/admin/teams/T0003/access"
        ? {status: 409, json: {detail: ACCESS_CHANGED}} : undefined});
    try {
      await ready(page, LABELS.T0003);
      const review = await replicate(page, "Replicate parent");
      // When Confirm is clicked.
      await review.getByRole("button", {name: "Confirm", exact: true}).click();
      // Then the dialog closes and the toast offers Reload.
      const conflict = toast(page, ACCESS_CHANGED);
      await browserExpect(conflict).toBeVisible();
      await browserExpect(conflict.getByRole("button", {name: "Reload", exact: true})).toBeVisible();
      await browserExpect(dialog(page, REVIEW)).toHaveCount(0);
      expect(nonGets(sent).map(item => `${item.method} ${item.path}`))
        .toEqual(["POST /api/admin/teams/T0003/access/replicate", "PUT /api/admin/teams/T0003/access"]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("previews Replicate all children with mode children and an empty Was column", async () => {
    // Given T0002's setup with nothing ticked.
    const {browser, page, sent, errors} = await openAdmin(code, "/admin/teams/T0002", {accesses: {T0002: accessT0002Bare}});
    try {
      await ready(page, LABELS.T0002);
      // When Replicate all children is clicked.
      const review = await replicate(page, "Replicate all children");
      // Then the preview is asked for with mode children.
      expect(nonGets(sent)).toEqual([{method: "POST", path: "/api/admin/teams/T0002/access/replicate",
        body: {mode: "children"}}]);
      await browserExpect(review.getByText(
        "Replicate all children: the sources of every Team below replace this Team's selection.", {exact: true}))
        .toBeVisible();
      // And Was is empty besides the own Team.
      await browserExpect(review.getByText("Nothing besides the own Team.", {exact: true})).toHaveCount(1);
      await browserExpect(column(review, "Was").getByRole("listitem")
        .filter({hasNotText: "Nothing besides the own Team."})).toHaveCount(0);
      // And Now lists the three sources in order, each marked added.
      const now = column(review, "Now").getByRole("listitem");
      await browserExpect(now).toHaveCount(3);
      for (const [index, label] of ["CNB Surveillance", "SPF", LABELS.T0003].entries()) {
        await browserExpect(now.nth(index)).toContainText(label);
        await browserExpect(now.nth(index).getByText("+ added", {exact: true})).toHaveCount(1);
      }
      await browserExpect(review.getByText("3 added, 0 removed", {exact: true})).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

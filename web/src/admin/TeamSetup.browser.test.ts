import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {LABELS, ROOT_WARNING, accessT0003Removed, extendedChart} from "./adminFixtures";
import {adminEntry, adminSnapshot, expectGated, nonGets, openAdmin, requested, toast, viewProbe} from "./adminTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(adminEntry); }, 60000);

const T0003 = "/admin/teams/T0003";
const REMOVED_LOCKED = "A removed Team can't be changed.";
const TEAM_CHANGED = "Someone changed this Team; reload.";
const ORG_LOAD_FAILED = "Unable to load the org chart. Check your connection and reload the page.";
const TEAM_LOAD_FAILED = "Unable to load this Team's setup. Check your connection and reload the page.";
const h2 = (page: Page, name: string) => page.getByRole("heading", {level: 2, name, exact: true});
const warningsBox = (page: Page) => page.getByRole("region", {name: "Approval warnings", exact: true});
const ACCESS_CHANGED = "Someone changed this Team's access; reload.";
const functionSelects = (page: Page) => page.getByLabel("Function", {exact: true});
const saveFunctions = (page: Page) => page.getByRole("button", {name: "Save function", exact: true});
const box = (page: Page, label: string) => page.getByRole("checkbox", {name: label, exact: true});

async function ready(page: Page, label: string = LABELS.T0003): Promise<void> {
  await browserExpect(page.getByRole("heading", {level: 1, name: "Team setup", exact: true})).toBeVisible();
  await browserExpect(h2(page, label)).toBeVisible();
}

describe("the Team setup screen", () => {
  it("shows the Team's label, id and function", async () => {
    // Given T0003's setup.
    const {browser, page, errors} = await openAdmin(code, T0003);
    try {
      // Then the header shows its label and id and the Function select its raw value.
      await ready(page);
      await browserExpect(page.getByText("Team id T0003", {exact: true})).toBeVisible();
      await browserExpect(page.getByLabel("Function", {exact: true})).toHaveValue("read");
      await browserExpect(page.getByRole("button", {name: "Save function", exact: true})).toBeDisabled();
      await browserExpect(page.getByRole("link", {name: "Back to the org chart", exact: true}))
        .toHaveAttribute("href", "/admin/org");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("saves the function with the Team's version", async () => {
    // Given T0003's setup.
    const opened = await openAdmin(code, T0003);
    const {browser, page, sent, errors} = opened;
    try {
      await ready(page);
      const warningsBefore = requested(opened, "/api/admin/teams/T0003/warnings");
      // When the function becomes Read and approve and is saved.
      await page.getByLabel("Function", {exact: true}).selectOption({label: "Read and approve"});
      await page.getByRole("button", {name: "Save function", exact: true}).click();
      // Then the function is sent with the Team's version and the toast shows.
      await browserExpect(toast(page, "Function saved")).toBeVisible();
      expect(nonGets(sent)).toEqual([{method: "PATCH", path: "/api/admin/teams/T0003",
        body: {expected_version: 1, function: "read_approve"}}]);
      // And the warnings are fetched again.
      await browserExpect.poll(() => requested(opened, "/api/admin/teams/T0003/warnings")).toBeGreaterThan(warningsBefore);
      await browserExpect(page.getByLabel("Function", {exact: true})).toHaveValue("read_approve");
      await browserExpect(page.getByRole("button", {name: "Save function", exact: true})).toBeDisabled();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the 409 toast with Reload when the Team changed meanwhile", async () => {
    // Given a server where someone else changed T0003 meanwhile.
    const opened = await openAdmin(code, T0003, {refuse: (method, path) =>
      method === "PATCH" && path === "/api/admin/teams/T0003" ? {status: 409, json: {detail: TEAM_CHANGED}} : undefined});
    const {browser, page, errors} = opened;
    try {
      await ready(page);
      // When the function is saved.
      await page.getByLabel("Function", {exact: true}).selectOption({label: "Read and approve"});
      await page.getByRole("button", {name: "Save function", exact: true}).click();
      // Then the toast shows the sentence with a Reload button.
      const conflict = toast(page, TEAM_CHANGED);
      await browserExpect(conflict).toBeVisible();
      const paths = ["/api/admin/teams/T0003/access", "/api/admin/teams/T0003/warnings", "/api/admin/org"];
      const before = paths.map(path => requested(opened, path));
      // When Reload is clicked.
      await conflict.getByRole("button", {name: "Reload", exact: true}).click();
      // Then the access view, the warnings and the org chart are fetched again.
      await browserExpect.poll(() => paths.map((path, index) => requested(opened, path) > (before[index] ?? 0)))
        .toEqual([true, true, true]);
      await browserExpect(page.getByLabel("Function", {exact: true})).toHaveValue("read");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the warnings from /warnings", async () => {
    // Given the root Team's setup, which has one warning.
    const root = await openAdmin(code, "/admin/teams/T0001");
    try {
      await ready(root.page, LABELS.T0001);
      // Then the warnings box lists it.
      await browserExpect(warningsBox(root.page).getByRole("listitem")).toHaveText([ROOT_WARNING]);
      expect(root.errors).toEqual([]);
    } finally { await root.browser.close(); }
    // Given T0003's setup, which has none.
    const intel = await openAdmin(code, T0003);
    try {
      await ready(intel.page);
      await browserExpect(intel.page.getByRole("checkbox", {name: "SPF", exact: true})).toBeVisible();
      // Then no warnings box shows.
      await browserExpect(warningsBox(intel.page)).toHaveCount(0);
      expect(intel.errors).toEqual([]);
    } finally { await intel.browser.close(); }
  }, 30000);

  it("shows a failed org chart or warnings load with Retry", async () => {
    // Given T0003's setup, after which the org chart and the root's warnings fail to load.
    const {browser, page, errors} = await openAdmin(code, T0003);
    try {
      await ready(page);
      const failing = ["**/api/admin/org", "**/api/admin/teams/T0001/warnings"];
      for (const url of failing) await page.route(url, route => route.fulfill({status: 500, body: ""}));
      // When the root Team's setup opens.
      await page.evaluate(() => {
        window.history.pushState(null, "", "/admin/teams/T0001");
        window.dispatchEvent(new PopStateEvent("popstate"));
      });
      await ready(page, LABELS.T0001);
      // Then both failures show with a Retry each.
      await browserExpect(page.getByRole("alert").filter({hasText: ORG_LOAD_FAILED})).toBeVisible();
      await browserExpect(page.getByRole("alert").filter({hasText: TEAM_LOAD_FAILED})).toBeVisible();
      const retries = page.getByRole("button", {name: "Retry", exact: true});
      await browserExpect(retries).toHaveCount(2);
      // When the loads work again and both Retry buttons are pressed.
      for (const url of failing) await page.unroute(url);
      await retries.first().click();
      await browserExpect(retries).toHaveCount(1);
      await retries.first().click();
      // Then the alerts go, the warning shows and Replicate parent gives its reason.
      await browserExpect(retries).toHaveCount(0);
      await browserExpect(page.getByRole("alert")).toHaveCount(0);
      await browserExpect(warningsBox(page).getByRole("listitem")).toHaveText([ROOT_WARNING]);
      await expectGated(page, page.locator("body"), "Replicate parent", "This Team has no parent.");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows a removed Team's setup read only", async () => {
    // Given T0003's setup after the Team was removed.
    const {browser, page, sent, errors} = await openAdmin(code, T0003, {accesses: {T0003: accessT0003Removed}});
    try {
      await ready(page, `${LABELS.T0003} (removed)`);
      // Then the note shows and nothing can be changed.
      await browserExpect(page.getByText(REMOVED_LOCKED, {exact: true})).toBeVisible();
      await browserExpect(page.getByLabel("Function", {exact: true})).toBeDisabled();
      const boxes = page.getByRole("checkbox");
      await browserExpect(boxes.first()).toBeVisible();
      for (let index = 0; index < await boxes.count(); index++) await browserExpect(boxes.nth(index)).toBeDisabled();
      await browserExpect(page.getByRole("button", {name: "Save function", exact: true})).toBeDisabled();
      await browserExpect(page.getByRole("button", {name: "Save access", exact: true})).toBeDisabled();
      // And both Replicate buttons are disabled with that sentence.
      await expectGated(page, page.locator("#root"), "Replicate parent", REMOVED_LOCKED);
      await expectGated(page, page.locator("#root"), "Replicate all children", REMOVED_LOCKED);
      await page.waitForTimeout(300);
      expect(nonGets(sent)).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the server's sentence for an unknown Team", async () => {
    // Given the setup of a Team that doesn't exist.
    const {browser, page, errors} = await openAdmin(code, "/admin/teams/T0999");
    try {
      // Then the server's 404 sentence shows under the heading.
      await browserExpect(page.getByRole("heading", {level: 1, name: "Team setup", exact: true})).toBeVisible();
      await browserExpect(page.getByRole("alert").filter({hasText: "That Team doesn't exist."}).first()).toBeVisible();
      await browserExpect(page.getByRole("heading", {level: 2})).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("registers admin.team with the Team id as focus_id", async () => {
    // Given T0003's setup.
    const {browser, page, errors} = await openAdmin(code, T0003);
    try {
      await ready(page);
      // Then the view names the Team setup with its label and focuses the Team id.
      await browserExpect.poll(() => viewProbe(page), {timeout: 3000})
        .toEqual(adminSnapshot("admin.team", `Team setup · ${LABELS.T0003}`, T0003, "T0003"));
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows one function form when the Team's version equals its access version, also after Reload", async () => {
    // Given T0007's setup, whose Team version and access version are both 1, and whose access someone else changes.
    const opened = await openAdmin(code, "/admin/teams/T0007", {chart: extendedChart, bumpAccess: "T0007"});
    const {browser, page, errors} = opened;
    try {
      await ready(page, LABELS.T0007);
      await browserExpect(box(page, "SPF")).toBeVisible();
      // Then exactly one Function select and one Save function button show.
      await browserExpect(functionSelects(page)).toHaveCount(1);
      await browserExpect(saveFunctions(page)).toHaveCount(1);
      // When SPF is ticked, the save is refused with 409 and Reload is clicked.
      await box(page, "SPF").click();
      await page.getByRole("button", {name: "Save access", exact: true}).click();
      const conflict = toast(page, ACCESS_CHANGED);
      await browserExpect(conflict).toBeVisible();
      const reads = requested(opened, "/api/admin/teams/T0007/access");
      await conflict.getByRole("button", {name: "Reload", exact: true}).click();
      await browserExpect.poll(() => requested(opened, "/api/admin/teams/T0007/access")).toBeGreaterThan(reads);
      await browserExpect(box(page, "SPF")).not.toBeChecked();
      // Then there is still exactly one Function select and one Save function button.
      await browserExpect(functionSelects(page)).toHaveCount(1);
      await browserExpect(saveFunctions(page)).toHaveCount(1);
      await browserExpect(box(page, "SPF")).toHaveCount(1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the Team named in the URL after moving between two Team setups", async () => {
    // Given T0003's setup, left for the org chart and then T0007's setup, where an access change was saved.
    const {browser, page, sent, errors} = await openAdmin(code, T0003, {chart: extendedChart});
    try {
      await ready(page);
      await page.getByRole("link", {name: "Back to the org chart", exact: true}).click();
      await page.getByRole("link", {name: LABELS.T0007, exact: true}).click();
      await ready(page, LABELS.T0007);
      await box(page, "OSINT").click();
      await page.getByRole("button", {name: "Save access", exact: true}).click();
      await browserExpect(toast(page, "Access updated")).toBeVisible();
      // When the browser goes back two entries at once, to T0003's setup.
      await page.evaluate(() => { window.history.go(-2); });
      await browserExpect(page.locator("#location-probe")).toHaveText(T0003);
      // Then the page shows T0003, not T0007.
      await ready(page);
      await browserExpect(page.getByText("Team id T0003", {exact: true})).toBeVisible();
      await browserExpect(page.getByText("Team id T0007", {exact: true})).toHaveCount(0);
      await browserExpect(box(page, "SPF")).toBeChecked();
      await browserExpect(box(page, "OSINT")).not.toBeChecked();
      // When the function is changed and saved there.
      await functionSelects(page).selectOption({label: "Read and approve"});
      await saveFunctions(page).click();
      // Then the save goes to T0003.
      await browserExpect(toast(page, "Function saved")).toBeVisible();
      expect(nonGets(sent)[1]).toEqual({method: "PATCH", path: "/api/admin/teams/T0003",
        body: {expected_version: 1, function: "read_approve"}});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

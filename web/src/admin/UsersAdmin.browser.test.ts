import {expect as browserExpect, type Locator, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {LABELS} from "./adminFixtures";
import {adminEntry, adminSnapshot, dialog, nonGets, openAdmin, toast, viewProbe} from "./adminTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(adminEntry); }, 60000);

const USERS = "/admin/users";
// The main panel at 1280 px with the co-pilot at its default 30 %, less the separator, the 48 px sidebar and p-8.
const MAIN_AT_1280 = Math.floor(1280 * 0.7) - 1 - 48 - 64;
const STAFF_ID_FORMAT = "Staff ids use letters, digits, dot, underscore or hyphen (up to 40).";
const ORG_LOAD_FAILED = "Unable to load the org chart. Check your connection and reload the page.";
const staffIds = (page: Page) => page.locator("tbody tr td:first-child").allTextContents();
const row = (page: Page, staffId: string): Locator =>
  page.locator("tbody tr").filter({has: page.getByRole("cell", {name: staffId, exact: true})});
const cells = (page: Page, staffId: string) => row(page, staffId).locator("td").allTextContents();

async function ready(page: Page): Promise<void> {
  await browserExpect(page.getByRole("heading", {level: 1, name: "Users", exact: true})).toBeVisible();
  await browserExpect(row(page, "ana")).toBeVisible();
}

async function openAdd(page: Page): Promise<Locator> {
  await page.getByRole("button", {name: "Add user", exact: true}).click();
  const add = dialog(page, "Add user");
  await browserExpect(add).toBeVisible();
  return add;
}

describe("the users screen", () => {
  it("lists every user with staff id, name, e-mail, Team label, admin and active", async () => {
    // Given the nine D16 users.
    const {browser, page, errors} = await openAdmin(code, USERS);
    try {
      await ready(page);
      // Then the header cells are exact and the users keep the server's order.
      expect(await page.getByRole("columnheader").allTextContents())
        .toEqual(["Staff ID", "Name", "Sign-in e-mail", "Team", "Admin", "Active", "Actions"]);
      expect(await staffIds(page)).toEqual(["ana", "ben", "cara", "gil", "hal", "ida", "local-developer", "vic", "zoe"]);
      // And each cell reads as the server sent it.
      expect((await cells(page, "ana")).slice(0, 6))
        .toEqual(["ana", "Ana", "ana@ontograph.invalid", LABELS.T0003, "No", "Active"]);
      expect((await cells(page, "ida")).slice(0, 6)).toEqual(["ida", "Ida", "—", LABELS.T0003, "No", "Inactive"]);
      expect((await cells(page, "zoe")).slice(0, 6)).toEqual(["zoe", "Zoe", "—", "No Team", "Yes", "Active"]);
      await browserExpect(row(page, "ida").getByRole("button", {name: "Activate", exact: true})).toBeVisible();
      await browserExpect(row(page, "ana").getByRole("button", {name: "Deactivate", exact: true})).toBeVisible();
      await browserExpect(row(page, "ana").getByRole("button", {name: "Edit", exact: true})).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("keeps every row's actions in view at 1280 px with the co-pilot open", async () => {
    // Given the nine D16 users in the width the shell leaves the screen at 1280 px with the co-pilot open.
    const {browser, page, errors} = await openAdmin(code, USERS);
    try {
      await page.setViewportSize({width: MAIN_AT_1280, height: 800});
      await ready(page);
      // Then the table needs no horizontal scrolling.
      const container = page.locator('[data-slot="table-container"]');
      const scroll = await container.evaluate(node => ({scrollWidth: node.scrollWidth, clientWidth: node.clientWidth}));
      expect(scroll.scrollWidth).toBeLessThanOrEqual(scroll.clientWidth);
      // And each row's Edit and Deactivate/Activate buttons sit wholly inside the table.
      const edge = (await container.boundingBox())!;
      for (const staffId of await staffIds(page)) {
        for (const button of await row(page, staffId).getByRole("button").all()) {
          const box = (await button.boundingBox())!;
          expect(box.x + box.width, `${staffId}: ${await button.textContent()}`).toBeLessThanOrEqual(edge.x + edge.width);
        }
      }
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("searches by staff id, name or e-mail", async () => {
    // Given the nine D16 users.
    const {browser, page, errors} = await openAdmin(code, USERS);
    try {
      await ready(page);
      const search = page.getByLabel("Search users", {exact: true});
      // When "hal" is searched.
      await search.fill("hal");
      // Then only hal shows.
      await browserExpect.poll(() => staffIds(page)).toEqual(["hal"]);
      // When the e-mail domain is searched in capitals.
      await search.fill("ONTOGRAPH.INVALID");
      // Then the two users with that e-mail show.
      await browserExpect.poll(() => staffIds(page)).toEqual(["ana", "local-developer"]);
      // When the search matches nobody.
      await search.fill("zzz");
      // Then the empty sentence shows.
      await browserExpect(page.getByText("No users match.", {exact: true})).toBeVisible();
      await browserExpect(row(page, "ana")).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("filters by Team, including No Team", async () => {
    // Given the nine D16 users.
    const {browser, page, errors} = await openAdmin(code, USERS);
    try {
      await ready(page);
      const filter = page.getByLabel("Team filter", {exact: true});
      // When the Intel unit is chosen.
      await filter.selectOption({label: LABELS.T0003});
      // Then its two users show.
      await browserExpect.poll(() => staffIds(page)).toEqual(["ana", "ida"]);
      // When No Team is chosen.
      await filter.selectOption({label: "No Team"});
      // Then only zoe shows.
      await browserExpect.poll(() => staffIds(page)).toEqual(["zoe"]);
      // When All Teams is chosen.
      await filter.selectOption({label: "All Teams"});
      // Then everyone shows again.
      await browserExpect.poll(async () => (await staffIds(page)).length).toBe(9);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("refuses a staff id outside the D6 pattern before sending", async () => {
    // Given the Add user dialog with a name.
    const {browser, page, sent, errors} = await openAdmin(code, USERS);
    try {
      await ready(page);
      const add = await openAdd(page);
      await add.getByLabel("Name", {exact: true}).fill("Kim Lee");
      for (const staffId of ["kim lee", ".kim", "k".repeat(41)]) {
        // When a staff id outside the pattern is added.
        await add.getByLabel("Staff ID", {exact: true}).fill(staffId);
        await add.getByRole("button", {name: "Add user", exact: true}).click();
        // Then the D6 sentence shows inside the dialog.
        await browserExpect(add.getByRole("alert")).toHaveText(STAFF_ID_FORMAT);
      }
      // And nothing is sent.
      await page.waitForTimeout(300);
      expect(nonGets(sent)).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("adds a user with the five fields", async () => {
    // Given the Add user dialog.
    const {browser, page, sent, errors} = await openAdmin(code, USERS);
    try {
      await ready(page);
      const add = await openAdd(page);
      // When kim is added to the Intel unit with no e-mail and no admin rights.
      await add.getByLabel("Staff ID", {exact: true}).fill("kim");
      await add.getByLabel("Name", {exact: true}).fill("Kim Lee");
      await add.getByLabel("Team", {exact: true}).selectOption({label: LABELS.T0003});
      // And the admin checkbox is named "System admin" once, and left unticked.
      await browserExpect(add.getByRole("checkbox", {name: "System admin", exact: true})).not.toBeChecked();
      await add.getByRole("button", {name: "Add user", exact: true}).click();
      // Then exactly the five fields are sent and the toast names kim.
      await browserExpect(toast(page, "Added Kim Lee (kim)")).toBeVisible();
      expect(nonGets(sent)).toEqual([{method: "POST", path: "/api/admin/users", body: {staff_id: "kim",
        display_name: "Kim Lee", sign_in_email: null, team_id: "T0003", is_admin: false}}]);
      // And the reloaded list shows kim in the server's order.
      await browserExpect(add).toHaveCount(0);
      await browserExpect.poll(() => staffIds(page))
        .toEqual(["ana", "ben", "cara", "gil", "hal", "ida", "kim", "local-developer", "vic", "zoe"]);
      expect((await cells(page, "kim")).slice(0, 6)).toEqual(["kim", "Kim Lee", "—", LABELS.T0003, "No", "Active"]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows a taken staff id inline", async () => {
    // Given the Add user dialog.
    const {browser, page, errors} = await openAdmin(code, USERS);
    try {
      await ready(page);
      const add = await openAdd(page);
      // When ana is added again.
      await add.getByLabel("Staff ID", {exact: true}).fill("ana");
      await add.getByLabel("Name", {exact: true}).fill("Another Ana");
      await add.getByRole("button", {name: "Add user", exact: true}).click();
      // Then the server's 409 sentence shows inside the dialog, which stays open.
      await browserExpect(add.getByRole("alert")).toHaveText("That staff id is already in use.");
      await browserExpect(add).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("edits a user with the staff id read only, sending only changed fields", async () => {
    // Given ana's Edit dialog.
    const {browser, page, sent, errors} = await openAdmin(code, USERS);
    try {
      await ready(page);
      await row(page, "ana").getByRole("button", {name: "Edit", exact: true}).click();
      const edit = dialog(page, "Edit user");
      // Then the staff id is read only.
      const staffId = edit.getByLabel("Staff ID", {exact: true});
      await browserExpect(staffId).toHaveValue("ana");
      await browserExpect(staffId).toHaveAttribute("readonly", "");
      await browserExpect(edit.getByRole("button", {name: "Save changes", exact: true})).toBeDisabled();
      // When her name is changed.
      await edit.getByLabel("Name", {exact: true}).fill("Ana Tan");
      await edit.getByRole("button", {name: "Save changes", exact: true}).click();
      // Then only the name is sent with her version.
      await browserExpect(toast(page, "Saved ana")).toBeVisible();
      expect(nonGets(sent)).toEqual([{method: "PATCH", path: "/api/admin/users/ana",
        body: {expected_version: 1, display_name: "Ana Tan"}}]);
      await browserExpect.poll(async () => (await cells(page, "ana"))[1]).toBe("Ana Tan");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("removes a user's Team by sending team_id null", async () => {
    // Given ben's Edit dialog.
    const {browser, page, sent, errors} = await openAdmin(code, USERS);
    try {
      await ready(page);
      await row(page, "ben").getByRole("button", {name: "Edit", exact: true}).click();
      const edit = dialog(page, "Edit user");
      // When his Team becomes No Team.
      await edit.getByLabel("Team", {exact: true}).selectOption({label: "No Team"});
      await edit.getByRole("button", {name: "Save changes", exact: true}).click();
      // Then team_id null is sent with his version.
      await browserExpect(toast(page, "Saved ben")).toBeVisible();
      expect(nonGets(sent)).toEqual([{method: "PATCH", path: "/api/admin/users/ben",
        body: {expected_version: 1, team_id: null}}]);
      await browserExpect.poll(async () => (await cells(page, "ben"))[3]).toBe("No Team");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("deactivates and activates a user with its version", async () => {
    // Given the nine D16 users.
    const {browser, page, sent, errors} = await openAdmin(code, USERS);
    try {
      await ready(page);
      // When ben is deactivated.
      await row(page, "ben").getByRole("button", {name: "Deactivate", exact: true}).click();
      // Then active false is sent with his version and his row reads Inactive.
      await browserExpect(toast(page, "Deactivated ben")).toBeVisible();
      await browserExpect.poll(async () => (await cells(page, "ben"))[5]).toBe("Inactive");
      // When ida is activated.
      await row(page, "ida").getByRole("button", {name: "Activate", exact: true}).click();
      // Then active true is sent with her version.
      await browserExpect(toast(page, "Activated ida")).toBeVisible();
      await browserExpect.poll(async () => (await cells(page, "ida"))[5]).toBe("Active");
      expect(nonGets(sent)).toEqual([
        {method: "PATCH", path: "/api/admin/users/ben", body: {expected_version: 1, active: false}},
        {method: "PATCH", path: "/api/admin/users/ida", body: {expected_version: 1, active: true}},
      ]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the last-admin guard inline", async () => {
    // Given a server that keeps the last active system admin.
    const guard = "At least one active system admin must remain.";
    const {browser, page, sent, errors} = await openAdmin(code, USERS, {refuse: (method, path) =>
      method === "PATCH" && path === "/api/admin/users/local-developer"
        ? {status: 409, json: {detail: guard}} : undefined});
    try {
      await ready(page);
      // When local-developer is deactivated.
      await row(page, "local-developer").getByRole("button", {name: "Deactivate", exact: true}).click();
      // Then the sentence shows in that row, with no success toast, and the row still reads Active.
      await browserExpect(row(page, "local-developer").getByRole("alert")).toHaveText(guard);
      expect(nonGets(sent)).toEqual([{method: "PATCH", path: "/api/admin/users/local-developer",
        body: {expected_version: 1, active: false}}]);
      await browserExpect(toast(page, "Deactivated local-developer")).toHaveCount(0);
      expect((await cells(page, "local-developer"))[5]).toBe("Active");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows a failed org chart load with Retry", async () => {
    // Given the users screen, after which the org chart fails to load.
    const {browser, page, errors} = await openAdmin(code, USERS);
    try {
      await ready(page);
      await page.route("**/api/admin/org", route => route.fulfill({status: 500, body: ""}));
      // When the users screen opens again.
      for (const path of ["/admin/org", USERS]) {
        await page.evaluate(next => {
          window.history.pushState(null, "", next);
          window.dispatchEvent(new PopStateEvent("popstate"));
        }, path);
      }
      await ready(page);
      // Then the failure shows with one Retry, and the Team filter lists no Team.
      await browserExpect(page.getByRole("alert").filter({hasText: ORG_LOAD_FAILED})).toBeVisible();
      const retry = page.getByRole("button", {name: "Retry", exact: true});
      await browserExpect(retry).toHaveCount(1);
      const filter = page.getByLabel("Team filter", {exact: true});
      expect(await filter.locator("option").allTextContents()).toEqual(["All Teams", "No Team"]);
      // When the org chart loads again and Retry is pressed.
      await page.unroute("**/api/admin/org");
      await retry.click();
      // Then the alert goes and the Team filter lists the Teams.
      await browserExpect(page.getByRole("alert")).toHaveCount(0);
      await browserExpect(retry).toHaveCount(0);
      await browserExpect(filter.locator("option", {hasText: LABELS.T0003})).toHaveCount(1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("registers admin.users", async () => {
    // Given the users screen.
    const {browser, page, errors} = await openAdmin(code, USERS);
    try {
      await ready(page);
      // When "hal" is searched.
      await page.getByLabel("Search users", {exact: true}).fill("hal");
      // Then the view names the users screen with the search text.
      await browserExpect.poll(() => viewProbe(page), {timeout: 3000})
        .toEqual(adminSnapshot("admin.users", "Users", USERS, null, "hal"));
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

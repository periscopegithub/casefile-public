import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {LABELS, extendedChart} from "./adminFixtures";
import {
  adminEntry, adminSnapshot, dialog, expectGated, expectSameLook, nonGets, openAdmin, toast, treeItem, treeOrder, viewProbe,
} from "./adminTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(adminEntry); }, 60000);

const ORG = "/admin/org";
const tree = (page: Page) => page.getByRole("tree", {name: "Org chart"});
const button = (page: Page, label: string, name: string) =>
  treeItem(page, label).getByRole("button", {name, exact: true});

async function ready(page: Page): Promise<void> {
  await browserExpect(page.getByRole("heading", {level: 1, name: "Org chart", exact: true})).toBeVisible();
  await browserExpect(treeItem(page, LABELS.T0001)).toBeVisible();
}

describe("the org chart", () => {
  it("renders the tree in D6 order with labels, function badges and active member counts", async () => {
    // Given the D16 chart.
    const {browser, page, errors} = await openAdmin(code, ORG);
    try {
      await ready(page);
      // Then the Teams show in the server's order with their levels.
      expect(await treeOrder(page)).toEqual([`${LABELS.T0001}:1`, `${LABELS.T0004}:2`, `${LABELS.T0002}:2`,
        `${LABELS.T0003}:3`, `${LABELS.T0005}:2`, `${LABELS.T0006}:3`]);
      // And each row shows its function badge and its active member count.
      await browserExpect(treeItem(page, LABELS.T0002).getByText("Read and approve", {exact: true})).toBeVisible();
      await browserExpect(treeItem(page, LABELS.T0002).getByText("1 active member", {exact: true})).toBeVisible();
      await browserExpect(treeItem(page, LABELS.T0001).getByText("2 active members", {exact: true})).toBeVisible();
      await browserExpect(treeItem(page, LABELS.T0003).getByText("Read only", {exact: true})).toBeVisible();
      await browserExpect(treeItem(page, LABELS.T0006).getByText("Global approver", {exact: true})).toBeVisible();
      await browserExpect(treeItem(page, LABELS.T0002)).toHaveAttribute("aria-expanded", "true");
      expect(await treeItem(page, LABELS.T0003).getAttribute("aria-expanded")).toBeNull();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("collapses and expands a branch", async () => {
    // Given the D16 chart, fully expanded.
    const {browser, page, errors} = await openAdmin(code, ORG);
    try {
      await ready(page);
      // When T0002 is collapsed.
      await tree(page).getByRole("button", {name: `Collapse ${LABELS.T0002}`, exact: true}).click();
      // Then T0003 is hidden and T0002 reads collapsed.
      await browserExpect(tree(page).getByRole("link", {name: LABELS.T0003, exact: true})).toHaveCount(0);
      await browserExpect(treeItem(page, LABELS.T0002)).toHaveAttribute("aria-expanded", "false");
      // When it is expanded again.
      await tree(page).getByRole("button", {name: `Expand ${LABELS.T0002}`, exact: true}).click();
      // Then T0003 shows again.
      await browserExpect(treeItem(page, LABELS.T0003)).toBeVisible();
      await browserExpect(treeItem(page, LABELS.T0002)).toHaveAttribute("aria-expanded", "true");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("filters the tree by label and keeps the ancestors of each match", async () => {
    // Given the D16 chart.
    const {browser, page, errors} = await openAdmin(code, ORG);
    try {
      await ready(page);
      // When "intel" is typed into the filter.
      await page.getByLabel("Filter Teams", {exact: true}).fill("intel");
      // Then T0003 shows with its ancestors only.
      await browserExpect.poll(() => treeOrder(page))
        .toEqual([`${LABELS.T0001}:1`, `${LABELS.T0002}:2`, `${LABELS.T0003}:3`]);
      // When the filter matches nothing.
      await page.getByLabel("Filter Teams", {exact: true}).fill("zzz");
      // Then the empty sentence shows.
      await browserExpect(page.getByText("No Teams match this filter.", {exact: true})).toBeVisible();
      expect(await treeOrder(page)).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("adds a child Team and shows it in the reloaded chart", async () => {
    // Given the D16 chart.
    const {browser, page, sent, errors} = await openAdmin(code, ORG);
    try {
      await ready(page);
      // When a child of T0002 is added as Cyber / Hong Kong / APAC, Read only.
      await button(page, LABELS.T0002, "Add child Team").click();
      const add = dialog(page, "Add child Team");
      await browserExpect(add.getByText(`Under ${LABELS.T0002}`, {exact: true})).toBeVisible();
      await add.getByLabel("Department", {exact: true}).fill("Cyber");
      await add.getByLabel("Market", {exact: true}).fill("Hong Kong");
      await add.getByLabel("Region", {exact: true}).fill("APAC");
      await add.getByLabel("Function", {exact: true}).selectOption({label: "Read only"});
      await add.getByRole("button", {name: "Add Team", exact: true}).click();
      // Then exactly the five fields are sent and the toast names the server's label.
      await browserExpect(toast(page, `Added ${LABELS.T0007}`)).toBeVisible();
      expect(nonGets(sent)).toEqual([{method: "POST", path: "/api/admin/teams", body: {parent_id: "T0002",
        department: "Cyber", market: "Hong Kong", region: "APAC", function: "read"}}]);
      // And the reloaded chart shows T0007 under T0002, before T0003.
      await browserExpect(dialog(page, "Add child Team")).toHaveCount(0);
      await browserExpect.poll(() => treeOrder(page)).toEqual([`${LABELS.T0001}:1`, `${LABELS.T0004}:2`,
        `${LABELS.T0002}:2`, `${LABELS.T0007}:3`, `${LABELS.T0003}:3`, `${LABELS.T0005}:2`, `${LABELS.T0006}:3`]);
      await browserExpect(treeItem(page, LABELS.T0007).getByText("0 active members", {exact: true})).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("refuses an empty department before sending", async () => {
    // Given the Add dialog under T0002 with no department.
    const {browser, page, sent, errors} = await openAdmin(code, ORG);
    try {
      await ready(page);
      await button(page, LABELS.T0002, "Add child Team").click();
      const add = dialog(page, "Add child Team");
      await add.getByLabel("Market", {exact: true}).fill("Hong Kong");
      await add.getByLabel("Region", {exact: true}).fill("APAC");
      // When Add Team is clicked.
      await add.getByRole("button", {name: "Add Team", exact: true}).click();
      // Then the sentence shows inside the dialog and nothing is sent.
      await browserExpect(add.getByRole("alert")).toHaveText("Department must be 1 to 80 characters.");
      await page.waitForTimeout(300);
      expect(nonGets(sent)).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the server's refusal inside the Add dialog", async () => {
    // Given a server that refuses the new Team.
    const refusal = "A Team can't be added under a removed Team.";
    const {browser, page, sent, errors} = await openAdmin(code, ORG, {refuse: (method, path) =>
      method === "POST" && path === "/api/admin/teams" ? {status: 422, json: {detail: refusal}} : undefined});
    try {
      await ready(page);
      // When a valid child of T0002 is added.
      await button(page, LABELS.T0002, "Add child Team").click();
      const add = dialog(page, "Add child Team");
      await add.getByLabel("Department", {exact: true}).fill("Cyber");
      await add.getByLabel("Market", {exact: true}).fill("Hong Kong");
      await add.getByLabel("Region", {exact: true}).fill("APAC");
      await add.getByRole("button", {name: "Add Team", exact: true}).click();
      // Then the dialog stays open with the server's sentence.
      await browserExpect(add.getByRole("alert")).toHaveText(refusal);
      await browserExpect(add).toBeVisible();
      expect(nonGets(sent)).toHaveLength(1);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("offers Move under only valid parents: not the Team, its descendants or removed Teams", async () => {
    // Given the extended chart, with T0007 and T0003 under T0002 and the removed T0008.
    const {browser, page, errors} = await openAdmin(code, ORG, {chart: extendedChart});
    try {
      await ready(page);
      // When T0002 is edited.
      await button(page, LABELS.T0002, "Edit").click();
      const edit = dialog(page, "Edit Team");
      // Then Move under lists only the valid parents in D6 order, with T0002's parent selected.
      const move = edit.getByLabel("Move under", {exact: true});
      expect(await move.locator("option").allTextContents())
        .toEqual([LABELS.T0006, LABELS.T0004, LABELS.T0005, LABELS.T0001]);
      await browserExpect(move).toHaveValue("T0001");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("edits a Team sending only the changed fields with its version", async () => {
    // Given the Edit dialog of T0002.
    const {browser, page, sent, errors} = await openAdmin(code, ORG);
    try {
      await ready(page);
      await button(page, LABELS.T0002, "Edit").click();
      const edit = dialog(page, "Edit Team");
      const save = edit.getByRole("button", {name: "Save changes", exact: true});
      // Then Save changes is disabled while nothing changed.
      await browserExpect(save).toBeDisabled();
      // When the region becomes EMEA and the Team moves under T0005.
      await edit.getByLabel("Region", {exact: true}).fill("EMEA");
      await edit.getByLabel("Move under", {exact: true}).selectOption("T0005");
      await save.click();
      // Then only the changed fields are sent with the version.
      await browserExpect(toast(page, "Saved Narcotics Singapore EMEA (T0002)")).toBeVisible();
      expect(nonGets(sent)).toEqual([{method: "PATCH", path: "/api/admin/teams/T0002",
        body: {expected_version: 1, region: "EMEA", parent_id: "T0005"}}]);
      await browserExpect(edit).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the server's 409 inside the Edit dialog", async () => {
    // Given a server where someone else changed T0002 meanwhile.
    const {browser, page, errors} = await openAdmin(code, ORG, {refuse: (method, path) =>
      method === "PATCH" && path === "/api/admin/teams/T0002"
        ? {status: 409, json: {detail: "Someone changed this Team; reload."}} : undefined});
    try {
      await ready(page);
      // When T0002's region is saved.
      await button(page, LABELS.T0002, "Edit").click();
      const edit = dialog(page, "Edit Team");
      await edit.getByLabel("Region", {exact: true}).fill("EMEA");
      await edit.getByRole("button", {name: "Save changes", exact: true}).click();
      // Then the sentence shows inside the dialog, which stays open.
      await browserExpect(edit.getByRole("alert")).toHaveText("Someone changed this Team; reload.");
      await browserExpect(edit).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("offers the root no Move under and no Remove", async () => {
    // Given the D16 chart.
    const {browser, page, errors} = await openAdmin(code, ORG);
    try {
      await ready(page);
      // Then the root row has no Remove.
      await browserExpect(button(page, LABELS.T0001, "Remove")).toHaveCount(0);
      await browserExpect(button(page, LABELS.T0002, "Remove")).toHaveCount(1);
      // When the root is edited.
      await button(page, LABELS.T0001, "Edit").click();
      const edit = dialog(page, "Edit Team");
      // Then its dialog has no Move under.
      await browserExpect(edit.getByLabel("Department", {exact: true})).toHaveValue("Head office");
      await browserExpect(edit.getByLabel("Move under", {exact: true})).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("disables Remove with the server's sentence when a Team can't be removed", async () => {
    // Given the D16 chart, where T0002 has an active child Team.
    const {browser, page, sent, errors} = await openAdmin(code, ORG);
    try {
      await ready(page);
      // Then its Remove is disabled with the server's sentence and a click sends nothing.
      await expectGated(page, treeItem(page, LABELS.T0002), "Remove", "A Team with active child Teams can't be removed.");
      await browserExpect(dialog(page, "Remove Team")).toHaveCount(0);
      expect(nonGets(sent)).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("removes a removable Team after confirmation with its version", async () => {
    // Given the extended chart, where T0007 is removable.
    const {browser, page, sent, requests, errors} = await openAdmin(code, ORG, {chart: extendedChart});
    try {
      await ready(page);
      // When T0007 is removed and the removal confirmed.
      await button(page, LABELS.T0007, "Remove").click();
      const confirm = dialog(page, "Remove Team");
      await browserExpect(confirm.getByText(
        `Remove ${LABELS.T0007}? Its id stays a data source, and grants that name it stay.`, {exact: true})).toBeVisible();
      expect(nonGets(sent)).toEqual([]);
      await confirm.getByRole("button", {name: "Remove Team", exact: true}).click();
      // Then one DELETE is sent with the Team's version in the query.
      await browserExpect(toast(page, `Removed ${LABELS.T0007}`)).toBeVisible();
      expect(nonGets(sent)).toEqual([{method: "DELETE", path: "/api/admin/teams/T0007", body: null}]);
      expect(requests.filter(url => url.endsWith("/api/admin/teams/T0007?expected_version=1"))).toHaveLength(1);
      // And the reloaded row reads removed.
      await browserExpect(treeItem(page, `${LABELS.T0007} (removed)`)).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("disables every change on a removed Team", async () => {
    // Given the extended chart with the removed T0008.
    const {browser, page, sent, errors} = await openAdmin(code, ORG, {chart: extendedChart});
    try {
      await ready(page);
      const row = treeItem(page, LABELS.T0008);
      // Then Add child Team, Edit and Remove are disabled with their sentences.
      await expectGated(page, row, "Add child Team", "A Team can't be added under a removed Team.");
      await expectGated(page, row, "Edit", "A removed Team can't be changed.");
      await expectGated(page, row, "Remove", "That Team is already removed.");
      // And each disabled button looks like its enabled form on an active Team, only dimmed.
      for (const name of ["Add child Team", "Edit"]) {
        await expectSameLook(button(page, LABELS.T0008, name), button(page, LABELS.T0003, name));
      }
      for (const label of [LABELS.T0008, LABELS.T0002]) {
        await expectSameLook(button(page, label, "Remove"), button(page, LABELS.T0007, "Remove"));
      }
      await browserExpect(page.getByRole("dialog")).toHaveCount(0);
      expect(nonGets(sent)).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("links each Team label to its Team setup", async () => {
    // Given the D16 chart.
    const {browser, page, errors} = await openAdmin(code, ORG);
    try {
      await ready(page);
      // Then each label links to its Team setup.
      await browserExpect(tree(page).getByRole("link", {name: LABELS.T0003, exact: true}))
        .toHaveAttribute("href", "/admin/teams/T0003");
      await browserExpect(tree(page).getByRole("link", {name: LABELS.T0001, exact: true}))
        .toHaveAttribute("href", "/admin/teams/T0001");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("registers admin.org with the selected Team as focus_id", async () => {
    // Given the D16 chart with nothing selected.
    const {browser, page, errors} = await openAdmin(code, ORG);
    try {
      await ready(page);
      // Then the view names the org chart with no focus.
      await browserExpect.poll(() => viewProbe(page), {timeout: 3000})
        .toEqual(adminSnapshot("admin.org", "Org chart", ORG, null));
      // When T0002's row is clicked.
      await treeItem(page, LABELS.T0002).getByText("1 active member", {exact: true}).click();
      // Then it is selected and the view focuses it.
      await browserExpect(treeItem(page, LABELS.T0002)).toHaveAttribute("aria-selected", "true");
      await browserExpect.poll(() => viewProbe(page), {timeout: 3000})
        .toEqual(adminSnapshot("admin.org", "Org chart", ORG, "T0002"));
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

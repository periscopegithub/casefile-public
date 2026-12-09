import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {LABELS, SEEDS} from "./adminFixtures";
import {adminEntry, checkboxes, nonGets, openAdmin, requested, tickedLabels, toast} from "./adminTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(adminEntry); }, 60000);

const T0003 = "/admin/teams/T0003";
const OWN = "Own team — always readable";
const ACCESS_CHANGED = "Someone changed this Team's access; reload.";
const card = (page: Page) => page.locator('[data-slot="card"]').filter({hasText: "Data sources this Team can read"});
const box = (page: Page, label: string) => page.getByRole("checkbox", {name: label, exact: true});
const save = (page: Page) => page.getByRole("button", {name: "Save access", exact: true});

async function ready(page: Page): Promise<void> {
  await browserExpect(page.getByText("Data sources this Team can read", {exact: true})).toBeVisible();
  await browserExpect(box(page, "SPF")).toBeVisible();
}

describe("the Team access card", () => {
  it("lists External sources, then Teams, in the server's order with their labels", async () => {
    // Given T0003's setup.
    const {browser, page, errors} = await openAdmin(code, T0003);
    try {
      await ready(page);
      // Then the two sections show in the server's order.
      expect(await card(page).getByRole("heading", {level: 3}).allTextContents()).toEqual(["External sources", "Teams"]);
      // And the rows follow the own row, then the seeds, then the other Teams, as the server sent them.
      expect((await checkboxes(page)).map(item => item.label)).toEqual([OWN, ...SEEDS.map(seed => seed.label),
        LABELS.T0006, LABELS.T0004, LABELS.T0002, LABELS.T0005, LABELS.T0001]);
      // And the ticks are T0003's saved ones.
      expect(await tickedLabels(page)).toEqual([OWN, "CNB Surveillance", "SPF"]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the own Team as a ticked, locked row that is never sent", async () => {
    // Given T0003's setup.
    const {browser, page, sent, errors} = await openAdmin(code, T0003);
    try {
      await ready(page);
      // Then the own row is ticked and locked, with the own label beside it, and no section lists T0003.
      await browserExpect(box(page, OWN)).toBeChecked();
      await browserExpect(box(page, OWN)).toBeDisabled();
      await browserExpect(card(page).getByText(LABELS.T0003, {exact: true})).toBeVisible();
      await browserExpect(box(page, LABELS.T0003)).toHaveCount(0);
      // When ICA is ticked and the access saved.
      await box(page, "ICA").click();
      await save(page).click();
      // Then the body never names the own Team.
      await browserExpect(toast(page, "Access updated")).toBeVisible();
      expect(nonGets(sent)).toHaveLength(1);
      expect(JSON.stringify(nonGets(sent)[0]?.body)).not.toContain("T0003");
      await browserExpect(box(page, OWN)).toBeChecked();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("notes beside Ontograph seed that it reads nothing alone", async () => {
    // Given T0003's setup.
    const {browser, page, errors} = await openAdmin(code, T0003);
    try {
      await ready(page);
      // Then the Ontograph seed row carries the note.
      const note = "Reads nothing unless this Team reads every seed source.";
      await browserExpect(card(page).getByText(note, {exact: true})).toBeVisible();
      await browserExpect(box(page, "Ontograph seed")).toHaveAccessibleDescription(note);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("enables Save only while the selection differs from the saved one", async () => {
    // Given T0003's setup.
    const {browser, page, sent, errors} = await openAdmin(code, T0003);
    try {
      await ready(page);
      // Then Save is disabled.
      await browserExpect(save(page)).toBeDisabled();
      // When ICA is ticked.
      await box(page, "ICA").click();
      // Then Save is enabled.
      await browserExpect(save(page)).toBeEnabled();
      // When ICA is unticked again.
      await box(page, "ICA").click();
      // Then Save is disabled again and nothing was sent.
      await browserExpect(save(page)).toBeDisabled();
      expect(nonGets(sent)).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("saves the ticked ids with the access version and shows Access updated", async () => {
    // Given T0003's setup at access version 3.
    const {browser, page, sent, errors} = await openAdmin(code, T0003);
    try {
      await ready(page);
      // When ICA is ticked and the access saved.
      await box(page, "ICA").click();
      await save(page).click();
      // Then the ticked ids are sent in the card's order with the access version.
      await browserExpect(toast(page, "Access updated")).toBeVisible();
      expect(nonGets(sent)).toEqual([{method: "PUT", path: "/api/admin/teams/T0003/access",
        body: {expected_access_version: 3, source_ids: ["seed-cnb-surveillance", "seed-ica", "seed-spf"]}}]);
      // And the card shows the saved selection with Save disabled again.
      await browserExpect(save(page)).toBeDisabled();
      expect(await tickedLabels(page)).toEqual([OWN, "CNB Surveillance", "ICA", "SPF"]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the 409 toast and reloads the saved selection on Reload", async () => {
    // Given T0003's setup, whose access someone else changes before the first save.
    const opened = await openAdmin(code, T0003, {bumpAccess: "T0003"});
    const {browser, page, sent, errors} = opened;
    try {
      await ready(page);
      expect(await tickedLabels(page)).toEqual([OWN, "CNB Surveillance", "SPF"]);
      // When ICA is ticked and the access saved.
      await box(page, "ICA").click();
      await save(page).click();
      // Then the save carries version 3 and the toast offers Reload.
      const conflict = toast(page, ACCESS_CHANGED);
      await browserExpect(conflict).toBeVisible();
      expect(nonGets(sent)).toEqual([{method: "PUT", path: "/api/admin/teams/T0003/access",
        body: {expected_access_version: 3, source_ids: ["seed-cnb-surveillance", "seed-ica", "seed-spf"]}}]);
      const reads = requested(opened, "/api/admin/teams/T0003/access");
      // When Reload is clicked.
      await conflict.getByRole("button", {name: "Reload", exact: true}).click();
      // Then the access view is read again and the card shows the saved selection.
      await browserExpect.poll(() => requested(opened, "/api/admin/teams/T0003/access")).toBeGreaterThan(reads);
      await browserExpect(box(page, "SPF")).not.toBeChecked();
      await browserExpect(box(page, "CNB Surveillance")).toBeChecked();
      await browserExpect(box(page, "ICA")).not.toBeChecked();
      await browserExpect(save(page)).toBeDisabled();
      // When ICA is ticked and saved again.
      await box(page, "ICA").click();
      await save(page).click();
      // Then the second save carries the reloaded version 4.
      await browserExpect(toast(page, "Access updated")).toBeVisible();
      expect(nonGets(sent)[1]).toEqual({method: "PUT", path: "/api/admin/teams/T0003/access",
        body: {expected_access_version: 4, source_ids: ["seed-cnb-surveillance", "seed-ica"]}});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

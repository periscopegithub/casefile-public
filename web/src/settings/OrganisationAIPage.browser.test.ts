import {expect as browserExpect} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {appEntry, shellApi, signIn, tokens} from "../shell/shellTestSupport";
import type {Who} from "../shell/shellTestSupport";
import {bundle, openPage} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {adminStatus, settingsApi} from "./settingsTestSupport";
import type {PersonalStatusJson} from "./settingsTestSupport";

const OLD_NAME = new RegExp("cas" + "efile", "i");
let code: Bundle;
beforeAll(async () => { code = await bundle(appEntry); }, 60000);

async function openSettingsPage(who: Who, status?: () => PersonalStatusJson) {
  const settings = settingsApi(status ? {status} : {});
  const api = shellApi({overrides: settings.overrides});
  const opened = await openPage(code, api.reply, {path: "/settings/ai", colorScheme: "dark"});
  await signIn(opened.page, tokens[who]);
  await browserExpect(opened.page.getByRole("navigation", {name: "Main navigation"})).toBeVisible();
  return {...opened, log: api.log, settings: settings.log};
}

describe("the Organisation AI screen", () => {
  it("shows ana the Not found page and no Organisation AI sidebar item", async () => {
    // Given ana, who is not an AI administrator, opening /settings/ai.
    const {browser, page, errors, log} = await openSettingsPage("ana");
    try {
      // Then she sees Not found and no Organisation AI screen or sidebar link.
      await browserExpect(page.getByRole("heading", {level: 1, name: "Not found", exact: true})).toBeVisible();
      await browserExpect(page.getByText("There is no page at this address, or you can't open it.")).toBeVisible();
      await browserExpect(page.getByRole("navigation", {name: "Main navigation"})
        .getByRole("link", {name: "Organisation AI"})).toHaveCount(0);
      await browserExpect(page.getByRole("heading", {name: "Organisation AI"})).toHaveCount(0);
      // And nothing asks the Organisation AI routes.
      expect(log.paths.filter(path => path.startsWith("/api/personal-ai/") && path !== "/api/personal-ai/status")).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the local developer the Organisation AI screen and registers its view", async () => {
    // Given the local developer, an AI administrator, opening /settings/ai on the loopback address.
    const {browser, page, errors, sent} = await openSettingsPage("localDeveloper");
    try {
      // Then the screen shows under one h2 heading, with the sidebar link and the co-pilot badge.
      await browserExpect(page.getByRole("heading", {level: 2, name: "Organisation AI", exact: true})).toBeVisible();
      await browserExpect(page.getByRole("heading", {name: "Organisation AI", exact: true})).toHaveCount(1);
      await browserExpect(page.getByRole("navigation", {name: "Main navigation"})
        .getByRole("link", {name: "Organisation AI"})).toBeVisible();
      await browserExpect(page.locator('[aria-label^="Co-pilot context: "]')).toHaveText("Organisation AI");
      // And it names the shared connection, its status and the model and effort controls.
      await browserExpect(page.getByText("One AI connection serves every user in this deployment. Changes here apply to everyone.")).toBeVisible();
      await browserExpect(page.getByRole("status").filter({hasText: "Ready · ChatGPT (Sign in with ChatGPT) · model-a"})).toBeVisible();
      await browserExpect(page.getByRole("combobox", {name: /^Model/})).toHaveValue("model-a");
      await browserExpect(page.getByLabel("Thinking effort")).toHaveValue("high");
      for (const section of ["Allowance today", "Usage by person", "Activity", "Assistant plugins"]) {
        await browserExpect(page.getByRole("heading", {level: 3, name: section, exact: true})).toBeVisible();
      }
      // And the assistant plugins list the mandatory policy and the two optional switches, both on.
      await browserExpect(page.locator('[data-plugin="policy-next-steps"][data-mandatory="true"]')).toBeVisible();
      await browserExpect(page.getByRole("switch")).toHaveCount(2);
      for (const id of ["tool-query-objects", "context-current-view"]) {
        await browserExpect(page.getByRole("switch", {name: id, exact: true})).toBeChecked();
      }
      await browserExpect(page.getByText(OLD_NAME)).toHaveCount(0);
      // And opening the screen sends nothing but reads.
      expect(sent.filter(item => item.path !== "/api/assistant/suggestions")).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("asks before a model change stops questions in progress and sends nothing on Keep them running", async () => {
    // Given the local developer with one question queued and one running.
    const busy = () => ({...adminStatus, queued: 1, running: 1});
    const {browser, page, errors, sent} = await openSettingsPage("localDeveloper", busy);
    try {
      const model = page.getByRole("combobox", {name: /^Model/});
      await browserExpect(model).toHaveValue("model-a");
      await browserExpect(page.getByText("1 question queued · 1 running.")).toBeVisible();
      // When they choose another model.
      await model.selectOption("model-b");
      // Then a confirmation names the change and the two questions it stops.
      const confirm = page.getByRole("alertdialog", {name: "Confirm change"});
      await browserExpect(confirm).toContainText("Changing the model stops 2 questions in progress.");
      await browserExpect(confirm.getByRole("button", {name: "Continue", exact: true})).toBeVisible();
      // When they keep the questions running.
      await confirm.getByRole("button", {name: "Keep them running", exact: true}).click();
      // Then the confirmation closes, the model stays and nothing is sent.
      await browserExpect(confirm).toHaveCount(0);
      await browserExpect(model).toHaveValue("model-a");
      expect(sent.filter(item => item.path !== "/api/assistant/suggestions")).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

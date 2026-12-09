import {expect as browserExpect} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {SCOPE} from "./settingsFixtures";
import {openPlugins, pluginsEntry} from "./settingsTestSupport";

const TOOL = "tool-query-objects";

let code: Bundle;
beforeAll(async () => { code = await bundle(pluginsEntry); }, 60000);

function treeJson(revision: number, options: {readonly scope?: string; readonly enabled?: boolean;
  readonly dormant?: boolean; readonly queued?: number; readonly running?: number; readonly policy?: boolean} = {}) {
  const enabled = options.enabled ?? true;
  return {profile: "default", description: `Revision ${revision}`, prompt_version: "personal-analyst-v13",
    modes: [], tools: [], disabled: enabled ? [] : [TOOL],
    plugins: options.policy ? [{id: "policy-answer-validation", plugin: "harbor/policy-answer-validation", role: "policy",
      mandatory: true, version: "1", description: "Required safety checks", services: [], requires: []}] : [],
    controls: {scope: options.scope ?? SCOPE, revision, choices: [{id: TOOL, enabled}],
      queued: options.queued ?? 0, running: options.running ?? 0,
      ...(options.dormant === undefined ? {} : {saved_switches_out_of_scope: options.dormant})}};
}

describe("confirmed plugin controls in a real browser with synthetic responses", () => {
  it("clears dormant switches only after inline confirmation and keeps current switches", async () => {
    // Given a scoped administrator with dormant switches and one current override.
    const writes: unknown[] = [];
    let dormant = true;
    const {browser, page, errors} = await openPlugins(code, (path, request) => {
      if (path === "/api/personal-ai/plugins" && request.method() === "GET") return {json: treeJson(4, {dormant})};
      if (path === "/api/personal-ai/plugins/clear-old" && request.method() === "POST") {
        writes.push(request.postDataJSON()); dormant = false;
        return {json: treeJson(4, {dormant})};
      }
      return undefined;
    });
    try {
      await browserExpect(page.getByText("Assistant plugins · default profile", {exact: true})).toBeVisible();
      await browserExpect(page.getByText(/Saved switches no longer apply/)).toBeVisible();
      // When the administrator asks to clear them and then keeps them.
      await page.getByRole("button", {name: "Clear old switches", exact: true}).click();
      await browserExpect(page.getByRole("alertdialog", {name: "Clear old switches"})).toBeVisible();
      expect(writes).toEqual([]);
      await page.getByRole("button", {name: "Keep old switches"}).click();
      // Then nothing is written.
      expect(writes).toEqual([]);
      // When the administrator explicitly confirms cleanup.
      await page.getByRole("button", {name: "Clear old switches", exact: true}).click();
      await page.getByRole("button", {name: "Confirm clear old switches"}).click();
      // Then the notice is gone and the current scope's choice remains on.
      await browserExpect(page.getByText(/Saved switches no longer apply/)).toHaveCount(0);
      await browserExpect(page.getByRole("button", {name: "Clear old switches", exact: true})).toHaveCount(0);
      await browserExpect(page.getByRole("switch", {name: TOOL})).toBeChecked();
      expect(writes).toEqual([{expected_scope: SCOPE, expected_revision: 4}]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("refreshes counts before confirmation, cancels without a write, and applies one exact versioned change", async () => {
    // Given an administrator whose optional tool is off while one question runs.
    const writes: unknown[] = [];
    let revision = 0, enabled = false, reads = 0, reject = false;
    const tree = () => treeJson(revision, {enabled, policy: true, queued: reads > 1 ? 2 : 0, running: 1});
    const {browser, page, errors} = await openPlugins(code, (path, request) => {
      if (path === "/api/personal-ai/plugins" && request.method() === "GET") { reads += 1; return {json: tree()}; }
      if (path === "/api/personal-ai/plugins/switch" && request.method() === "POST") {
        writes.push(request.postDataJSON());
        if (reject) return {status: 409, json: {detail: "Plugin configuration changed; refresh."}};
        enabled = !enabled; revision += 1;
        return {json: tree()};
      }
      return undefined;
    });
    try {
      await browserExpect(page.getByText("Assistant plugins · default profile", {exact: true})).toBeVisible();
      const toggle = page.getByRole("switch", {name: TOOL});
      await browserExpect(toggle).not.toBeChecked();
      await browserExpect(page.getByRole("switch", {name: "policy-answer-validation"})).toHaveCount(0);
      // When the switch is pressed.
      await toggle.click();
      // Then the refreshed counts are confirmed first, and cancelling writes nothing.
      await browserExpect(page.getByRole("alertdialog")).toContainText("3 questions");
      expect(writes).toEqual([]);
      await page.getByRole("button", {name: "Cancel plugin change"}).click();
      await browserExpect(toggle).not.toBeChecked();
      expect(writes).toEqual([]);
      // When the change is confirmed.
      await toggle.click(); await page.getByRole("button", {name: "Confirm plugin change"}).click();
      // Then one exact versioned change is sent.
      await browserExpect(toggle).toBeChecked();
      expect(writes).toEqual([{id: TOOL, enabled: true, expected_scope: SCOPE, expected_revision: 0}]);
      await browserExpect(page.getByRole("status")).toContainText("Plugin settings updated");
      // When the server refuses a stale change.
      reject = true;
      await toggle.click(); await page.getByRole("button", {name: "Confirm plugin change"}).click();
      // Then its reason shows, the switch keeps its state and nothing is retried.
      await browserExpect(page.getByRole("alert")).toContainText("Plugin configuration changed; refresh.");
      await browserExpect(toggle).toBeChecked();
      expect(writes).toHaveLength(2);
      // When the identity changes while a confirmation is open.
      await toggle.click();
      await browserExpect(page.getByRole("alertdialog")).toBeVisible();
      await page.evaluate(() => {
        const show = Reflect.get(window, "showIdentity");
        if (typeof show !== "function") throw new Error("Harness missing");
        show("synthetic-settings-viewer-000000000002", false);
      });
      // Then the confirmation and the switches are gone and nothing more is sent.
      await browserExpect(page.getByRole("alertdialog")).toHaveCount(0);
      await browserExpect(page.getByRole("switch")).toHaveCount(0);
      expect(writes).toHaveLength(2);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

type ClearState = {tree: ReturnType<typeof treeJson>; reads: number; readonly writes: unknown[]; readStatus: number;
  clearStatus: number};

async function openSettings() {
  const state: ClearState = {tree: treeJson(4, {dormant: true}), reads: 0, writes: [], readStatus: 200, clearStatus: 200};
  const opened = await openPlugins(code, (path, request) => {
    if (path === "/api/personal-ai/plugins" && request.method() === "GET") {
      state.reads += 1;
      return {status: state.readStatus, json: state.readStatus === 200 ? state.tree : {detail: "Refresh unavailable"}};
    }
    if (path === "/api/personal-ai/plugins/clear-old" && request.method() === "POST") {
      state.writes.push(request.postDataJSON());
      return {status: state.clearStatus, json: state.clearStatus === 200
        ? {...state.tree, controls: {...state.tree.controls, saved_switches_out_of_scope: false}}
        : {detail: "Plugin configuration changed; refresh."}};
    }
    return undefined;
  });
  const {browser, page, errors} = opened;
  await browserExpect(page.getByText("Assistant plugins · default profile", {exact: true})).toBeVisible();
  return {page, state, close: async () => { await browser.close(); expect(errors).toEqual([]); }};
}

describe("clearing old assistant switches", () => {
  it("refreshes the tree before confirmation and clears only the freshly displayed scope and revision", async () => {
    // Given dormant switches whose tree changes on the server before the clear is confirmed.
    const fixture = await openSettings();
    try {
      const {page, state} = fixture;
      state.tree = treeJson(9, {scope: "b".repeat(64), dormant: true});
      // When the administrator asks to clear them.
      await page.getByRole("button", {name: "Clear old switches", exact: true}).click();
      // Then the tree is read again and shown before the confirmation.
      await browserExpect(page.getByRole("alertdialog", {name: "Clear old switches"})).toBeVisible();
      expect(state.reads).toBe(2);
      await browserExpect(page.getByText("Revision 9", {exact: true})).toBeVisible();
      expect(state.writes).toEqual([]);
      // When the clear is confirmed.
      await page.getByRole("button", {name: "Confirm clear old switches"}).click();
      // Then exactly the shown scope and revision are sent.
      await browserExpect(page.getByRole("button", {name: "Clear old switches", exact: true})).toHaveCount(0);
      expect(state.writes).toEqual([{expected_scope: "b".repeat(64), expected_revision: 9}]);
    } finally { await fixture.close(); }
  }, 30000);

  it("reloads after a 409 and requires a new confirmation before another clear attempt", async () => {
    // Given an open confirmation while the server's tree moves on.
    const fixture = await openSettings();
    try {
      const {page, state} = fixture;
      await page.getByRole("button", {name: "Clear old switches", exact: true}).click();
      await browserExpect(page.getByRole("alertdialog")).toBeVisible();
      state.tree = treeJson(10, {scope: "c".repeat(64), dormant: true});
      state.clearStatus = 409;
      // When the clear is confirmed and refused.
      await page.getByRole("button", {name: "Confirm clear old switches"}).click();
      // Then the reason shows, the tree reloads and the confirmation closes.
      await browserExpect(page.getByRole("alert")).toContainText("Plugin configuration changed; refresh.");
      await browserExpect(page.getByText("Revision 10", {exact: true})).toBeVisible();
      await browserExpect(page.getByRole("alertdialog")).toHaveCount(0);
      expect(state.reads).toBe(3);
      expect(state.writes).toEqual([{expected_scope: SCOPE, expected_revision: 4}]);
      // When the administrator tries again.
      state.clearStatus = 200;
      await page.getByRole("button", {name: "Clear old switches", exact: true}).click();
      // Then a new confirmation is needed and the new revision is sent.
      await browserExpect(page.getByRole("alertdialog")).toBeVisible();
      expect(state.writes).toHaveLength(1);
      await page.getByRole("button", {name: "Confirm clear old switches"}).click();
      await browserExpect(page.getByRole("button", {name: "Clear old switches", exact: true})).toHaveCount(0);
      expect(state.writes).toEqual([{expected_scope: SCOPE, expected_revision: 4},
        {expected_scope: "c".repeat(64), expected_revision: 10}]);
    } finally { await fixture.close(); }
  }, 30000);

  it.each([403, 503])("does not offer stale confirmation when the refresh returns %s", async code => {
    // Given a refresh that fails.
    const fixture = await openSettings();
    try {
      const {page, state} = fixture;
      state.readStatus = code;
      // When the administrator asks to clear old switches.
      await page.getByRole("button", {name: "Clear old switches", exact: true}).click();
      // Then an error shows and no confirmation is offered.
      await browserExpect(page.getByRole("alert")).toBeVisible();
      await browserExpect(page.getByRole("alertdialog")).toHaveCount(0);
      expect(state.reads).toBe(2);
      expect(state.writes).toEqual([]);
    } finally { await fixture.close(); }
  }, 30000);

  it("removes the clear action when the refreshed tree has no dormant switches", async () => {
    // Given a server whose dormant switches are already gone.
    const fixture = await openSettings();
    try {
      const {page, state} = fixture;
      state.tree = {...treeJson(5, {dormant: false}), controls: {...treeJson(5).controls, choices: [],
        saved_switches_out_of_scope: false}};
      // When the administrator asks to clear them.
      await page.getByRole("button", {name: "Clear old switches", exact: true}).click();
      // Then the action disappears with no confirmation and no write.
      await browserExpect(page.getByRole("button", {name: "Clear old switches", exact: true})).toHaveCount(0);
      await browserExpect(page.getByRole("alertdialog")).toHaveCount(0);
      expect(state.reads).toBe(2);
      expect(state.writes).toEqual([]);
    } finally { await fixture.close(); }
  }, 30000);

  it("retains the conflict and refresh error without retrying the clear", async () => {
    // Given an open confirmation, a refused clear and a failing refresh.
    const fixture = await openSettings();
    try {
      const {page, state} = fixture;
      await page.getByRole("button", {name: "Clear old switches", exact: true}).click();
      await browserExpect(page.getByRole("alertdialog")).toBeVisible();
      state.clearStatus = 409;
      state.readStatus = 503;
      // When the clear is confirmed.
      await page.getByRole("button", {name: "Confirm clear old switches"}).click();
      // Then both reasons show and the clear is not retried.
      await browserExpect(page.getByRole("alert")).toContainText("Plugin configuration changed; refresh. The assistant plugin list could not be loaded.");
      await browserExpect(page.getByRole("alertdialog")).toHaveCount(0);
      expect(state.reads).toBe(3);
      expect(state.writes).toHaveLength(1);
    } finally { await fixture.close(); }
  }, 30000);

  it("does not retry an ambiguous clear failure or reload as though it were a conflict", async () => {
    // Given an open confirmation and a server error on the clear.
    const fixture = await openSettings();
    try {
      const {page, state} = fixture;
      await page.getByRole("button", {name: "Clear old switches", exact: true}).click();
      await browserExpect(page.getByRole("alertdialog")).toBeVisible();
      state.clearStatus = 503;
      // When the clear is confirmed.
      await page.getByRole("button", {name: "Confirm clear old switches"}).click();
      // Then the error shows, with no retry and no reload.
      await browserExpect(page.getByRole("alert")).toBeVisible();
      await browserExpect(page.getByRole("alertdialog")).toHaveCount(0);
      expect(state.reads).toBe(2);
      expect(state.writes).toHaveLength(1);
    } finally { await fixture.close(); }
  }, 30000);

  it("keeps confirmation closed during refresh and ignores its response after unmount", async () => {
    // Given a refresh that waits until it is released.
    const fixture = await openSettings();
    let release: () => void = () => undefined;
    const response = new Promise<void>(resolve => { release = resolve; });
    try {
      const {page, state} = fixture;
      await page.route("**/api/personal-ai/plugins", async route => {
        state.reads += 1;
        await response;
        await route.fulfill({json: treeJson(12, {dormant: true})});
      });
      // When the administrator asks to clear old switches.
      await page.getByRole("button", {name: "Clear old switches", exact: true}).click();
      // Then the action is disabled and no confirmation shows while the refresh runs.
      await browserExpect.poll(() => state.reads).toBe(2);
      await browserExpect(page.getByRole("button", {name: "Clear old switches", exact: true})).toBeDisabled();
      await browserExpect(page.getByRole("alertdialog")).toHaveCount(0);
      // When the settings unmount before the refresh answers.
      await page.evaluate(() => {
        const hide = Reflect.get(window, "hideSettings");
        if (typeof hide !== "function") throw new Error("Missing settings fixture");
        hide();
      });
      release();
      // Then nothing renders and nothing is written.
      await browserExpect(page.locator("#root")).toBeEmpty();
      expect(state.writes).toEqual([]);
    } finally { release(); await fixture.close(); }
  }, 30000);
});

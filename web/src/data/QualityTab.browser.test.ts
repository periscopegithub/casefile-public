import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {dataEntry, datasetJson, HIGHER, openData, policyJson, SELF, uploadJson, UUID} from "./dataTestSupport";
import type {DataLog, DataWho} from "./dataTestSupport";

let code: Bundle;
beforeAll(async () => { code = await bundle(dataEntry); }, 60000);

const PATH = "/data?tab=quality&dataset=d-1";
const NO_ACTIVE = "Active policy: none. New previews have no quality policy until an approver activates one.";
const ACTIVATION_ACK = "I reviewed policy version 1 and understand activation changes the policy for future previews.";
const withPolicy = (policies: readonly unknown[] = []) => ({state: {datasets: [datasetJson()],
  uploads: {"d-1": [uploadJson()]}, policies: {"d-1": [...policies]}}});
const posts = (log: DataLog, path: string) => log.sent.filter(item => item.method === "POST" && item.path === path);
const policyEditor = (page: Page) => page.getByRole("region", {name: "Dataset quality policy"});
const activate = (page: Page) => page.getByRole("button", {name: "Activate version 1", exact: true});
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

async function expectGatedActivation(who: DataWho, reason: string) {
  const {browser, page, errors, log} = await openData(code, PATH, who, withPolicy([policyJson()]));
  try {
    // When the reader selects version 1.
    await policyEditor(page).getByLabel("Policy version").selectOption("1");
    // Then Activate is inert with the server's reason and no acknowledgement is asked.
    await browserExpect(activate(page)).toHaveAttribute("aria-disabled", "true");
    await browserExpect(page.getByRole("checkbox", {name: ACTIVATION_ACK})).toHaveCount(0);
    await activate(page).hover();
    await browserExpect(page.locator('[data-slot="tooltip-content"]')).toHaveText(reason);
    await activate(page).click({force: true});
    await sleep(500);
    expect(posts(log, "/api/datasets/d-1/quality-policies/1/activate")).toEqual([]);
    expect(errors).toEqual([]);
  } finally { await browser.close(); }
}

describe("the quality tab", () => {
  it("saves a new policy version without activating it", async () => {
    // Given ana on the Quality tab of a dataset without policies.
    const {browser, page, errors, log} = await openData(code, PATH, "ana", withPolicy());
    try {
      const editor = policyEditor(page);
      await browserExpect(editor.getByText(NO_ACTIVE, {exact: true})).toBeVisible();
      // When she drafts one required check on name and saves it.
      await editor.getByLabel("Policy name").fill("Required names");
      await editor.getByRole("button", {name: "Add check", exact: true}).click();
      await editor.getByLabel("Name", {exact: true}).fill("Name required");
      await editor.getByLabel("Property name").fill("name");
      await editor.getByRole("button", {name: "Save new policy version", exact: true}).click();
      // Then exactly that policy is sent and she is told.
      await browserExpect.poll(() => posts(log, "/api/datasets/d-1/quality-policies").length).toBe(1);
      expect(posts(log, "/api/datasets/d-1/quality-policies")[0]?.body).toEqual({name: "Required names",
        checks: [{id: expect.any(String), name: "Name required", kind: "required", severity: "blocking",
          property_name: "name"}], request_id: expect.stringMatching(UUID)});
      await browserExpect(page.getByText("Policy version 1 saved", {exact: true})).toBeVisible();
      // And nothing was activated.
      await browserExpect(editor.getByText(NO_ACTIVE, {exact: true})).toBeVisible();
      expect(log.sent.filter(item => item.path.endsWith("/activate"))).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the author a disabled Activate with the exact reason", async () => {
    // Given ana, who saved policy version 1.
    await expectGatedActivation("ana", SELF);
  }, 30000);

  it("activates a policy version for an eligible approver", async () => {
    // Given ben and ana's policy version 1.
    const {browser, page, errors, log} = await openData(code, PATH, "ben", withPolicy([policyJson()]));
    try {
      // When he selects it, acknowledges and activates it.
      await policyEditor(page).getByLabel("Policy version").selectOption("1");
      await browserExpect(activate(page)).toBeDisabled();
      await page.getByRole("checkbox", {name: ACTIVATION_ACK}).check();
      await browserExpect(activate(page)).toBeEnabled();
      await activate(page).click();
      // Then the activation binds the workspace and active versions.
      await browserExpect.poll(() => posts(log, "/api/datasets/d-1/quality-policies/1/activate").length).toBe(1);
      expect(posts(log, "/api/datasets/d-1/quality-policies/1/activate")[0]?.body).toEqual({expected_version: 7,
        expected_active_version: null, acknowledged: true, request_id: expect.stringMatching(UUID)});
      // And he is told and the policy is active.
      await browserExpect(page.getByText("Policy version 1 is active", {exact: true})).toBeVisible();
      await browserExpect(policyEditor(page).getByText("Active policy: version 1", {exact: true})).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the read-only Team's reason", async () => {
    // Given vic, whose Team reads but can't approve.
    await expectGatedActivation("vic", HIGHER);
  }, 30000);
});

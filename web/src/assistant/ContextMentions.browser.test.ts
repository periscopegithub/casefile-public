import { expect as browserExpect } from "@playwright/test";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { createTestScreenshots } from "../../scripts/assistant-test-screenshots.mjs";
import type { TestScreenshots } from "../../scripts/assistant-test-screenshots.mjs";
import { buildMentionsHarness, entity, fixtureReply, openMentions } from "./contextMentionBrowser.testSupport";

let screenshots: TestScreenshots;
beforeAll(async () => {
  screenshots = await createTestScreenshots("ontograph-context-mentions-");
  await buildMentionsHarness();
}, 60000);
afterAll(async () => {
  await screenshots?.close();
}, 60000);
const searched = (urls: string) => urls.trim().split("\n").filter(url => url.includes("/api/entities/search"));
describe("context mention picker", () => {
  it("disables a sixth object when five IDs are already selected", async () => {
    const fixture = await openMentions({ query: "Object", selectedIds: Array.from({ length: 5 }, (_, i) => `object-${i + 1}`) });
    try {
      const sixth = fixture.page.getByRole("option", { name: /Object 6/ });
      await browserExpect(sixth).toBeDisabled();
      await browserExpect(sixth).toHaveAttribute("aria-disabled", "true");
      await sixth.click({ force: true });
      await browserExpect(fixture.page.locator("#objects")).toHaveText("[]");
    } finally { await fixture.close(); }
  }, 15000);
  it("debounces each query for 250 ms and cancels a pending debounce on unmount", async () => {
    const fixture = await openMentions({ clock: true, query: "Object" });
    const { page, requests } = fixture;
    try {
      await browserExpect(page.getByText("Loading entities…")).toBeVisible();
      await page.clock.runFor(249); expect(requests).toHaveLength(0);
      await page.getByLabel("Search context").fill("Object 6");
      await page.clock.runFor(249); expect(requests).toHaveLength(0);
      await page.clock.runFor(1);
      await browserExpect(page.getByRole("option", { name: /Object 6/ })).toBeVisible();
      expect(requests.map(request => new URL(request.url()).searchParams.get("q"))).toEqual(["Object 6"]);
      const count = requests.length;
      await page.getByLabel("Search context").fill("cancelled");
      await page.getByRole("button", { name: "Toggle picker" }).click();
      await page.clock.runFor(300);
      expect(requests).toHaveLength(count);
    } finally { await fixture.close(); }
  }, 15000);
  it("allows the fifth explicit object and prevents a sixth or duplicate", async () => {
    // Given four attached objects and a search that lists six accounts.
    const fixture = await openMentions({ query: "Object", selectedIds: ["object-1", "object-2", "object-3", "object-4"] });
    const { page } = fixture;
    try {
      const objects = page.getByRole("group", { name: "Accounts", exact: true });
      await browserExpect(objects.getByRole("option", { name: /Object 1/ })).toBeDisabled();
      await browserExpect(page.locator("#objects")).toHaveText("[]");
      // When the fifth is attached, then it is passed up once and the sixth and the duplicate are refused.
      await objects.getByRole("option", { name: /Object 5/ }).click();
      await browserExpect(page.locator("#objects")).toHaveText(JSON.stringify([{ id: "object-5", name: "Object 5" }]));
      await browserExpect(objects.getByRole("option", { name: /Object 6/ })).toBeDisabled();
      await browserExpect(objects.getByRole("option", { name: /Object 5/ })).toBeDisabled();
      await browserExpect(page.getByText("5 objects selected. Remove one to add another.")).toBeVisible();
    } finally { await fixture.close(); }
  }, 15000);
  it("groups entities by type in presentation order with plural labels in a labelled listbox", async () => {
    // Given hits of three listed types and one type the presentation does not list.
    const items = [entity("ana", "Ana Astor", "person"), entity("ledger", "Aster ledger", "ledger_entry"),
      entity("payroll", "Aster payroll", "account"), entity("aster", "Aster Holdings", "organization"), entity("bo", "Bo Astley", "person")];
    const fixture = await openMentions({ query: "Ast", respond: () => ({ body: { items } }) });
    const { page, requests } = fixture;
    try {
      const listbox = page.getByRole("listbox", { name: "Attach entities", exact: true });
      const options = listbox.getByRole("option");
      // Then each type is one named group, in the presentation's order, with the unlisted type last.
      await browserExpect(options).toHaveCount(5);
      await browserExpect(listbox).toHaveAttribute("id", "mentions");
      const groups = listbox.getByRole("group");
      await browserExpect(groups).toHaveCount(4);
      for (const [index, name] of ["People", "Organizations", "Accounts", "Ledger entry"].entries())
        await browserExpect(groups.nth(index)).toHaveAccessibleName(name);
      await browserExpect(listbox.getByRole("group", { name: "People", exact: true }).getByRole("option")).toHaveText([/^Ana Astor/, /^Bo Astley/]);
      await browserExpect(options.first()).toHaveAttribute("data-object-id", "ana");
      expect(requests.map(request => new URL(request.url()).searchParams.get("q"))).toEqual(["Ast"]);
      const ids = await options.evaluateAll(elements => elements.map(element => element.id));
      expect(new Set(ids).size).toBe(5);
      expect(ids.every(id => id.startsWith("mentions-") && !/\s/.test(id))).toBe(true);
      await browserExpect(listbox.locator('[aria-selected="true"]')).toHaveCount(0);
      await browserExpect(page.getByText("Enter attaches · Shift+Enter previews", { exact: true })).toBeVisible();
      await browserExpect(listbox.getByText("Enter attaches · Shift+Enter previews")).toHaveCount(0);
      await browserExpect(listbox.getByRole("button")).toHaveCount(0);
      await browserExpect(page.getByRole("button", { name: "Preview", exact: true })).toBeDisabled();
      // When one is attached and the picker is closed and opened again, the option ids stay the same.
      await listbox.getByRole("option", { name: /Aster payroll/ }).click();
      await browserExpect(listbox.getByRole("option", { name: /Aster payroll/ })).toHaveAttribute("aria-disabled", "true");
      expect(await options.evaluateAll(elements => elements.map(element => element.id))).toEqual(ids);
      await page.getByRole("button", { name: "Toggle picker" }).click();
      await page.getByRole("button", { name: "Toggle picker" }).click();
      await browserExpect(options).toHaveCount(5);
      expect(await options.evaluateAll(elements => elements.map(element => element.id))).toEqual(ids);
    } finally { await fixture.close(); }
  }, 15000);
  it("marks the active option, previews it from the hint line, and leaves scrolling to the parent", async () => {
    const fixture = await openMentions({ query: "Object" });
    const { page } = fixture;
    try {
      const picker = page.locator("#picker"), listbox = page.getByRole("listbox", { name: "Attach entities", exact: true });
      const first = listbox.getByRole("option", { name: /Object 1/ }), preview = page.getByRole("button", { name: "Preview", exact: true });
      await browserExpect(first).toBeVisible();
      await browserExpect(preview).toBeDisabled();
      await page.getByLabel("Active option").fill(await first.getAttribute("id") ?? "");
      await browserExpect(first).toHaveAttribute("aria-selected", "true");
      await browserExpect(listbox.locator('[aria-selected="true"]')).toHaveCount(1);
      expect(await first.evaluate(element => getComputedStyle(element).outlineStyle)).toBe("solid");
      await screenshots.capture(picker, "picker.png");
      await preview.click();
      await browserExpect(page.locator("#preview")).toHaveText("object-1");
      await browserExpect(page.locator("#objects")).toHaveText("[]");
      await first.click();
      await browserExpect(page.locator("#objects")).toHaveText(JSON.stringify([{ id: "object-1", name: "Object 1" }]));
      await browserExpect(first).toHaveAttribute("aria-selected", "false");
      await browserExpect(preview).toBeDisabled();
      const geometry = await picker.evaluate(element => ({ height: element.clientHeight, scroll: element.scrollHeight,
        innerOverflow: getComputedStyle(element.firstElementChild ?? element).overflowY }));
      expect(geometry.height).toBeLessThanOrEqual(240);
      expect(geometry.scroll).toBeGreaterThan(geometry.height);
      expect(geometry.innerOverflow).toBe("visible");
    } finally { await fixture.close(); }
  }, 15000);
  it("wraps long entity labels without horizontal overflow", async () => {
    const name = `Synthetic account ${"long-label-".repeat(12)}`;
    const fixture = await openMentions({ query: "Synthetic", respond: () => ({ body: { items: [entity("long-object", name, "account")] } }) });
    try {
      const { page } = fixture;
      const choice = page.getByRole("option", { name: new RegExp("Synthetic account") });
      await browserExpect(choice).toBeVisible();
      expect(await choice.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);
      expect(await choice.evaluate(element => element.getBoundingClientRect().height >= 40)).toBe(true);
      await screenshots.capture(page.locator("#picker"), "picker-long-label.png");
      await choice.click();
      await browserExpect(page.locator("#objects")).toHaveText(JSON.stringify([{ id: "long-object", name }]));
    } finally { await fixture.close(); }
  }, 15000);
  it("shows an inline error when the entity search fails and attaches nothing", async () => {
    // Given an entity search the server refuses.
    const fixture = await openMentions({ query: "Object", respond: () => ({ status: 403, body: { detail: "Synthetic permission denied" } }) });
    try {
      const { page } = fixture;
      // Then the refusal shows inline, verbatim, with no options and nothing attached.
      await browserExpect(page.getByRole("alert")).toHaveText("Could not load entities: Synthetic permission denied");
      await browserExpect(page.locator('#picker [role="option"]')).toHaveCount(0);
      await browserExpect(page.locator("#objects")).toHaveText("[]");
    } finally { await fixture.close(); }
  }, 15000);
  it("handles empty, overlong-query, and disabled states without implicit attachment", async () => {
    const fixture = await openMentions({ disabled: true });
    const { page, requests } = fixture;
    try {
      await browserExpect(page.getByText("Context selection is unavailable.")).toBeVisible();
      expect(requests).toHaveLength(0);
      await page.getByLabel("Search context").fill("unmatched");
      await page.getByRole("button", { name: "Toggle disabled" }).click();
      await browserExpect(page.getByText("No matching entities.")).toBeVisible();
      const count = requests.length;
      await page.getByLabel("Search context").fill("q".repeat(201));
      await browserExpect(page.getByRole("alert")).toHaveText("Could not load entities: Context search is limited to 200 characters.");
      expect(requests).toHaveLength(count);
      await page.getByLabel("Search context").fill("   ");
      await page.waitForTimeout(300);
      await browserExpect(page.getByRole("alert")).toHaveCount(0);
      expect(requests).toHaveLength(count);
      await browserExpect(page.locator("#picker button")).toHaveCount(0);
      await browserExpect(page.locator('#picker [role="option"]')).toHaveCount(0);
      await browserExpect(page.locator("#objects")).toHaveText("[]");
    } finally { await fixture.close(); }
  }, 15000);
  it("aborts query, identity and unmount scopes and ignores late old responses", async () => {
    let hold = true;
    const releases: (() => void)[] = [];
    const fixture = await openMentions({ query: "Object", respond: request => {
      const response = fixtureReply(request);
      return !hold ? response : new Promise(resolve => releases.push(() => resolve(response)));
    } });
    const { page, requests } = fixture;
    try {
      await browserExpect.poll(() => requests.length).toBe(1);
      await page.getByLabel("Search context").fill("Object 6");
      await browserExpect.poll(() => requests.length).toBe(2);
      await page.getByRole("button", { name: "Switch identity" }).click();
      await browserExpect.poll(() => requests.length).toBe(3);
      await page.getByRole("button", { name: "Toggle picker" }).click();
      await browserExpect(page.getByRole("region", { name: "Context mentions", exact: true })).toHaveCount(0);
      expect(searched(await page.locator("#aborted").textContent() ?? "")).toHaveLength(3);
      hold = false; releases.forEach(release => release());
      await page.getByRole("button", { name: "Toggle picker" }).click();
      await browserExpect(page.getByRole("option", { name: /Bob Object 6/ })).toBeVisible();
      await browserExpect(page.getByRole("option", { name: /^Object/ })).toHaveCount(0);
      await browserExpect(page.getByRole("alert")).toHaveCount(0);
      await browserExpect(page.locator("#objects")).toHaveText("[]");
      expect(requests.slice(3).every(request => request.headers()["authorization"] === "Bearer synthetic-bob")).toBe(true);
    } finally { hold = false; releases.forEach(release => release()); await fixture.close(); }
  }, 15000);
});

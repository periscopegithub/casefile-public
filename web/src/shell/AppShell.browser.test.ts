import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, openPage, origin} from "../test/browserBuild";
import type {Bundle, PageOptions} from "../test/browserBuild";
import {appEntry, navigateTo, paneWidth, settle, shellApi, signIn, storedPrefs, tokens} from "./shellTestSupport";
import type {Who} from "./shellTestSupport";

const notice = "Ontograph needs a desktop browser window at least 1280 × 720 pixels. Widen this window to continue.";
const mainLabels = ["Dashboard", "Graph", "Review", "Sources", "Data", "Summaries & dashboards", "Hypotheses",
  "Automation", "Schema"];
const typePlurals = ["People", "Organizations", "Vehicles", "Accounts", "Phones", "Addresses", "Vessels", "Cases", "Texts"];
const WIDTH = 1280;

let code: Bundle;
beforeAll(async () => { code = await bundle(appEntry); }, 60000);

async function open(who: Who | null, options: PageOptions = {}) {
  const api = shellApi();
  const opened = await openPage(code, api.reply, options);
  if (who) await signIn(opened.page, tokens[who]);
  return {...opened, log: api.log};
}

const nav = (page: Page) => page.getByRole("navigation", {name: "Main navigation"});
const rail = (page: Page) => page.getByRole("toolbar", {name: "Co-pilot rail"});
const separator = (page: Page) => page.getByRole("separator", {name: "Resize co-pilot pane"});
const badge = (page: Page) => page.locator('[aria-label^="Co-pilot context: "]');

async function width(page: Page, selector: string | ReturnType<Page["locator"]>) {
  const locator = typeof selector === "string" ? page.locator(selector) : selector;
  return (await locator.boundingBox())?.width ?? 0;
}

// The sidebar collapses after a short delay and then animates its width: measure once the animation has ended,
// however slowly the machine plays it.
async function collapsedWidth(page: Page) {
  await browserExpect(nav(page)).toHaveAttribute("data-expanded", "false");
  await nav(page).evaluate(element => Promise.allSettled(element.getAnimations().map(animation => animation.finished)));
  return width(page, nav(page));
}

async function reloadAndSignIn(page: Page, who: Who) {
  await page.reload();
  await signIn(page, tokens[who]);
}

async function drag(page: Page, toX: number, samples: number[] = []) {
  const box = await separator(page).boundingBox();
  if (!box) throw new Error("The separator is not shown");
  const x = box.x + box.width / 2, y = box.y + box.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  for (let step = 1; step <= 12; step++) {
    await page.mouse.move(x + (toX - x) * step / 12, y);
    samples.push(await paneWidth(page));
  }
  await page.mouse.up();
  await settle(page);
}

const percent = (pixels: number) => pixels / WIDTH * 100;

describe("the Ontograph app shell", () => {
  it("shows the D3 layout at 1280 × 800 with the co-pilot pane at 30%", async () => {
    // Given the app at 1280 × 800 and cara signed in.
    const {browser, page, errors} = await open("cara");
    try {
      // Then the header carries the wordmark, the sidebar is a 48 px rail and the header is 56 px high.
      await browserExpect(nav(page)).toBeVisible();
      await browserExpect(page.getByRole("link", {name: "Ontograph home"})).toContainText("Ontograph");
      expect(await width(page, nav(page))).toBe(48);
      expect((await page.locator("header").first().boundingBox())?.height).toBe(56);
      // And the co-pilot pane is 30% of the window with a separator before it.
      await browserExpect(page.locator("#copilot-pane")).toBeVisible();
      expect(Math.abs(await paneWidth(page) - 384)).toBeLessThanOrEqual(2);
      await browserExpect(separator(page)).toHaveCount(1);
      // And nothing was written to storage on mount.
      expect(await storedPrefs(page)).toEqual({});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("collapses the pane to the edge rail with Control+J and back, and keeps it collapsed after a reload", async () => {
    // Given cara signed in with the pane open.
    const {browser, page, errors} = await open("cara");
    try {
      await browserExpect(page.locator("#copilot-pane")).toBeVisible();
      // When Control+J is pressed.
      await page.keyboard.press("Control+j");
      // Then only the 36 px edge rail shows, with its two buttons, and the closed state is stored.
      await browserExpect(page.locator("#copilot-pane")).toBeHidden();
      expect(await paneWidth(page)).toBe(0);
      await browserExpect(rail(page)).toBeVisible();
      expect(await width(page, rail(page))).toBe(36);
      await browserExpect(rail(page).getByRole("button", {name: "Open co-pilot"})).toBeVisible();
      await browserExpect(rail(page).getByRole("button", {name: "Search conversations"})).toBeVisible();
      expect((await storedPrefs(page))["ontograph:pane:open"]).toBe("0");
      // When the page reloads and cara signs in again.
      await reloadAndSignIn(page, "cara");
      // Then the pane is still collapsed.
      await browserExpect(rail(page)).toBeVisible();
      await browserExpect(page.locator("#copilot-pane")).toBeHidden();
      // When Control+J is pressed again.
      await page.keyboard.press("Control+j");
      // Then the pane is back at 30% and the open state is stored.
      await browserExpect(page.locator("#copilot-pane")).toBeVisible();
      await browserExpect.poll(async () => Math.abs(await paneWidth(page) - 384)).toBeLessThanOrEqual(2);
      expect((await storedPrefs(page))["ontograph:pane:open"]).toBe("1");
      await browserExpect(rail(page)).toHaveCount(0);
      // When the pane's own collapse button, the rail and the header toggle are used.
      await page.getByRole("button", {name: "Collapse co-pilot"}).click();
      await browserExpect(page.locator("#copilot-pane")).toBeHidden();
      await rail(page).getByRole("button", {name: "Open co-pilot"}).click();
      await browserExpect(page.locator("#copilot-pane")).toBeVisible();
      const toggle = page.getByRole("button", {name: "Toggle co-pilot"});
      await browserExpect(toggle).toHaveAttribute("aria-pressed", "true");
      await toggle.click();
      await browserExpect(page.locator("#copilot-pane")).toBeHidden();
      await browserExpect(toggle).toHaveAttribute("aria-pressed", "false");
      await toggle.click();
      await browserExpect(page.locator("#copilot-pane")).toBeVisible();
      await browserExpect(toggle).toHaveAttribute("aria-pressed", "true");
      // Then Meta+J toggles it too.
      await page.keyboard.press("Meta+j");
      await browserExpect(page.locator("#copilot-pane")).toBeHidden();
      await page.keyboard.press("Meta+j");
      await browserExpect(page.locator("#copilot-pane")).toBeVisible();
      expect(Math.abs(await paneWidth(page) - 384)).toBeLessThanOrEqual(2);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("clamps dragging between 25% and 60%, stores the size, and collapses when dragged past the minimum", async () => {
    // Given cara signed in with the pane open at 30%.
    const {browser, page, errors} = await open("cara");
    const samples: number[] = [];
    const stored = async () => Number((await storedPrefs(page))["ontograph:pane:size"]);
    try {
      await browserExpect(page.locator("#copilot-pane")).toBeVisible();
      // When the separator is dragged 700 px to the left.
      const start = await separator(page).boundingBox();
      await drag(page, (start?.x ?? 0) - 700, samples);
      // Then the pane stops at 60% and that size is stored with at most one decimal place.
      expect(Math.abs(percent(await paneWidth(page)) - 60)).toBeLessThanOrEqual(0.5);
      expect((await storedPrefs(page))["ontograph:pane:size"]).toMatch(/^\d{2}(\.\d)?$/);
      expect(Math.abs(await stored() - 60)).toBeLessThanOrEqual(0.5);
      // When it is dragged to the 26% mark.
      await drag(page, WIDTH * 0.74, samples);
      // Then the pane is 26% wide and 26 is stored.
      expect(Math.abs(percent(await paneWidth(page)) - 26)).toBeLessThanOrEqual(0.5);
      expect(Math.abs(await stored() - 26)).toBeLessThanOrEqual(0.5);
      // When the page reloads and cara signs in again.
      await reloadAndSignIn(page, "cara");
      // Then the pane comes back at 26%.
      await browserExpect(page.locator("#copilot-pane")).toBeVisible();
      await browserExpect.poll(async () => Math.abs(percent(await paneWidth(page)) - 26)).toBeLessThanOrEqual(0.5);
      // When the separator is dragged to the right edge.
      await drag(page, WIDTH - 1, samples);
      // Then the pane collapses to the rail, the closed state is stored and the size is kept.
      await browserExpect(page.locator("#copilot-pane")).toBeHidden();
      await browserExpect(rail(page)).toBeVisible();
      expect((await storedPrefs(page))["ontograph:pane:open"]).toBe("0");
      expect(Math.abs(await stored() - 26)).toBeLessThanOrEqual(0.5);
      // And no open width seen during the drags was outside 25% to 60%.
      for (const sample of samples.filter(sample => sample > 0)) {
        expect(percent(sample)).toBeGreaterThanOrEqual(24.5);
        expect(percent(sample)).toBeLessThanOrEqual(60.5);
      }
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("expands, pins and collapses the sidebar as Ontograph does, and the pin survives a reload", async () => {
    // Given cara signed in with the 48 px sidebar rail.
    const {browser, page, errors} = await open("cara");
    const navWidth = () => width(page, nav(page));
    try {
      expect(await navWidth()).toBe(48);
      // When the hamburger is clicked.
      await page.getByRole("button", {name: "Expand sidebar"}).click();
      // Then the sidebar is 240 px wide.
      await browserExpect.poll(navWidth).toBe(240);
      // When the mouse leaves it.
      await page.mouse.move(900, 400);
      // Then it stays expanded for a moment, then collapses.
      expect(await navWidth()).toBe(240);
      await page.waitForTimeout(100);
      expect(await navWidth()).toBe(240);
      expect(await collapsedWidth(page)).toBe(48);
      // When it is expanded and pinned.
      await page.getByRole("button", {name: "Expand sidebar"}).click();
      await page.getByRole("button", {name: "Pin sidebar open"}).click();
      // Then the pin is stored and leaving keeps it expanded.
      expect((await storedPrefs(page))["ontograph:sidebar:pinned"]).toBe("1");
      await page.mouse.move(900, 400);
      await page.waitForTimeout(700);
      expect(await navWidth()).toBe(240);
      // When the page reloads and cara signs in again.
      await reloadAndSignIn(page, "cara");
      // Then the sidebar is still pinned open.
      await browserExpect.poll(navWidth).toBe(240);
      const unpin = page.getByRole("button", {name: "Unpin sidebar"});
      await browserExpect(unpin).toHaveAttribute("aria-pressed", "true");
      // When it is unpinned.
      await unpin.click();
      // Then the pin is cleared but it stays expanded until the mouse leaves.
      expect((await storedPrefs(page))["ontograph:sidebar:pinned"]).toBe("0");
      await page.waitForTimeout(500);
      expect(await navWidth()).toBe(240);
      await page.mouse.move(900, 400);
      expect(await collapsedWidth(page)).toBe(48);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("lists the D4 items and the entity types grouped by category in presentation order, and marks the active item", async () => {
    // Given cara signed in with the sidebar expanded and pinned.
    const {browser, page, errors} = await open("cara");
    try {
      await page.getByRole("button", {name: "Expand sidebar"}).click();
      await page.getByRole("button", {name: "Pin sidebar open"}).click();
      await browserExpect(nav(page).getByRole("link", {name: "People"})).toBeVisible();
      // Then the links are the D4 items, with the entity types inside the expanded Entities group.
      await browserExpect(nav(page).getByRole("button", {name: "Entities"})).toHaveAttribute("aria-expanded", "true");
      const links = await nav(page).getByRole("link").evaluateAll(items => items.map(item => item.textContent?.trim() ?? ""));
      expect(links).toEqual(["Dashboard", ...typePlurals, ...mainLabels.slice(1)]);
      // And the types sit under their category headings in presentation order, the added type last among objects.
      const text = await nav(page).evaluate(element => element.textContent ?? "");
      const order = ["OBJECTS", ...typePlurals.slice(0, 7), "EVENTS", "Cases", "DOCUMENTS", "Texts"]
        .map(word => text.indexOf(word));
      expect(order.every(index => index >= 0)).toBe(true);
      expect([...order].sort((a, b) => a - b)).toEqual(order);
      await browserExpect(nav(page).getByRole("link", {name: "People"})).toHaveAttribute("href", "/entities?type=person");
      // When Graph is clicked.
      await nav(page).getByRole("link", {name: "Graph"}).click();
      // Then the URL and heading follow, and Graph is the active item with a 3 px left border.
      await browserExpect(page.getByRole("heading", {level: 1, name: "Graph"})).toBeVisible();
      expect(new URL(page.url()).pathname).toBe("/graph");
      const graph = nav(page).getByRole("link", {name: "Graph"});
      await browserExpect(graph).toHaveAttribute("aria-current", "page");
      expect(await graph.evaluate(element => getComputedStyle(element).borderLeftWidth)).toBe("3px");
      await browserExpect(nav(page).locator('[aria-current="page"]')).toHaveCount(1);
      // When the sidebar is unpinned and collapses.
      await page.getByRole("button", {name: "Unpin sidebar"}).click();
      await page.mouse.move(900, 400);
      expect(await collapsedWidth(page)).toBe(48);
      // Then hovering the entity types trigger shows the same groups.
      await page.getByRole("button", {name: "Open entity types menu"}).or(page.getByLabel("Open entity types menu")).first()
        .hover();
      for (const heading of ["OBJECTS", "EVENTS", "DOCUMENTS"]) {
        await browserExpect(page.getByText(heading, {exact: true}).last()).toBeVisible();
      }
      for (const plural of typePlurals) {
        await browserExpect(page.getByRole("link", {name: plural, exact: true}).last()).toBeVisible();
      }
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("hides admin items for non-admins and Organisation AI for non-AI-admins", async () => {
    const adminLinks = ["Org chart", "Users", "Organisation AI"];
    const count = (page: Page, name: string) => nav(page).getByRole("link", {name, exact: true}).count();
    // Given cara, who is neither a system admin nor an AI admin.
    const cara = await open("cara");
    try {
      // Then no admin link is shown.
      await browserExpect(nav(cara.page).getByRole("link", {name: "Dashboard", exact: true})).toBeVisible();
      for (const name of adminLinks) expect(await count(cara.page, name)).toBe(0);
      expect(cara.errors).toEqual([]);
    } finally { await cara.browser.close(); }
    // Given the local developer, who is both.
    const developer = await open("localDeveloper");
    try {
      // Then all three admin links are shown.
      await browserExpect(nav(developer.page).getByRole("link", {name: "Dashboard", exact: true})).toBeVisible();
      for (const name of adminLinks) expect(await count(developer.page, name)).toBe(1);
      expect(developer.errors).toEqual([]);
    } finally { await developer.browser.close(); }
    // Given zoe, a system admin without a Team.
    const zoe = await open("zoe");
    try {
      // Then the root sends her to the org chart and only the admin items show.
      await browserExpect(zoe.page.getByRole("heading", {level: 1, name: "Org chart"})).toBeVisible();
      expect(new URL(zoe.page.url()).pathname).toBe("/admin/org");
      expect(await count(zoe.page, "Org chart")).toBe(1);
      expect(await count(zoe.page, "Users")).toBe(1);
      expect(await count(zoe.page, "Organisation AI")).toBe(0);
      expect(await count(zoe.page, "Dashboard")).toBe(0);
      // And there is no co-pilot pane, rail or toggle, and no Team request goes out.
      await browserExpect(zoe.page.locator("#copilot-pane")).toHaveCount(0);
      await browserExpect(rail(zoe.page)).toHaveCount(0);
      await browserExpect(zoe.page.getByRole("button", {name: "Toggle co-pilot"})).toHaveCount(0);
      await settle(zoe.page, 500);
      expect(zoe.log.paths.filter(path => /^\/api\/(presentation|changes|entities\/search)/.test(path))).toEqual([]);
      expect(zoe.errors).toEqual([]);
    } finally { await zoe.browser.close(); }
  }, 60000);

  it("shows the user chip with the display name, staff id and Team label, and signs out", async () => {
    // Given cara signed in.
    const cara = await open("cara");
    try {
      // Then the chip names her, her staff id and her Team.
      const chip = cara.page.getByLabel("Signed in as Cara");
      await browserExpect(chip).toContainText("Cara");
      await browserExpect(chip).toContainText("cara");
      await browserExpect(chip).toContainText("Head office Global Global (T0001)");
      // When she signs out.
      await cara.page.getByRole("button", {name: "Sign out"}).click();
      // Then the sign-in page is back.
      await browserExpect(cara.page.getByRole("heading", {level: 1, name: "Sign in to Ontograph"})).toBeVisible();
      await browserExpect(nav(cara.page)).toHaveCount(0);
      expect(cara.errors).toEqual([]);
    } finally { await cara.browser.close(); }
    // Given zoe, who has no Team.
    const zoe = await open("zoe");
    try {
      // Then her chip says No Team.
      await browserExpect(zoe.page.getByLabel("Signed in as Zoe")).toContainText("No Team");
      expect(zoe.errors).toEqual([]);
    } finally { await zoe.browser.close(); }
  }, 30000);

  it("shows the current view in the co-pilot context badge 300 ms after it settles", async () => {
    // Given cara signed in on the dashboard.
    const {browser, page, errors} = await open("cara");
    try {
      await browserExpect(badge(page)).toHaveText("Dashboard");
      await browserExpect(badge(page)).toHaveAttribute("aria-label", "Co-pilot context: Dashboard");
      // When she moves to the graph.
      await navigateTo(page, "/graph");
      // Then the badge still names the dashboard just after, and the graph within a second.
      expect(await badge(page).textContent()).toBe("Dashboard");
      await browserExpect(badge(page)).toHaveText("Graph", {timeout: 1000});
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows Updating every 5 s when the stream fails and polls the feed", async () => {
    // Given cara signed in while the change stream answers 503.
    const {browser, page, errors, log} = await open("cara");
    try {
      // Then the header reports polling and the feed is polled from the head cursor.
      await browserExpect(page.getByRole("status").filter({hasText: "Updating every 5 s"})).toBeVisible({timeout: 10000});
      await browserExpect.poll(() => log.paths.includes("/api/changes?after=c%3A1&limit=100")
        || log.paths.includes("/api/changes?after=c:1&limit=100"), {timeout: 10000}).toBe(true);
      expect(log.paths).toContain("/api/changes");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("keeps the user signed in when the window dips below desktop size and comes back", async () => {
    // Given cara signed in at 1280 × 800.
    const {browser, page, errors} = await open("cara");
    try {
      await browserExpect(nav(page)).toBeVisible();
      // When the window narrows to 1279 × 800.
      await page.setViewportSize({width: 1279, height: 800});
      // Then only the desktop notice shows.
      await browserExpect(page.getByText(notice, {exact: true})).toBeVisible();
      await browserExpect(nav(page)).toHaveCount(0);
      // When it widens back to 1280 × 800.
      await page.setViewportSize({width: 1280, height: 800});
      // Then the shell is back without asking cara to sign in again.
      await browserExpect(nav(page)).toBeVisible();
      await browserExpect(page.getByRole("heading", {name: "Sign in to Ontograph"})).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it.each(["0x20", "1e1", "30%"])("reads a stored pane size of %s, which is not a decimal number, as 30%%", async stored => {
    // Given a stored pane size that is not a plain decimal number.
    const {browser, page, errors} = await open(null);
    try {
      await page.evaluate(value => localStorage.setItem("ontograph:pane:size", value), stored);
      // When the page reloads and cara signs in.
      await reloadAndSignIn(page, "cara");
      // Then the pane opens at the 30% default.
      await browserExpect(page.locator("#copilot-pane")).toBeVisible();
      await browserExpect.poll(async () => Math.abs(await paneWidth(page) - 384)).toBeLessThanOrEqual(2);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it.each(["-5", "-0"])("clamps a stored negative pane size of %s to the 25%% minimum", async stored => {
    // Given a stored pane size below the minimum.
    const {browser, page, errors} = await open(null);
    try {
      await page.evaluate(value => localStorage.setItem("ontograph:pane:size", value), stored);
      // When the page reloads and cara signs in.
      await reloadAndSignIn(page, "cara");
      // Then the pane opens at the 25% minimum.
      await browserExpect(page.locator("#copilot-pane")).toBeVisible();
      await browserExpect.poll(async () => Math.abs(await paneWidth(page) - 320)).toBeLessThanOrEqual(2);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("moves keyboard focus between the pane and the rail when the pane closes and opens", async () => {
    // Given cara signed in with the pane open.
    const {browser, page, errors} = await open("cara");
    try {
      const collapse = page.getByRole("button", {name: "Collapse co-pilot"});
      const reopen = rail(page).getByRole("button", {name: "Open co-pilot"});
      // When the pane's collapse button is pressed from the keyboard.
      await collapse.focus();
      await page.keyboard.press("Enter");
      // Then the pane closes and focus moves to the rail's open button, not to the page body.
      await browserExpect(page.locator("#copilot-pane")).toBeHidden();
      await browserExpect(reopen).toBeFocused();
      // When that button is pressed from the keyboard.
      await page.keyboard.press("Enter");
      // Then the pane opens and focus moves to its collapse button.
      await browserExpect(page.locator("#copilot-pane")).toBeVisible();
      await browserExpect(collapse).toBeFocused();
      // When Control+J closes the pane while focus is inside it.
      await page.keyboard.press("Control+j");
      // Then focus moves to the rail's open button again.
      await browserExpect(page.locator("#copilot-pane")).toBeHidden();
      await browserExpect(reopen).toBeFocused();
      // When Control+J opens the pane while focus is on the header toggle.
      const toggle = page.getByRole("button", {name: "Toggle co-pilot"});
      await toggle.focus();
      await page.keyboard.press("Control+j");
      // Then focus stays where it was, on the header toggle.
      await browserExpect(page.locator("#copilot-pane")).toBeVisible();
      await browserExpect(toggle).toBeFocused();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows only the desktop notice at 1279 × 800 and sends no API request", async () => {
    // Given the full app opened at 1279 × 800.
    const {browser, page, requests, errors} = await open(null, {width: 1279, height: 800});
    try {
      // Then the notice is the whole page and nothing asked the API.
      await browserExpect(page.getByText(notice, {exact: true})).toBeVisible();
      await settle(page, 300);
      expect(await page.locator("#root").innerText()).toBe(notice);
      expect([...requests].sort()).toEqual([`${origin}/`, `${origin}/test.css`, `${origin}/test.js`]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

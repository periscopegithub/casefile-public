import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import type {Bundle} from "../test/browserBuild";
import {analyticalAnswer, completedTurn, composer, conversation, copilotBundle, feedArticles, openCoPilot} from "./copilotTestSupport";

let code: Bundle;
beforeAll(async () => { code = await copilotBundle(); }, 120000);

const conversations = [{conversation: conversation("c1", "Tan and Somchai", new Date(Date.now() - 60000).toISOString()),
  last_sequence: 1, turns: [completedTurn({id: "t1", sequence: 1, question: "What links these two?", analytical: analyticalAnswer()})]}];
const mentionHits = {json: {items: [{id: "p01", type_id: "person", name: "Tan Wei Ming"}]}};

async function mount() {
  const opened = await openCoPilot(code, "cara", "/", {conversations, sourceLabels: {E1: "SPF"},
    overrides: path => path === "/api/entities/search" ? mentionHits : undefined});
  const {pane} = opened;
  await browserExpect(feedArticles(opened.page)).toHaveCount(1);
  await opened.page.evaluate(() => {
    const seen: boolean[] = [];
    Object.assign(window, {escapesSeen: seen});
    document.addEventListener("keydown", event => { if (event.key === "Escape") seen.push(event.defaultPrevented); });
  });
  return {...opened,
    marker: feedArticles(opened.page).getByRole("button", {name: /^Reference 1 /}).first(),
    menu: pane.getByRole("listbox", {name: "Attach entities", exact: true}),
    preview: opened.page.getByRole("tooltip"),
    overlay: pane.locator("#copilot-conversations"),
    source: pane.locator('aside[aria-label="Source pane"]'),
    trigger: pane.getByRole("button", {name: "Conversations", exact: true}),
    question: composer(opened.page)};
}

const escapesSeen = (page: Page) => page.evaluate(() => (window as unknown as {escapesSeen: boolean[]}).escapesSeen);

describe.sequential("co-pilot keyboard layers", () => {
  it("exposes the requested sidebar id for the trigger's aria-controls", async () => {
    // Given cara's co-pilot pane.
    const {browser, trigger, overlay, errors} = await mount();
    try {
      // When she opens the Conversations overlay.
      await browserExpect(trigger).toHaveAttribute("aria-controls", "copilot-conversations");
      await trigger.click();
      // Then the overlay carries the id the button controls.
      await browserExpect(overlay).toBeVisible();
      await browserExpect(trigger).toHaveAttribute("aria-expanded", "true");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("wraps Tab within the open sidebar and restores focus after Escape", async () => {
    // Given the Conversations overlay opened from its header button.
    const {browser, page, pane, trigger, overlay, errors} = await mount();
    try {
      await trigger.click();
      const search = overlay.getByLabel("Search conversations");
      await browserExpect(search).toBeFocused();
      const first = overlay.getByRole("button", {name: "Close conversations", exact: true});
      const last = overlay.getByRole("button", {name: "Open conversation Tan and Somchai", exact: true});
      // When she tabs backwards from the first control and forwards from the last.
      await first.focus();
      await page.keyboard.press("Shift+Tab");
      // Then focus wraps inside the overlay.
      await browserExpect(last).toBeFocused();
      await page.keyboard.press("Tab");
      await browserExpect(first).toBeFocused();
      await page.keyboard.press("Tab");
      await browserExpect(search).toBeFocused();
      // When she presses Escape.
      await page.keyboard.press("Escape");
      // Then the overlay closes, the pane stays and focus returns to the button that opened it.
      await browserExpect(overlay).toHaveCount(0);
      await browserExpect(pane).toBeVisible();
      await browserExpect(trigger).toBeFocused();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("closes menu, preview, sidebar, then source, and lets the next Escape bubble with the pane open", async () => {
    // Given the source pane opened from a citation, then the Conversations overlay over it,
    // then a citation preview, then the @ menu.
    const {browser, page, pane, marker, menu, preview, overlay, source, trigger, question, errors} = await mount();
    try {
      await marker.click();
      await browserExpect(source).toBeVisible();
      await trigger.click();
      await browserExpect(overlay).toBeVisible();
      await browserExpect(source).toHaveCount(0);
      await page.mouse.move(10, 400);
      await marker.dispatchEvent("mouseover");
      await browserExpect(preview).toBeVisible();
      await question.fill("Who is @tan");
      await browserExpect(menu.getByRole("option")).toHaveCount(1);
      // When she presses Escape four times.
      await question.press("Escape");
      // Then each Escape closes only the newest open layer.
      await browserExpect(menu).toHaveCount(0);
      await browserExpect(preview).toBeVisible();
      await browserExpect(overlay).toBeVisible();
      await question.press("Escape");
      await browserExpect(preview).toHaveCount(0);
      await browserExpect(overlay).toBeVisible();
      await question.press("Escape");
      await browserExpect(overlay).toHaveCount(0);
      await browserExpect(source).toBeVisible();
      await question.press("Escape");
      await browserExpect(source).toHaveCount(0);
      // And none of them reached the page.
      expect(await escapesSeen(page)).toEqual([]);
      await browserExpect(question).toHaveValue("Who is @tan");
      // When she presses Escape once more with no layer open.
      await question.press("Escape");
      // Then the event bubbles to the document unhandled and the pane stays open.
      await browserExpect.poll(() => escapesSeen(page)).toEqual([false]);
      await browserExpect(pane).toBeVisible();
      await browserExpect(question).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("closes the newest layer first whatever its kind", async () => {
    // Given the @ menu, then the source pane, then the Conversations overlay.
    const {browser, page, pane, marker, menu, overlay, source, trigger, question, errors} = await mount();
    try {
      await question.fill("Who is @tan");
      await browserExpect(menu.getByRole("option")).toHaveCount(1);
      await marker.click();
      await browserExpect(source).toBeVisible();
      await trigger.click();
      await browserExpect(overlay).toBeVisible();
      // When she presses Escape three times.
      await question.press("Escape");
      // Then the overlay, the source pane and the menu close in that order.
      await browserExpect(overlay).toHaveCount(0);
      await browserExpect(source).toBeVisible();
      await browserExpect(menu).toBeVisible();
      await question.press("Escape");
      await browserExpect(source).toHaveCount(0);
      await browserExpect(menu).toBeVisible();
      await question.press("Escape");
      await browserExpect(menu).toHaveCount(0);
      expect(await escapesSeen(page)).toEqual([]);
      // And the next Escape reaches the page while the pane stays open.
      await question.press("Escape");
      await browserExpect.poll(() => escapesSeen(page)).toEqual([false]);
      await browserExpect(pane).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("drops a layer closed by mouse and puts a reopened layer on top", async () => {
    // Given the source pane, then the @ menu, then the Conversations overlay.
    const {browser, page, pane, marker, menu, overlay, source, trigger, question, errors} = await mount();
    try {
      await marker.click();
      await browserExpect(source).toBeVisible();
      await question.fill("Who is @tan");
      await browserExpect(menu.getByRole("option")).toHaveCount(1);
      await trigger.click();
      await browserExpect(overlay).toBeVisible();
      // When she closes the overlay and the source pane with the mouse, then reopens the sources.
      await overlay.getByRole("button", {name: "Close conversations", exact: true}).click();
      await browserExpect(overlay).toHaveCount(0);
      await source.getByRole("button", {name: "Hide sources", exact: true}).click();
      await browserExpect(source).toHaveCount(0);
      await pane.getByRole("button", {name: "Open source tabs", exact: true}).click();
      await browserExpect(source).toBeVisible();
      // Then Escape closes the reopened source pane before the older menu.
      await question.press("Escape");
      await browserExpect(source).toHaveCount(0);
      await browserExpect(menu).toBeVisible();
      await question.press("Escape");
      await browserExpect(menu).toHaveCount(0);
      expect(await escapesSeen(page)).toEqual([]);
      await question.press("Escape");
      await browserExpect.poll(() => escapesSeen(page)).toEqual([false]);
      await browserExpect(pane).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("closes the Organisation AI status popover from its portal with Escape", async () => {
    // Given the @ menu, then the Organisation AI status popover, which renders outside the pane.
    const {browser, page, menu, question, errors} = await mount();
    try {
      await question.fill("Who is @tan");
      await browserExpect(menu.getByRole("option")).toHaveCount(1);
      const pill = page.locator("#copilot-pane").getByRole("button", {name: /^Organisation AI · /});
      await pill.click();
      const popover = page.getByRole("dialog", {name: "Organisation AI status", exact: true});
      await browserExpect(popover).toBeFocused();
      // When she presses Escape inside the popover.
      await page.keyboard.press("Escape");
      // Then only the popover closes and focus returns to its pill.
      await browserExpect(popover).toHaveCount(0);
      await browserExpect(pill).toBeFocused();
      await browserExpect(menu).toBeVisible();
      expect(await escapesSeen(page)).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it.each([
    {target: "Ask the co-pilot", native: {isComposing: true}},
    {target: "Ask the co-pilot", native: {keyCode: 229}},
    {target: "Search conversations", native: {isComposing: true}},
    {target: "Search conversations", native: {keyCode: 229}},
  ])("ignores composing Escape at $target with $native", async ({target, native}) => {
    // Given the @ menu open in the composer, or the Conversations overlay open.
    const {browser, page, pane, menu, overlay, trigger, question, errors} = await mount();
    try {
      if (target === "Search conversations") {
        await trigger.click();
        await browserExpect(overlay).toBeVisible();
      } else {
        await question.fill("Who is @tan");
        await browserExpect(menu.getByRole("option")).toHaveCount(1);
      }
      // When an input method sends Escape while composing.
      await pane.getByLabel(target, {exact: true}).dispatchEvent("keydown", {key: "Escape", bubbles: true, ...native});
      // Then the open layer and the pane stay.
      if (target === "Search conversations") await browserExpect(overlay).toBeVisible();
      else await browserExpect(menu).toBeVisible();
      await browserExpect(pane).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("lets Escape outside the pane bubble without closing the overlay or the pane", async () => {
    // Given the Conversations overlay open.
    const {browser, page, pane, overlay, trigger, errors} = await mount();
    try {
      await trigger.click();
      await browserExpect(overlay).toBeVisible();
      await browserExpect(overlay.getByLabel("Search conversations")).toBeFocused();
      // When she presses Escape on the screen beside the pane.
      await page.getByRole("navigation", {name: "Main navigation"}).getByRole("link").first().focus();
      await page.keyboard.press("Escape");
      // Then the page receives it unhandled and the overlay and the pane stay open.
      await browserExpect.poll(() => escapesSeen(page)).toEqual([false]);
      await browserExpect(overlay).toBeVisible();
      await browserExpect(pane).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);
});

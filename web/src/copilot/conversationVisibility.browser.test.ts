import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {signIn, tokens} from "../shell/shellTestSupport";
import {openPage} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";
import {composer, conversation, copilotApi, copilotBundle, pane} from "./copilotTestSupport";

let code: Bundle;
beforeAll(async () => { code = await copilotBundle(); }, 120000);

const conversations = ["c1", "c2"].map((id, index) => ({
  conversation: conversation(id, `Private ${id}`, new Date(Date.now() - (index + 1) * 60000).toISOString()),
  turns: [], last_sequence: 0,
}));

const conversationRead = (path: string) => path.startsWith("/api/conversations");

async function open(condition: "closed" | "hidden" | "open") {
  const api = copilotApi({conversations});
  const opened = await openPage(code, api.reply, {width: 1280, height: 800, colorScheme: "dark"});
  const {page} = opened;
  if (condition === "closed") await page.evaluate(() => localStorage.setItem("ontograph:pane:open", "0"));
  if (condition === "hidden") await setHidden(page, true);
  return {...opened, api};
}

async function setHidden(page: Page, hidden: boolean) {
  await page.evaluate(value => {
    Object.defineProperty(document, "hidden", {configurable: true, value});
    document.dispatchEvent(new Event("visibilitychange"));
  }, hidden);
}

describe("private conversation visibility", () => {
  it.each(["closed", "hidden"] as const)("does not fetch conversations when initially %s", async condition => {
    // Given cara's co-pilot pane starts collapsed, or her page starts in the background.
    const {browser, page, api, errors} = await open(condition);
    try {
      await page.clock.install();
      // When she signs in and nine seconds pass.
      await signIn(page, tokens.cara);
      await browserExpect(page.getByRole("navigation", {name: "Main navigation"})).toBeVisible();
      if (condition === "closed") await browserExpect(pane(page)).toBeHidden();
      await page.clock.runFor(9000);
      await page.waitForLoadState("networkidle");
      // Then no conversation is listed or read.
      expect(api.log.paths.filter(conversationRead)).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it.each(["closed", "hidden"] as const)("pauses while %s and resumes the same conversation and draft", async condition => {
    // Given cara has opened her second conversation and typed an unsent question.
    const {browser, page, api, errors} = await open("open");
    try {
      await signIn(page, tokens.cara);
      const copilot = pane(page);
      await browserExpect(copilot.getByRole("heading", {level: 3, name: "Private c1", exact: true})).toBeVisible();
      await copilot.getByRole("button", {name: "Conversations", exact: true}).click();
      await copilot.getByRole("button", {name: "Open conversation Private c2", exact: true}).click();
      await browserExpect(copilot.getByRole("heading", {level: 3, name: "Private c2", exact: true})).toBeVisible();
      const draft = composer(page);
      await draft.fill("Keep this unsent question");
      const reads = () => api.log.paths.filter(conversationRead);
      const beforePoll = reads().length;
      await browserExpect.poll(() => reads().length, {timeout: 8000}).toBeGreaterThan(beforePoll);
      await page.waitForLoadState("networkidle");

      // When she collapses the pane, or the page goes to the background.
      if (condition === "closed") await copilot.getByRole("button", {name: "Collapse co-pilot", exact: true}).click();
      else await setHidden(page, true);
      if (condition === "closed") await browserExpect(draft).toBeHidden();
      // Then the conversation is not read for longer than two polling periods.
      const paused = reads().length;
      await expect(page.waitForRequest(request => conversationRead(new URL(request.url()).pathname),
        {timeout: 6500})).rejects.toThrow(/Timeout/);
      expect(reads().length).toBe(paused);

      // When she reopens the pane, or the page comes back.
      if (condition === "closed") await page.getByRole("button", {name: "Open co-pilot", exact: true}).click();
      else await setHidden(page, false);
      // Then the same conversation and draft are back and polling resumes on it alone.
      await browserExpect(copilot.getByRole("heading", {level: 3, name: "Private c2", exact: true})).toBeVisible();
      await browserExpect(draft).toHaveValue("Keep this unsent question");
      await browserExpect.poll(() => reads().length).toBeGreaterThan(paused);
      await browserExpect.poll(() => reads().slice(paused).filter(path => path === "/api/conversations/c2").length,
        {timeout: 8000}).toBeGreaterThanOrEqual(3);
      expect(reads().slice(paused).some(path => path === "/api/conversations/c1")).toBe(false);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);
});

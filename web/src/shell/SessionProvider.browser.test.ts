import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, openPage} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";
import {appEntry, localConfig, sessions, settle, shellApi, signIn, tokens} from "./shellTestSupport";

const ACCOUNT_NOT_SET_UP = "Your account isn't set up in Ontograph. Ask a system admin.";
const NO_TEAM = "Ask a system admin to assign you to a Team.";
const teamRequest = /^\/api\/(presentation|changes|entities\/search)/;

let code: Bundle;
beforeAll(async () => { code = await bundle(appEntry); }, 60000);

const signInHeading = (page: Page) => page.getByRole("heading", {level: 1, name: "Sign in to Ontograph"});
const nav = (page: Page) => page.getByRole("navigation", {name: "Main navigation"});
// The open palette is modal, so the shell behind it is hidden from role queries while it stays mounted.
const shellNav = (page: Page) => page.locator('nav[aria-label="Main navigation"]');

describe("the session provider", () => {
  it("reads the config, then the session with the bearer token, after a development sign-in", async () => {
    // Given the app opened and showing the sign-in page.
    const {reply, log} = shellApi();
    const {browser, page, errors} = await openPage(code, reply);
    try {
      await browserExpect(signInHeading(page)).toBeVisible();
      await settle(page, 300);
      // Then only the public config was read before signing in.
      expect(log.paths).toEqual(["/api/config"]);
      // When cara signs in with her development token.
      await signIn(page, tokens.cara);
      // Then the session was read with her bearer token right after the config.
      await browserExpect(nav(page)).toBeVisible();
      expect(log.paths.slice(0, 2)).toEqual(["/api/config", "/api/session"]);
      expect(log.sessions).toEqual([tokens.cara]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("returns to sign-in with the server's sentence after a 401", async () => {
    // Given the app opened.
    const {reply} = shellApi();
    const {browser, page, errors} = await openPage(code, reply);
    try {
      // When someone signs in with an unknown token.
      await signIn(page, "synthetic-wrong-token-000000000000000000");
      // Then the sign-in page shows the server's sentence and no shell.
      await browserExpect(page.getByRole("alert")).toHaveText("Invalid development token");
      await browserExpect(signInHeading(page)).toBeVisible();
      await browserExpect(nav(page)).toHaveCount(0);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the full-page account notice for an unknown or inactive identity", async () => {
    // Given a session read that refuses the identity.
    const {reply, log} = shellApi({session: () => ({status: 403, json: {detail: ACCOUNT_NOT_SET_UP}})});
    const {browser, page, errors} = await openPage(code, reply);
    try {
      // When that identity signs in.
      await signIn(page, tokens.cara);
      // Then a full-page notice says so, with no shell.
      await browserExpect(page.getByRole("alert")).toHaveText(ACCOUNT_NOT_SET_UP);
      await browserExpect(nav(page)).toHaveCount(0);
      await settle(page, 300);
      expect([...new Set(log.paths)].sort()).toEqual(["/api/config", "/api/session"]);
      // When they sign out.
      await page.getByRole("button", {name: "Sign out"}).click();
      // Then the sign-in page is back.
      await browserExpect(signInHeading(page)).toBeVisible();
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows the full-page Team notice to an active user without a Team", async () => {
    // Given the app opened.
    const {reply, log} = shellApi();
    const {browser, page, errors} = await openPage(code, reply);
    try {
      // When nat, active but without a Team and not an admin, signs in.
      await signIn(page, tokens.nat);
      // Then a full-page notice asks for a Team and no Team request goes out.
      await browserExpect(page.getByRole("alert")).toHaveText(NO_TEAM);
      await browserExpect(nav(page)).toHaveCount(0);
      await browserExpect(page.getByRole("button", {name: "Sign out"})).toBeVisible();
      await settle(page, 500);
      expect(log.paths.filter(path => teamRequest.test(path))).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("re-reads the session after a later D6 refusal and shows the notice", async () => {
    // Given cara signed in, while later session reads and searches can be switched.
    let removed = false, refusal = "System admins only.";
    const {reply, log} = shellApi({
      session: token => token === tokens.cara ? {json: removed ? sessions.nat : sessions.cara} : undefined,
      overrides: (path): Reply | undefined => path === "/api/entities/search"
        ? {status: 403, json: {detail: refusal}} : undefined,
    });
    const {browser, page, errors} = await openPage(code, reply);
    const palette = page.getByRole("dialog", {name: "Search Ontograph"});
    try {
      await signIn(page, tokens.cara);
      await browserExpect(nav(page)).toBeVisible();
      // When a search is refused with a sentence that is not a D6 sentence.
      await page.keyboard.press("Control+k");
      await palette.getByRole("combobox").fill("tan");
      // Then the palette shows it and the session is not read again.
      await browserExpect(palette.getByRole("alert")).toHaveText("System admins only.");
      await settle(page, 300);
      expect(log.sessions).toEqual([tokens.cara]);
      await browserExpect(shellNav(page)).toHaveCount(1);
      await browserExpect(page.getByText(NO_TEAM)).toHaveCount(0);
      // When cara's Team is removed and the next search is refused with the Team sentence.
      removed = true; refusal = NO_TEAM;
      await page.keyboard.press("Escape");
      await browserExpect(palette).toHaveCount(0);
      await page.keyboard.press("Control+k");
      await palette.getByRole("combobox").fill("tan");
      // Then the session is read again with the same token and the full-page Team notice replaces the shell.
      await browserExpect(page.getByRole("alert").filter({hasText: NO_TEAM})).toBeVisible();
      await browserExpect(shellNav(page)).toHaveCount(0);
      expect(log.sessions).toEqual([tokens.cara, tokens.cara]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("blocks a release mismatch before any authenticated request", async () => {
    // Given a pre-production config whose release differs from this page's.
    const {reply, log} = shellApi({config: {...localConfig, deployment_profile: "preproduction", release_id: "b".repeat(64)}});
    const {browser, page, errors} = await openPage(code, reply);
    try {
      // Then the maintenance notice shows instead of sign-in.
      await browserExpect(page.getByRole("heading", {name: "Maintenance · version mismatch"})).toBeVisible();
      await browserExpect(page.getByRole("alert")).toContainText(
        "This page and the server belong to different releases. Changes and AI are unavailable.");
      await browserExpect(page.getByRole("button", {name: "Reload page"})).toBeVisible();
      await browserExpect(page.getByLabel("Development token")).toHaveCount(0);
      await browserExpect(page.getByLabel("Password")).toHaveCount(0);
      // And nothing but the public config was requested.
      await settle(page, 300);
      expect(log.paths).toEqual(["/api/config"]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

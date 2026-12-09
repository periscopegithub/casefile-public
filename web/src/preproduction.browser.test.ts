import { chromium, expect as browserExpect } from "@playwright/test";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { build } from "vite";
import { beforeAll, describe, expect, it } from "vitest";
import { createTestScreenshots } from "../scripts/assistant-test-screenshots.mjs";

let script = "";
let styles = "";
let evidence = "";
const releaseId = "a".repeat(64);
beforeAll(async () => {
  // Kept after the run: the test prints where its screenshots are.
  evidence = (await createTestScreenshots("casefile-preproduction-ui-")).directory;
  const result = await build({ configFile: false, envDir: false, logLevel: "error", plugins: [react(), tailwindcss()],
    define: { "import.meta.env.VITE_CASEFILE_RELEASE_ID": JSON.stringify(releaseId) },
    build: { write: false, minify: false, assetsInlineLimit: () => true,
      rollupOptions: { input: "src/main.tsx", output: { inlineDynamicImports: true } } } });
  if (!("output" in result)) throw new TypeError("Expected an in-memory browser bundle");
  for (const item of result.output) {
    if (item.type === "chunk") script += item.code;
    else if (item.fileName.endsWith(".css")) styles += String(item.source);
  }
}, 120000);

describe("pre-production browser seams with synthetic HTTP responses", () => {
  it.each(["preproduction", "preproduction_console"] as const)("signs in and drives %s without live services", async profile => {
    const browser = await chromium.launch({ headless: true });
    const origin = profile === "preproduction" ? "https://casefile.test" : "http://127.0.0.1:8020";
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    let page = await context.newPage();
    const errors: string[] = [];
    const requests: { readonly url: string; readonly method: string; readonly body: unknown }[] = [];
    let outcome = "queued";
    let ready = false;
    page.on("pageerror", error => errors.push(error.message));
    await context.route("**/*", async route => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin === origin && url.pathname === "/") return route.fulfill({ contentType: "text/html",
        body: '<!doctype html><html class="dark" lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/test.css"></head><body><div id="root"></div><script type="module" src="/test.js"></script></body></html>' });
      if (url.origin === origin && url.pathname === "/test.js") return route.fulfill({ contentType: "text/javascript", body: script });
      if (url.origin === origin && url.pathname === "/test.css") return route.fulfill({ contentType: "text/css", body: styles });
      requests.push({ url: url.href, method: request.method(), body: request.postDataJSON() });
      if (url.origin === origin && request.method() === "POST") expect(request.headers()["x-casefile-release"]).toBe(releaseId);
      let body: unknown;
      if (url.origin === "https://auth.test" && url.pathname === "/auth/v1/token") body = {
        access_token: "synthetic-browser-token", token_type: "bearer", expires_in: 3600, refresh_token: "synthetic-refresh",
        user: { id: "admin", aud: "authenticated", email: "admin@example.test" } };
      else if (url.origin !== origin) { errors.push(`Unexpected external request: ${url.origin}`); return route.abort(); }
      else switch (url.pathname) {
        case "/api/config": body = { auth_mode: "supabase", supabase_url: "https://auth.test", supabase_publishable_key: "public-test-key",
          ai_available: false, deployment_profile: profile, connection_console_url: "http://127.0.0.1:8020/", release_id: releaseId }; break;
        case "/api/session": body = { user: { staff_id: "admin", display_name: "Admin", is_admin: false },
          team: { id: "T0001", label: "Head office Global Global (T0001)", function: "read_approve" }, ai_admin: true }; break;
        case "/api/presentation": body = { object_types: {}, link_types: {} }; break;
        case "/api/dashboard/kpis": body = { types: [], links: 0, awaiting_my_approval: 0 }; break;
        case "/api/conversations": body = []; break;
        case "/api/assistant/suggestions": body = { items: [] }; break;
        case "/api/changes": body = { entries: [], cursor: "c:1", more: false }; break;
        case "/api/changes/stream": return route.fulfill({ status: 503, contentType: "application/json",
          body: JSON.stringify({ detail: "The change stream is unavailable" }) });
        case "/api/personal-ai/status": body = { enabled: true, connected: true, ready, model: "model-a", generation: "g1", error: null,
          effort: "high", supported_efforts: ["model_default", "high"], tested_effort: ready ? "high" : null, time_budget_seconds: 300,
          capability_registry_version: "v1", can_manage: true, connection_mode: profile === "preproduction" ? "mac_console" : "local",
          connection_console_url: "http://127.0.0.1:8020/", asynchronous_tests: true, queued: 0, running: 0 }; break;
        case "/api/personal-ai/models": body = [{ slug: "model-a", display_name: "Model A", supported_efforts: ["model_default", "high"] }]; break;
        case "/api/personal-ai/admin/events": body = []; break;
        case "/api/personal-ai/admin/usage": body = { today: [], last_7_days: [] }; break;
        case "/api/personal-ai/plugins": body = {profile: "default", description: "", prompt_version: "personal-analyst-v13",
          modes: [], tools: [], plugins: [], disabled: []}; break;
        case "/api/personal-ai/tests": outcome = "queued"; body = { id: "operation", status: outcome, error: null }; break;
        case "/api/personal-ai/tests/operation": ready = outcome === "completed"; body = { id: "operation", status: outcome, error: null }; break;
        case "/api/personal-ai/tests/operation/cancel": outcome = "cancelled"; body = { id: "operation", status: outcome, error: null }; break;
        default: errors.push(`Unexpected route: ${url.pathname}`); return route.abort();
      }
      return route.fulfill({ contentType: "application/json", body: JSON.stringify(body) });
    });
    const openOrganisationAI = async () => {
      await page.getByLabel("Email").fill("admin@example.test");
      await page.getByLabel("Password").fill("synthetic-password");
      await page.getByRole("button", { name: "Sign in", exact: true }).click();
      if (profile === "preproduction") {
        await browserExpect(page.getByRole("navigation", { name: "Main navigation" })).toBeVisible();
        await browserExpect(page.getByRole("note")).toHaveText("Pre-production · Synthetic data · Mac-backed");
        await page.getByRole("link", { name: "Organisation AI" }).click();
      }
      await browserExpect(page.getByRole("heading", { name: "Organisation AI", exact: true })).toBeVisible();
    };
    const atDesktopWidth = async (name: string) => {
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.screenshot({ path: `${evidence}/${name}-1280.png`, fullPage: true });
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    };
    try {
      // Given the signed-out page of a pre-production profile.
      await page.goto(origin);
      await browserExpect(page.getByRole("note")).toHaveText("Pre-production · Synthetic data · Mac-backed");
      // When the AI admin signs in and opens Organisation AI.
      await openOrganisationAI();
      await browserExpect(page.getByRole("combobox", { name: /^Model/ })).toHaveValue("model-a");
      await browserExpect(page.getByLabel("Thinking effort")).toHaveValue("high");
      if (profile === "preproduction") {
        await browserExpect(page.getByRole("link", { name: "Connect on this Mac (opens the local console)" })).toHaveAttribute("href", "http://127.0.0.1:8020/");
        await browserExpect(page.getByRole("button", { name: "Reconnect", exact: true })).toHaveCount(0);
      } else {
        await browserExpect(page.getByRole("button", { name: "Reconnect", exact: true })).toBeVisible();
        // Then the console has no shell, no co-pilot pane and no Team requests.
        await browserExpect(page.getByRole("heading", { name: "Ontograph · AI connection console" })).toBeVisible();
        await browserExpect(page.getByRole("navigation", { name: "Main navigation" })).toHaveCount(0);
        await browserExpect(page.locator("#copilot-pane")).toHaveCount(0);
        expect(requests.some(request => /^\/api\/(presentation|changes|cases)/.test(new URL(request.url).pathname))).toBe(false);
      }
      await atDesktopWidth(profile);
      const test = page.getByRole("button", { name: "Test", exact: true });
      await test.click(); await browserExpect(test).toBeDisabled();
      await browserExpect(page.getByRole("button", { name: "Cancel test" })).toBeVisible();
      const saved = await page.evaluate(() => Object.entries(localStorage));
      expect(saved).toEqual([[expect.stringContaining("admin:g1"), "operation"]]);
      await page.close(); page = await context.newPage();
      page.on("pageerror", error => errors.push(error.message));
      // When a new page signs in again, the running test survives.
      await page.goto(origin);
      await openOrganisationAI();
      await browserExpect(page.getByRole("button", { name: "Cancel test" })).toBeVisible();
      expect(requests.filter(request => request.method === "POST" && new URL(request.url).pathname === "/api/personal-ai/tests")).toHaveLength(1);
      outcome = "running";
      await page.getByRole("button", { name: "Refresh status" }).click();
      await browserExpect(page.getByRole("status").filter({ hasText: "Connection test running" })).toBeVisible();
      await atDesktopWidth(`${profile}-active`);
      await page.getByRole("button", { name: "Cancel test" }).click();
      await browserExpect(page.getByRole("status").filter({ hasText: "Connection test cancelled." })).toBeVisible();
      await page.getByRole("button", { name: "Test", exact: true }).click(); outcome = "completed";
      await page.getByRole("button", { name: "Refresh status" }).click();
      await browserExpect(page.getByRole("status").filter({ hasText: "Connection test completed." })).toBeVisible();
      await browserExpect(page.getByRole("status").filter({ hasText: "Ready ·" })).toBeVisible();
      expect(await page.evaluate(() => Object.entries(localStorage))).toEqual([]);
      await atDesktopWidth(`${profile}-completed`);
      const writes = requests.filter(request => request.method === "POST" && new URL(request.url).origin === origin && new URL(request.url).pathname !== "/api/assistant/suggestions");
      expect(writes.map(request => new URL(request.url).pathname)).toEqual([
        "/api/personal-ai/tests", "/api/personal-ai/tests/operation/cancel", "/api/personal-ai/tests",
      ]);
      expect(writes[0]?.body).toEqual({ expected_generation: "g1", idempotency_key: expect.any(String) });
      expect(errors).toEqual([]);
      await page.getByRole("button", { name: "Test", exact: true }).click();
      await browserExpect(page.getByRole("button", { name: "Cancel test" })).toBeVisible();
      // When the admin signs out, nothing is left in storage.
      await page.getByRole("button", { name: /Sign out/i }).click();
      await browserExpect(page.getByLabel("Password")).toBeVisible();
      expect(await page.evaluate(() => Object.entries(localStorage))).toEqual([]);
      expect(await page.getByRole("button", { name: "Cancel test" }).count()).toBe(0);
      console.info(`Browser evidence: ${evidence}/${profile}-1280.png`);
    } finally { await browser.close(); }
  }, 60000);
  it.each(["preproduction", "preproduction_console"])("blocks mismatched %s before any authenticated or case/AI requests", async profile => {
    const browser = await chromium.launch({ headless: true });
    const page = await browser.newPage();
    const apiRequests: string[] = [];
    await page.route("**/*", async route => {
      const path = new URL(route.request().url()).pathname;
      if (path === "/") return route.fulfill({ contentType: "text/html", body: '<div id="root"></div><script type="module" src="/test.js"></script>' });
      if (path === "/test.js") return route.fulfill({ contentType: "text/javascript", body: script });
      apiRequests.push(path);
      return route.fulfill({ contentType: "application/json", body: JSON.stringify({ auth_mode: "supabase", supabase_url: "https://auth.test",
        supabase_publishable_key: "public-test-key", ai_available: false, deployment_profile: profile, release_id: "b".repeat(64) }) });
    });
    try {
      await page.goto("https://casefile.test");
      await browserExpect(page.getByRole("heading", { name: "Maintenance · version mismatch" })).toBeVisible();
      await browserExpect(page.getByRole("alert")).toContainText("Changes and AI are unavailable");
      await browserExpect(page.getByLabel("Password")).toHaveCount(0);
      expect(apiRequests.length).toBeGreaterThan(0);
      expect(new Set(apiRequests)).toEqual(new Set(["/api/config"]));
    } finally { await browser.close(); }
  });
});

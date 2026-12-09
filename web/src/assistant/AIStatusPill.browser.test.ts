import {chromium, expect as browserExpect} from "@playwright/test";
import type {Browser, Page} from "@playwright/test";
import {afterAll, beforeAll, describe, expect, it} from "vitest";
import type {PersonalStatus} from "../personalAI";
import {localConfig, sessions} from "../shell/shellTestSupport";
import {bundle, sourcePath} from "../test/browserBuild";

const ready: PersonalStatus = {enabled: true, connected: true, ready: true, model: "fixture-model", generation: "fixture", error: null,
  effort: "high", supported_efforts: ["high"], tested_effort: "high", time_budget_seconds: 300, capability_registry_version: "fixture",
  provider: "ChatGPT (Sign in with ChatGPT)", allowance_used: 3, allowance_limit: 20, can_manage: false};
const member = {config: localConfig, session: sessions.cara}, admin = {config: localConfig, session: sessions.localDeveloper};
// The dark theme's --border token, hsl(240 4% 18%).
const THEME_BORDER = "rgb(44, 44, 48)";
let browser: Browser, script = "", styles = "";
beforeAll(async () => {
  const code = await bundle(`import React,{useState}from'react';import{createRoot}from'react-dom/client';import{MemoryRouter}from'react-router';
        import{AssistantLayers}from'${sourcePath("assistant/AssistantLayers.tsx")}';import{AIStatusPill}from'${sourcePath("assistant/AIStatusPill.tsx")}';
        import{Deployment}from'${sourcePath("api/deployment.ts")}';import{SessionContext}from'${sourcePath("api/session.ts")}';
        import '${sourcePath("styles/app.css")}';
        const signedIn=location.search.includes('admin')?${JSON.stringify(admin)}:${JSON.stringify(member)};
        function App(){const[visible,setVisible]=useState(true),[token,setToken]=useState('member'),[status,setStatus]=useState(null),[panels,setPanels]=useState(0),[managed,setManaged]=useState(0);
          return React.createElement(SessionContext.Provider,{value:{...signedIn,token,signOut(){},refresh(){}}},
            React.createElement('button',{onClick:()=>setVisible(value=>!value)},'Toggle panel'),
            React.createElement('button',{onClick:()=>setToken('other-member')},'Switch identity'),
            React.createElement('button',null,'Outside control'),
            React.createElement('output',{'aria-label':'Reported readiness'},String(status?.ready??false)),
            React.createElement('output',{'aria-label':'Panel closes'},panels),React.createElement('output',{'aria-label':'Settings opens'},managed),
            React.createElement(AssistantLayers,{onClose:()=>setPanels(n=>n+1)},
              React.createElement('header',{style:{position:'fixed',top:16,right:16,width:368,overflow:'hidden'}},
                React.createElement(AIStatusPill,{visible,onStatus:setStatus,onManage:()=>setManaged(n=>n+1)}))));}
        createRoot(document.getElementById('root')).render(React.createElement(MemoryRouter,null,React.createElement(Deployment.Provider,{value:location.search.includes('blocked')?{deployment_profile:'preproduction'}:null},React.createElement(App))));`);
  script = code.script; styles = code.css;
  browser = await chromium.launch({headless: true});
}, 60000);
afterAll(async () => {await browser?.close();}, 60000);

async function capture(page: Page, name: string) {
  const directory: unknown = import.meta.env.P3_STATUS_CAPTURE_DIR;
  if (typeof directory === "string" && directory) await page.screenshot({path: `${directory}/${name}.png`});
}

async function mount(page: Page, status: PersonalStatus = ready, mode?: "blocked" | "error" | "admin") {
  page.setDefaultTimeout(2500);
  const requests: string[] = [], errors: string[] = [];
  const state = {status, fail: mode === "error"};
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", async route => {
    const request = route.request(), url = new URL(request.url());
    expect(url.origin).toBe("http://127.0.0.1:8077"); expect(request.method()).toBe("GET");
    if (url.pathname === "/") return route.fulfill({contentType: "text/html", body: '<link rel="stylesheet" href="/test-styles"><div id="root"></div><script type="module" src="/test.js"></script>'});
    if (url.pathname === "/test.js") return route.fulfill({contentType: "text/javascript", body: script});
    if (url.pathname === "/test-styles") return route.fulfill({contentType: "text/css", body: styles});
    expect(url.pathname).toBe("/api/personal-ai/status"); requests.push(request.headers().authorization ?? "");
    return state.fail ? route.fulfill({status: 503, json: {detail: "Status temporarily unavailable"}}) : route.fulfill({json: state.status});
  });
  await page.goto(`http://127.0.0.1:8077/${mode === "blocked" || mode === "admin" ? `?${mode}` : ""}`);
  return {requests, errors, state};
}

describe.sequential("P3 header AI status", () => {
  it("closes the old popover and replaces status when identity changes", async () => {
    const page = await browser.newPage();
    try {
      const {requests, state} = await mount(page);
      await page.getByRole("button", {name: "Organisation AI · Ready", exact: true}).click();
      state.status = {...ready, ready: false, model: "other-account-model"};
      await page.getByRole("button", {name: "Switch identity"}).dispatchEvent("click");
      await browserExpect(page.getByRole("dialog", {name: "Organisation AI status"})).toHaveCount(0);
      await browserExpect(page.getByRole("button", {name: "Organisation AI · Waiting for test", exact: true})).toBeVisible();
      await browserExpect(page.getByLabel("Reported readiness")).toHaveText("false");
      expect(requests).toEqual(["Bearer member", "Bearer other-member"]);
      await page.getByRole("button", {name: "Organisation AI · Waiting for test", exact: true}).click();
      await browserExpect(page.getByRole("dialog")).not.toContainText("fixture-model");
    } finally {await page.close();}
  });

  it.each([
    {label: "Off in this profile", status: {...ready, enabled: false, ready: false, disabled_by_profile: true}, message: "Organisation AI is turned off by this deployment’s assistant profile. Evidence search still works."},
    {label: "Unavailable", status: {...ready, enabled: false, ready: false}, message: "Organisation AI is not running. Ask your operator to start the API and worker with --personal-ai. Evidence search still works."},
    {label: "Paused", status: {...ready, ready: false, paused_reason: "subscription_sharing_usage_limit_exceeded"}, message: "Paused: provider usage limit reached; your AI administrator must test it again."},
    {label: "Reconnect required", status: {...ready, ready: false, error: "reconnect_required"}, message: "Reconnect required: your AI administrator must reconnect it."},
    {label: "Not set up", status: {...ready, connected: false, ready: false}, message: "Not set up: your AI administrator connects it for everyone; evidence search works now."},
    {label: "Waiting for test", status: {...ready, ready: false}, message: "Waiting for your AI administrator to test it; evidence search works now."},
  ])("preserves the $label explanation", async ({label, status, message}) => {
    const page = await browser.newPage();
    try {
      await mount(page, status);
      await page.getByRole("button", {name: `Organisation AI · ${label}`, exact: true}).click();
      const popover = page.getByRole("dialog", {name: "Organisation AI status"});
      await browserExpect(popover).toContainText(message);
      if (label === "Off in this profile") await browserExpect(popover).not.toContainText("--personal-ai");
      await browserExpect(page.getByLabel("Reported readiness")).toHaveText("false");
      await capture(page, label.toLowerCase().replaceAll(" ", "-"));
    } finally {await page.close();}
  });

  it("offers settings only to administrators and escapes provider/model text", async () => {
    const page = await browser.newPage();
    try {
      const {requests, errors} = await mount(page, {...ready, model: '<img src=x onerror="alert(1)">', allowance_used: 1, allowance_limit: null}, "admin");
      await page.getByRole("button", {name: "Organisation AI · Ready", exact: true}).click();
      const popover = page.getByRole("dialog", {name: "Organisation AI status"});
      await browserExpect(popover).toContainText('<img src=x onerror="alert(1)">');
      await browserExpect(popover.locator("img")).toHaveCount(0);
      await browserExpect(popover).toContainText("1 model request used today (no daily limit)");
      await capture(page, "admin-escaped-model");
      await popover.getByRole("link", {name: "Open Organisation AI settings"}).click();
      await browserExpect(page.getByLabel("Settings opens")).toHaveText("1");
      await browserExpect(popover).toHaveCount(0);
      expect(requests).toHaveLength(1); expect(errors).toEqual([]);
    } finally {await page.close();}
  });

  it("preserves the transport warning without making a status request when transport is blocked", async () => {
    const page = await browser.newPage();
    try {
      const {requests} = await mount(page, ready, "blocked");
      await page.getByRole("button", {name: "Organisation AI · Unavailable", exact: true}).click();
      await browserExpect(page.getByRole("dialog")).toContainText("Open Ontograph at the API’s http://127.0.0.1 address on this Mac. Organisation AI requires the frontend and API to use the same origin.");
      expect(requests).toEqual([]);
      await capture(page, "transport-blocked");
      await browserExpect(page.getByLabel("Reported readiness")).toHaveText("false");
    } finally {await page.close();}
  });

  it("reports a failed status read inline and never reports AI ready", async () => {
    const page = await browser.newPage();
    try {
      await mount(page, ready, "error");
      await page.getByRole("button", {name: "Organisation AI · Unavailable", exact: true}).click();
      await browserExpect(page.getByRole("dialog").getByRole("alert")).toHaveText("Status temporarily unavailable");
      await capture(page, "status-error");
      await browserExpect(page.getByLabel("Reported readiness")).toHaveText("false");
    } finally {await page.close();}
  }, 15000);

  it("anchors outside a clipped header and stays within the viewport when resized", async () => {
    const page = await browser.newPage({viewport: {width: 1280, height: 800}});
    try {
      await mount(page);
      await page.locator("header").evaluate(header => {header.style.top = "120px"; header.style.right = "400px";});
      const pill = page.getByRole("button", {name: "Organisation AI · Ready", exact: true});
      await pill.click();
      const popover = page.getByRole("dialog", {name: "Organisation AI status"});
      const anchor = await pill.boundingBox(), box = await popover.boundingBox();
      if (!anchor || !box) throw new Error("Missing status geometry");
      expect(box.y).toBeCloseTo(anchor.y + anchor.height + 8, 0);
      expect(box.x + box.width).toBeCloseTo(anchor.x + anchor.width, 0);
      await browserExpect(popover.getByRole("button", {name: "Close Organisation AI status"})).toBeVisible();
      await page.locator("header").evaluate(header => {header.style.top = "16px"; header.style.right = "16px";});
      // D2 desktop only: the resize keeps a desktop width and shortens the window.
      await page.setViewportSize({width: 1280, height: 360});
      await browserExpect.poll(async () => {
        const bounds = await popover.boundingBox();
        return bounds !== null && bounds.x >= 16 && bounds.x + bounds.width <= 1264 && bounds.y + bounds.height <= 344;
      }).toBe(true);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      await capture(page, "short-popover");
    } finally {await page.close();}
  }, 15000);

  it("preserves last known status while polling pauses and resumes with a fresh status", async () => {
    const page = await browser.newPage({viewport: {width: 1280, height: 800}});
    try {
      await page.clock.install();
      const {requests} = await mount(page);
      const reported = page.getByLabel("Reported readiness");
      await browserExpect(reported).toHaveText("true");
      await page.getByRole("button", {name: "Toggle panel"}).click();
      await browserExpect(reported).toHaveText("true", {timeout:1000});
      const hiddenCount = requests.length;
      await page.clock.runFor(20000); expect(requests).toHaveLength(hiddenCount);
      await page.getByRole("button", {name: "Toggle panel"}).click();
      await browserExpect(reported).toHaveText("true");
      // The readiness text is already true, so wait for the resume request itself.
      await browserExpect.poll(() => requests.length).toBeGreaterThan(hiddenCount);
      await page.evaluate(() => {Object.defineProperty(document, "hidden", {configurable: true, get: () => true}); document.dispatchEvent(new Event("visibilitychange"));});
      await browserExpect(reported).toHaveText("true", {timeout:1000});
      const backgroundCount = requests.length;
      await page.clock.runFor(20000); expect(requests).toHaveLength(backgroundCount);
      await page.evaluate(() => {Object.defineProperty(document, "hidden", {configurable: true, get: () => false}); document.dispatchEvent(new Event("visibilitychange"));});
      await browserExpect(reported).toHaveText("true");
      await browserExpect.poll(() => requests.length).toBeGreaterThan(backgroundCount);
      const foregroundCount = requests.length;
      // A tick that lands while the resume refresh is still in flight is skipped, so keep ticking.
      await browserExpect.poll(async () => {await page.clock.runFor(10000); return requests.length;}).toBeGreaterThan(foregroundCount);
    } finally {await page.close();}
  }, 15000);

  it("focuses the popover and dismisses only its menu layer, ignoring composing Escape", async () => {
    const page = await browser.newPage({viewport: {width: 1280, height: 800}});
    try {
      await mount(page);
      const pill = page.getByRole("button", {name: "Organisation AI · Ready", exact: true});
      const popover = page.getByRole("dialog", {name: "Organisation AI status"});
      await pill.click(); await browserExpect(popover).toBeFocused();
      await popover.dispatchEvent("keydown", {key: "Escape", bubbles: true, isComposing: true});
      await browserExpect(popover).toBeVisible();
      await popover.press("Escape"); await browserExpect(popover).toHaveCount(0);
      await browserExpect(pill).toBeFocused();
      await browserExpect(page.getByLabel("Panel closes")).toHaveText("0");
      await pill.click(); await page.getByRole("button", {name: "Close Organisation AI status"}).click();
      await browserExpect(pill).toBeFocused();
      await pill.click(); await page.getByRole("button", {name: "Outside control"}).click();
      await browserExpect(popover).toHaveCount(0);
      await browserExpect(page.getByRole("button", {name: "Outside control"})).toBeFocused();
    } finally {await page.close();}
  }, 15000);

  it("opens a compact header pill with the existing ready details and allowance, not privacy or per-turn tokens", async () => {
    const page = await browser.newPage({viewport: {width: 1280, height: 800}});
    try {
      const {requests, errors} = await mount(page);
      const pill = page.getByRole("button", {name: "Organisation AI · Ready", exact: true});
      await browserExpect(pill).toHaveAttribute("aria-expanded", "false");
      await browserExpect(page.getByRole("dialog", {name: "Organisation AI status"})).toHaveCount(0);
      await pill.click();
      const popover = page.getByRole("dialog", {name: "Organisation AI status"});
      await browserExpect(popover).toBeVisible();
      await browserExpect(popover.getByRole("status")).toHaveText("Ready · ChatGPT (Sign in with ChatGPT) · fixture-model · High effort · up to 5 minutes per question");
      await browserExpect(popover).toContainText("Organisation allowance: 3 of 20 model requests used today · resets 00:00 UTC.");
      await browserExpect(page.getByLabel("Reported readiness")).toHaveText("true");
      await browserExpect(popover.getByText("Open Organisation AI settings")).toHaveCount(0);
      await browserExpect(popover).not.toContainText("Your question, earlier answers");
      await browserExpect(popover).not.toContainText("tokens");
      await browserExpect(pill).toHaveCSS("border-top-color", THEME_BORDER);
      await browserExpect(popover).toHaveCSS("border-top-color", THEME_BORDER);
      await capture(page, "ready");
      expect(requests).toHaveLength(1); expect(errors).toEqual([]);
    } finally {await page.close();}
  }, 15000);
});

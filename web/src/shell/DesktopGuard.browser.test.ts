import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, openPage, origin, sourcePath} from "../test/browserBuild";
import type {Bundle} from "../test/browserBuild";

const notice = "Ontograph needs a desktop browser window at least 1280 × 720 pixels. Widen this window to continue.";
type Harness = {readonly guardHarness: {readonly resizeListeners: () => number; readonly unmount: () => void}};

let code: Bundle;
beforeAll(async () => {
  code = await bundle(`
    import {useEffect} from "react";
    import {createRoot} from "react-dom/client";
    import "${sourcePath("styles/app.css")}";
    import {DesktopGuard} from "${sourcePath("shell/DesktopGuard.tsx")}";
    const listeners = new Set(), add = window.addEventListener, remove = window.removeEventListener;
    window.addEventListener = (type, listener, options) => {
      if (type === "resize") listeners.add(listener);
      add.call(window, type, listener, options);
    };
    window.removeEventListener = (type, listener, options) => {
      if (type === "resize") listeners.delete(listener);
      remove.call(window, type, listener, options);
    };
    function Child() {
      useEffect(() => { void fetch("/api/session"); }, []);
      return <p>guard-child</p>;
    }
    const root = createRoot(document.getElementById("root")!);
    root.render(<DesktopGuard><Child /></DesktopGuard>);
    Object.assign(window, {guardHarness: {resizeListeners: () => listeners.size, unmount: () => root.unmount()}});`);
}, 30000);

async function capture(page: Page, name: string) {
  const directory: unknown = import.meta.env.ONTOGRAPH_QA_SCREENSHOTS;
  if (typeof directory === "string" && directory) await page.screenshot({path: `${directory}/${name}`});
}

async function settle(page: Page) {
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => setTimeout(resolve, 100))));
}

async function showsOnly(page: Page, shown: string, hidden: string) {
  await browserExpect(page.getByText(shown, {exact: true})).toBeVisible();
  await browserExpect(page.getByText(hidden)).toHaveCount(0);
  expect(await page.locator("#root").innerText()).toBe(shown);
}

describe("the desktop guard in a browser", () => {
  it("shows only the notice and sends no request at 1279 × 800, mounts its child at 1280 × 800, unmounts it on every shrink and drops its resize listener on unmount", async () => {
    // Given the guard harness opened at 1279 × 800 with every request intercepted.
    const {browser, page, requests, errors} = await openPage(code,
      path => path === "/api/session" ? {json: {}} : undefined, {width: 1279, height: 800});
    const sessions = () => requests.filter(url => url === `${origin}/api/session`).length;
    const listeners = () => page.evaluate(() => (window as unknown as Harness).guardHarness.resizeListeners());
    try {
      // Then the notice is the whole page and the child never asked the API for anything.
      await showsOnly(page, notice, "guard-child");
      await settle(page);
      expect([...requests].sort()).toEqual([`${origin}/`, `${origin}/test.css`, `${origin}/test.js`]);
      await capture(page, "task-4-guard-1279.png");
      // When the window is widened to 1280 × 800.
      await page.setViewportSize({width: 1280, height: 800});
      // Then only the child renders and its request goes out once.
      await showsOnly(page, "guard-child", notice);
      await browserExpect.poll(sessions).toBe(1);
      await capture(page, "task-4-guard-1280.png");
      // When the window narrows back to 1279 × 800.
      await page.setViewportSize({width: 1279, height: 800});
      // Then the notice is back, the child has unmounted and no second request went out.
      await showsOnly(page, notice, "guard-child");
      await settle(page);
      expect(sessions()).toBe(1);
      // When the window grows to exactly 1280 × 720, so the child mounts and asks again, then loses one pixel of height.
      await page.setViewportSize({width: 1280, height: 720});
      await showsOnly(page, "guard-child", notice);
      await browserExpect.poll(sessions).toBe(2);
      await page.setViewportSize({width: 1280, height: 719});
      // Then the notice is back again and the unmounted child asks for nothing more.
      await showsOnly(page, notice, "guard-child");
      await settle(page);
      expect(sessions()).toBe(2);
      // When the guard itself unmounts after all those resizes.
      expect(await listeners()).toBe(1);
      await page.evaluate(() => { (window as unknown as Harness).guardHarness.unmount(); });
      // Then the one resize listener it held all along is removed.
      await browserExpect.poll(listeners).toBe(0);
      expect(await page.locator("#root").innerHTML()).toBe("");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

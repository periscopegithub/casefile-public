import {expect as browserExpect} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {bundle, openPage, origin, sourcePath} from "./browserBuild";
import type {Bundle} from "./browserBuild";

let code: Bundle;
beforeAll(async () => {
  code = await bundle(`
    import {createRoot} from "react-dom/client";
    import "${sourcePath("styles/app.css")}";
    createRoot(document.getElementById("root")!).render(<main className="bg-background">
      <p>Ontograph theme</p><code className="font-mono">GET /api/search</code></main>);`);
}, 30000);

describe("the shared browser build", () => {
  it.each(["light", "dark"] as const)("applies the dark theme and the bundled Geist fonts when the system prefers %s, without letting any request leave the page", async colorScheme => {
    // Given a harness page built with the app stylesheet and opened under that colour-scheme preference.
    const {browser, page, sent, requests, errors} = await openPage(code, undefined, {colorScheme});
    try {
      await browserExpect(page.getByText("Ontograph theme")).toBeVisible();
      expect(await page.evaluate(() => matchMedia("(prefers-color-scheme: dark)").matches)).toBe(colorScheme === "dark");
      // When its computed styles and fonts are read.
      const styles = await page.evaluate(() => {
        const main = document.querySelector("main"), mono = document.querySelector("code");
        if (!main || !mono) throw new Error("Missing harness elements");
        return {background: getComputedStyle(main).backgroundColor, color: getComputedStyle(main).color,
          body: getComputedStyle(document.body).fontFamily, main: getComputedStyle(main).fontFamily,
          mono: getComputedStyle(mono).fontFamily};
      });
      const fonts = await page.evaluate(async () => [...await document.fonts.load('16px "Geist Variable"', "Ontograph"),
        ...await document.fonts.load('16px "Geist Mono Variable"', "GET")]
        .map(face => `${face.family.replaceAll('"', "")} ${face.status}`));
      const resources = await page.evaluate(() => performance.getEntriesByType("resource").map(entry => entry.name));
      // Then .bg-background is the D1 background, the text is foreground and the fonts are the bundled Geist faces,
      // whatever the system prefers: the stylesheet has no colour-scheme media rule at all.
      expect(styles.background).toBe("rgb(14, 14, 16)");
      expect(styles.color).toBe("rgb(237, 237, 237)");
      for (const family of [styles.body, styles.main]) expect(family.startsWith('"Geist Variable"'), family).toBe(true);
      expect(styles.mono.startsWith('"Geist Mono Variable"'), styles.mono).toBe(true);
      expect(fonts).toEqual(["Geist Variable loaded", "Geist Mono Variable loaded"]);
      expect(code.css).not.toMatch(/url\(\s*["']?(?:https?:)?\/\//);
      expect(code.css).not.toContain("prefers-color-scheme");
      // And every request the page made was intercepted and answered from memory.
      expect([...requests].sort()).toEqual([`${origin}/`, `${origin}/test.css`, `${origin}/test.js`]);
      expect(resources.filter(name => !requests.includes(name))).toEqual([]);
      expect(sent).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

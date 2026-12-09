import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import {build} from "vite";
import {describe, expect, it} from "vitest";

const webRoot = decodeURIComponent(new URL("../../", import.meta.url).pathname);
const DESKTOP_PX = 1280;

function stylesheets(result: Awaited<ReturnType<typeof build>>): string[] {
  if (!("output" in result)) throw new Error("Missing build output");
  return result.output.flatMap(item => item.type === "asset" && item.fileName.endsWith(".css") ? [String(item.source)] : []);
}

function pixels(length: string): number {
  const value = Number.parseFloat(length);
  return length.endsWith("rem") || length.endsWith("em") ? value * 16 : value;
}

describe("the production stylesheet of a desktop-only app", () => {
  it("has no width media query below 1280 px", async () => {
    // Given a production build of the application entry.
    const css = stylesheets(await build({configFile: false, envDir: false, logLevel: "error", root: webRoot,
      mode: "production", plugins: [react(), tailwindcss()], define: {"process.env.NODE_ENV": '"production"'},
      build: {write: false, rollupOptions: {input: `${webRoot}index.html`}}})).join("\n");
    expect(css.length).toBeGreaterThan(0);
    // When every width condition in its media queries is read.
    const conditions = [...css.matchAll(/@media[^{]*?\((min|max)-width:\s*([\d.]+(?:px|rem|em))\)/g)]
      .map(([, side, length]) => ({side, px: pixels(length ?? "0")}));
    // Then none is a max-width query and none starts below the desktop width.
    expect(conditions.filter(condition => condition.side === "max")).toEqual([]);
    expect(conditions.filter(condition => condition.px < DESKTOP_PX)).toEqual([]);
  }, 180000);
});

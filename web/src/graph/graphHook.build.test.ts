import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import {build, type Rollup} from "vite";
import {describe, expect, it} from "vitest";

const webRoot = decodeURIComponent(new URL("../../", import.meta.url).pathname);
const HOOK = "__ontographGraph";

function chunksOf(result: Awaited<ReturnType<typeof build>>): Rollup.OutputChunk[] {
  if (!("output" in result)) throw new Error("Missing build output");
  return result.output.flatMap(item => item.type === "chunk" ? [item] : []);
}

function eagerFiles(chunks: readonly Rollup.OutputChunk[]): Set<string> {
  const entry = chunks.find(chunk => chunk.isEntry);
  if (!entry) throw new Error("Missing build entry");
  const eager = new Set<string>();
  const visit = (file: string) => {
    if (eager.has(file)) return;
    eager.add(file);
    chunks.find(chunk => chunk.fileName === file)?.imports.forEach(visit);
  };
  visit(entry.fileName);
  return eager;
}

describe("the graph test hook in a production build", () => {
  it("keeps the test hook in one lazily loaded chunk of the production build", async () => {
    // Given a production build of the application entry.
    const chunks = chunksOf(await build({configFile: false, envDir: false, logLevel: "error", root: webRoot,
      mode: "production", plugins: [react(), tailwindcss()], define: {"process.env.NODE_ENV": '"production"'},
      build: {write: false, rollupOptions: {input: `${webRoot}index.html`}}}));
    // When the chunks that name the hook are collected.
    const owners = chunks.filter(chunk => chunk.code.includes(HOOK));
    const eager = eagerFiles(chunks);
    // Then exactly one chunk names it, built from testHook.ts and loaded only through a dynamic import.
    expect(owners.map(chunk => chunk.facadeModuleId)).toHaveLength(1);
    const [owner] = owners;
    expect(owner?.facadeModuleId?.endsWith("/src/graph/testHook.ts")).toBe(true);
    expect(eager.has(owner?.fileName ?? "")).toBe(false);
    expect(chunks.find(chunk => chunk.isEntry)?.code.includes(HOOK)).toBe(false);
    expect(chunks.some(chunk => chunk.dynamicImports.includes(owner?.fileName ?? ""))).toBe(true);
  }, 180000);
});

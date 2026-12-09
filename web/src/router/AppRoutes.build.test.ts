import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import {build} from "vite";
import {describe, expect, it} from "vitest";

const webRoot = decodeURIComponent(new URL("../../", import.meta.url).pathname);
const source = (file: string) => decodeURIComponent(new URL(`../${file}`, import.meta.url).pathname);
const stubs = ["dashboard/DashboardPage.tsx", "entities/EntitiesPage.tsx", "entities/ComparePage.tsx",
  "entities/detail/EntityDetailPage.tsx", "graph/GraphPage.tsx", "review/ReviewPage.tsx", "sources/SourcesPage.tsx",
  "sources/SourceDetailPage.tsx", "data/DataPage.tsx", "insights/InsightsPage.tsx", "hypotheses/HypothesesPage.tsx",
  "automation/AutomationPage.tsx", "schema/SchemaPage.tsx", "admin/OrgChart.tsx", "admin/UsersAdmin.tsx",
  "admin/TeamSetup.tsx", "settings/OrganisationAIPage.tsx"];

describe("the app's route modules", () => {
  it("loads every screen module outside the entry's eager import graph", async () => {
    // Given a production build of the application entry.
    const result = await build({configFile: false, envDir: false, logLevel: "error", root: webRoot,
      plugins: [react(), tailwindcss()], define: {"process.env.NODE_ENV": '"production"'},
      build: {write: false, rollupOptions: {input: `${webRoot}index.html`}}});
    if (!("output" in result)) throw new Error("Missing application build");
    const chunks = result.output.flatMap(item => item.type === "chunk" ? [item] : []);
    const entry = chunks.find(chunk => chunk.isEntry);
    if (!entry) throw new Error("Missing application entry");
    // When the chunks reachable through static imports from the entry are collected.
    const eager = new Set<string>();
    const visit = (file: string) => {
      if (eager.has(file)) return;
      eager.add(file);
      chunks.find(chunk => chunk.fileName === file)?.imports.forEach(visit);
    };
    visit(entry.fileName);
    const eagerModules = new Set(chunks.filter(chunk => eager.has(chunk.fileName))
      .flatMap(chunk => Object.keys(chunk.modules)));
    // Then every screen stub is built, but only into a lazily loaded chunk.
    expect(stubs).toHaveLength(17);
    for (const stub of stubs) {
      const id = source(stub);
      expect(chunks.some(chunk => id in chunk.modules), `${stub} is in the build`).toBe(true);
      expect(eagerModules.has(id), `${stub} must load lazily`).toBe(false);
    }
    // And the old tab app is not part of the build.
    const modules = chunks.flatMap(chunk => Object.keys(chunk.modules));
    expect(modules.some(id => id.endsWith("/src/main.tsx"))).toBe(true);
    expect(modules.filter(id => id.endsWith("/src/App.tsx"))).toEqual([]);
  }, 180000);
});

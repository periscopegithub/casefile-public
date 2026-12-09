import { afterEach, expect, it } from "vitest";
import { mkdtemp, mkdir, readFile, readdir, rm, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, relative, resolve } from "node:path";
import { randomBytes } from "node:crypto";
import { spawnSync } from "node:child_process";
import * as buildModule from "./preproduction-build.mjs";
import { snapshotInputs, sourceIdentity, buildEnvironment } from "./preproduction-build.mjs";
import { captureBackend, hashBackend } from "./build-backend.mjs";
import { hashTree, sha256 } from "./build-safety.mjs";
import { verifyArtifactHttp } from "./preproduction-http.mjs";
import { ISOLATED_LAYOUT_SKIPS, PublicConfig, webRoot } from "./preproduction-contract.mjs";

const roots = [];
afterEach(async () => { await Promise.all(roots.splice(0).map(root => rm(root, {recursive: true, force: true}))); });
async function fixture() {
  const root = await mkdtemp(join(tmpdir(), "casefile-preproduction-build-test-"));
  roots.push(root);
  await mkdir(join(root, "src"));
  await writeFile(join(root, "src/main.ts"), 'document.title = import.meta.env.VITE_DEPLOYMENT_PROFILE;');
  await writeFile(join(root, "index.html"), '<html><head></head><body><script type="module" src="/src/main.ts"></script></body></html>');
  await writeFile(join(root, "package.json"), '{"type":"module"}');
  await writeFile(join(root, "tsconfig.json"), '{}');
  await writeFile(join(root, "pnpm-lock.yaml"), 'lockfileVersion: "9.0"');
  await mkdir(join(root, "scripts"));
  await writeFile(join(root, "scripts/assistant-test-screenshots.mjs"), "export async function createTestScreenshots() {}");
  await writeFile(join(root, "scripts/assistant-test-screenshots.d.mts"), "export function createTestScreenshots(): Promise<void>;");
  const config = {schemaVersion: 1, sourceRevision: "a".repeat(40),
    publicOrigin: "https://casefile.test.invalid", upstreamOrigin: "https://origin.test.invalid",
    supabaseUrl: "https://identity.test.invalid", supabasePublishableKey: `sb_publishable_${randomBytes(24).toString("hex")}`};
  await writeFile(join(root, "public.json"), JSON.stringify({...config, releaseId: "d".repeat(64)}));
  return root;
}

it("snapshots allowlisted sources without opening dotenv sentinels", async () => {
  const root = await fixture();
  await mkdir(join(root, "src/.env"));
  await symlink("/must-never-read", join(root, ".env"));
  const result = await snapshotInputs(root, join(root, "snapshot"));
  expect(result.files.some(file => file.path.includes(".env"))).toBe(false);
  expect(await readFile(join(root, "snapshot/src/main.ts"), "utf8")).toContain("document.title");
});

it("carries the shared screenshot helper that browser tests import from scripts/", async () => {
  const root = await fixture();
  const result = await snapshotInputs(root, join(root, "snapshot"));
  for (const path of ["scripts/assistant-test-screenshots.mjs", "scripts/assistant-test-screenshots.d.mts"]) {
    expect(result.files.map(file => file.path)).toContain(path);
    expect(await readFile(join(root, "snapshot", path), "utf8")).toBe(await readFile(join(root, path), "utf8"));
  }
});

it("snapshots every file that the real web/src imports from outside src/", async () => {
  const snapshot = new Set((await snapshotInputs(webRoot)).files.map(file => file.path));
  const sources = (await hashTree(join(webRoot, "src"))).files.map(file => file.path).filter(path => /\.(?:tsx?|mts|mjs)$/.test(path));
  const outside = [];
  for (const path of sources) {
    for (const [, target] of (await readFile(join(webRoot, "src", path), "utf8")).matchAll(/from\s+["'](\.\.?\/[^"']+)["']/g)) {
      const resolved = relative(webRoot, resolve(dirname(join(webRoot, "src", path)), target));
      if (!resolved.startsWith("src/")) outside.push([path, resolved]);
    }
  }
  expect(outside.length).toBeGreaterThan(0);
  expect(outside.filter(([, resolved]) => !snapshot.has(resolved))).toEqual([]);
});

it("web/src decodes import.meta.url paths, because the release folder's path has a space", async () => {
  const sources = (await hashTree(join(webRoot, "src"))).files.map(file => file.path).filter(path => /\.(?:tsx?|mts|mjs)$/.test(path));
  const encoded = [];
  for (const path of sources) {
    const text = await readFile(join(webRoot, "src", path), "utf8");
    for (const match of text.matchAll(/new URL\([^()]*import\.meta\.url\)\.pathname/g)) {
      if (!text.slice(Math.max(0, match.index - 19), match.index).endsWith("decodeURIComponent(")) encoded.push(path);
    }
  }
  expect([...new Set(encoded)]).toEqual([]);
});

it("builds the release identity from web inputs alone, with no samples/ folder beside web/", async () => {
  const root = await fixture();
  const inputs = await snapshotInputs(root, join(root, "snapshot"));
  expect(sourceIdentity(inputs)).toEqual({sha256: sha256(JSON.stringify({web: inputs.sha256}))});
  expect(Object.keys(buildModule)).not.toContain("snapshotSamples");
  expect(await readFile(join(webRoot, "scripts/preproduction-build.mjs"), "utf8")).not.toMatch(/samples/i);
});

const osMetadata = [".DS_Store", "._main.ts", "Thumbs.db", "desktop.ini"];
async function addOsMetadata(directory) { for (const name of osMetadata) await writeFile(join(directory, name), "finder"); }

it("leaves OS metadata out of frontend inventories and snapshots", async () => {
  const root = await fixture();
  const inputs = await snapshotInputs(root);
  await addOsMetadata(join(root, "src"));
  expect(await snapshotInputs(root, join(root, "snapshot"))).toEqual(inputs);
  expect((await hashTree(join(root, "snapshot"))).files.map(file => file.path)).toEqual(inputs.files.map(file => file.path));
  await writeFile(join(root, "src/main.ts"), "changed");
  expect((await snapshotInputs(root)).sha256).not.toBe(inputs.sha256);
});

it("leaves OS metadata out of the backend inventory and snapshot, but artifacts still see it", async () => {
  const root = await fixture(), output = await mkdtemp(join(tmpdir(), "casefile-preproduction-backend-test-"));
  roots.push(output);
  await mkdir(join(root, "app/src/harbor"), {recursive: true}); await mkdir(join(root, "app/web"));
  for (const [name, text] of [["src/harbor/__init__.py", "x = 1\n"], ["pyproject.toml", "[project]\n"], ["uv.lock", "version = 1\n"],
    ["web/package.json", "{}"], ["web/pnpm-lock.yaml", "lockfileVersion: 9\n"]]) await writeFile(join(root, "app", name), text);
  const clean = await hashBackend(join(root, "app"));
  await addOsMetadata(join(root, "app/src")); await addOsMetadata(join(root, "app/src/harbor"));
  expect(await hashBackend(join(root, "app"))).toEqual(clean);
  expect(await captureBackend(join(root, "app"), join(output, "backend"))).toEqual(clean);
  expect((await hashTree(join(output, "backend"))).files.some(file => file.path.includes(".DS_Store"))).toBe(false);
  expect((await hashTree(join(root, "app/src"))).files.some(file => file.path.endsWith(".DS_Store"))).toBe(true);
  await writeFile(join(root, "app/src/harbor/__init__.py"), "x = 2\n");
  expect((await hashBackend(join(root, "app"))).sha256).not.toBe(clean.sha256);
});

it("builds real Vite assets with no env inheritance and verifies exact bytes over HTTP", async () => {
  const root = await fixture();
  await symlink(join(webRoot, "node_modules"), join(root, "node_modules"));
  await writeFile(join(root, ".env"), "VITE_DEPLOYMENT_PROFILE=must-never-appear");
  const child = join(webRoot, "scripts/preproduction-build-child.mjs");
  const result = spawnSync(process.execPath, [child, "build", root, join(root, "artifact"), join(root, "public.json")],
    {env: buildEnvironment(), encoding: "utf8"});
  expect(result.status, result.stderr).toBe(0);
  await expect(verifyArtifactHttp(join(root, "artifact"))).resolves.toBeUndefined();
}, 30000);

it("rejects missing asset references", async () => {
  const root = await fixture();
  await mkdir(join(root, "artifact"));
  await writeFile(join(root, "artifact/index.html"), '<script src="/assets/missing.js"></script>');
  await expect(verifyArtifactHttp(join(root, "artifact"))).rejects.toThrow("index-asset-reference");
});

it("runs isolated frontend tests using the intended public values", async () => {
  const root = await fixture();
  await symlink(join(webRoot, "node_modules"), join(root, "node_modules"));
  await writeFile(join(root, "src/environment.test.ts"),
    'import {test,expect} from "vitest"; test("preproduction environment",()=>expect(import.meta.env.VITE_DEPLOYMENT_PROFILE).toBe("preproduction"));');
  await writeFile(join(root, ".env"), "VITE_DEPLOYMENT_PROFILE=must-never-appear");
  const result = spawnSync(process.execPath, [join(webRoot, "scripts/preproduction-build-child.mjs"), "test", root, join(root, "artifact"), join(root, "public.json")],
    {env: buildEnvironment(), encoding: "utf8", timeout: 30000});
  expect(result.status, result.stderr).toBe(0);
}, 35000);

it("compiles Tailwind v4 in the isolated build, leaving no @import or @plugin directive", async () => {
  const root = await fixture();
  await symlink(join(webRoot, "node_modules"), join(root, "node_modules"));
  await writeFile(join(root, "src/app.css"), '@import "tailwindcss";\n@plugin "@tailwindcss/typography";\n');
  await writeFile(join(root, "src/main.ts"), 'import "./app.css"; document.body.className = "flex prose";');
  const child = join(webRoot, "scripts/preproduction-build-child.mjs");
  const result = spawnSync(process.execPath, [child, "build", root, join(root, "artifact"), join(root, "public.json")],
    {cwd: root, env: buildEnvironment(), encoding: "utf8"});
  expect(result.status, result.stderr).toBe(0);
  const assets = join(root, "artifact/assets");
  const css = (await Promise.all((await readdir(assets)).filter(name => name.endsWith(".css"))
    .map(name => readFile(join(assets, name), "utf8")))).join("\n");
  expect(css).not.toContain('@import "tailwindcss"');
  expect(css).not.toContain("@plugin");
  expect(css).toMatch(/\.flex\{display:flex\}/);
  expect(css).toMatch(/\.prose\{/);
}, 60000);

const isolatedSkips = ["src/assistant/EvidenceAnswer.browser.test.ts", "src/assistant/failureReasons.test.ts",
  "src/copilot/uiActions.test.ts", "src/copilot/viewContext.test.tsx"];

it("skips exactly the four web/src tests that read backend files outside web/", () => {
  expect([...ISOLATED_LAYOUT_SKIPS].sort()).toEqual(isolatedSkips);
});

async function childTest(extra) {
  const root = await fixture();
  await symlink(join(webRoot, "node_modules"), join(root, "node_modules"));
  for (const path of [...isolatedSkips, ...extra]) {
    await mkdir(dirname(join(root, path)), {recursive: true});
    await writeFile(join(root, path), 'import {test} from "vitest"; test("needs ../../../", () => { throw new Error("outside web/"); });');
  }
  await writeFile(join(root, "src/ok.test.ts"), 'import {test,expect} from "vitest"; test("ok",()=>expect(1).toBe(1));');
  return spawnSync(process.execPath, [join(webRoot, "scripts/preproduction-build-child.mjs"), "test", root, join(root, "artifact"), join(root, "public.json")],
    {cwd: root, env: buildEnvironment(), encoding: "utf8", timeout: 60000});
}

it("the child's vitest run skips the isolated-layout files and still runs the rest", async () => {
  const result = await childTest([]);
  expect(result.status, result.stderr).toBe(0);
}, 65000);

it("the child's vitest run still fails on any other failing test", async () => {
  const result = await childTest(["src/copilot/other.test.ts"]);
  expect(result.status).not.toBe(0);
}, 65000);

it("no web/src test reaches outside web/ except the isolated-layout skips", async () => {
  const files = (await hashTree(join(webRoot, "src"))).files.map(file => file.path)
    .filter(path => /\.(?:tsx?|mts|mjs)$/.test(path) && (/\.test\.[a-z]+$/.test(path) || path.startsWith("test/")));
  const outside = new Set();
  for (const path of files) {
    const text = await readFile(join(webRoot, "src", path), "utf8");
    for (const [, literal] of text.matchAll(/["'`]((?:\.\.\/)+[^"'`$]*)/g)) {
      if (relative(webRoot, resolve(dirname(join(webRoot, "src", path)), literal)).startsWith("..")) outside.add(`src/${path}`);
    }
    // sourcePath()/source() helpers (src/test/browserBuild.ts, AppRoutes.build.test.ts) resolve against web/src.
    for (const [, literal] of text.matchAll(/\bsource(?:Path)?\(\s*["'`]([^"'`$]+)/g)) {
      if (relative(webRoot, resolve(webRoot, "src", literal)).startsWith("..")) outside.add(`src/${path}`);
    }
    if (/readFileSync\(\s*["'`]\//.test(text)) outside.add(`src/${path}`);
  }
  expect([...outside].sort()).toEqual(isolatedSkips);
});

it.each(["http://wrong.invalid", "https://safe.invalid/path", "https://safe.invalid:444", "https://user@safe.invalid", "https://safe.invalid/"])("rejects noncanonical public origin %s", origin => {
  expect(PublicConfig.safeParse({schemaVersion: 1, sourceRevision: "a".repeat(40), publicOrigin: origin,
    upstreamOrigin: "https://origin.test.invalid", supabaseUrl: "https://identity.test.invalid",
    supabasePublishableKey: `sb_publishable_${randomBytes(24).toString("hex")}`}).success).toBe(false);
});

it("forwards no ambient credential, proxy or Vite variables to build children", () => {
  expect(Object.keys(buildEnvironment()).sort()).toEqual(["CI", "LANG", "NODE_ENV", "PATH"]);
});

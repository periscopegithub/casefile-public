import { lstat, readFile, readdir } from "node:fs/promises";
import { isAbsolute, join, resolve } from "node:path";
import { z } from "zod";
import { isIP } from "node:net";
import { assertIsolatedOutput, canonicalPath, hashTree, sameTree, sha256, within } from "./build-safety.mjs";

export class PreproductionError extends Error {
  constructor(code) { super(`Preproduction rejected: ${code}`); this.code = code; }
}

const origin = z.string().refine(value => {
  try {
    const url = new URL(value);
    return url.protocol === "https:" && value === url.origin && !url.port
      && isIP(url.hostname) === 0
      && /^[a-z0-9.-]+\.[a-z0-9-]+$/.test(url.hostname);
  } catch { return false; }
}, "Exact HTTPS hostname origin required");
export const PublicConfig = z.strictObject({
  schemaVersion: z.literal(1), sourceRevision: z.string().regex(/^[a-f0-9]{40}$/),
  publicOrigin: origin, upstreamOrigin: origin, supabaseUrl: origin,
  supabasePublishableKey: z.string().regex(/^sb_publishable_[A-Za-z0-9_-]{20,}$/),
}).refine(value => value.publicOrigin !== value.upstreamOrigin);
const digest = z.string().regex(/^[a-f0-9]{64}$/);
export const BuildConfig = PublicConfig.safeExtend({releaseId: digest});
const backendInventory = z.strictObject({exists: z.literal(true), sha256: digest,
  files: z.array(z.strictObject({path: z.string().regex(/^(?:src\/[A-Za-z0-9_./-]+|pyproject\.toml|uv\.lock|web\/(?:package\.json|pnpm-lock\.yaml))$/).refine(value => !value.split("/").includes("..") && !value.split("/").some(part => part.startsWith(".env"))), bytes: z.number().int().nonnegative(), sha256: digest})).min(1)});
const absolute = z.string().refine(isAbsolute);
export const safeAsset = name => name === "index.html" ||
  /^(?:assets\/[A-Za-z0-9_/-]+\.(?:js|css|svg|png|jpg|jpeg|webp|gif|ico|woff2?|ttf)|(?:favicon\.ico|favicon\.svg|vite\.svg|robots\.txt))$/.test(name);
export const Inventory = z.strictObject({exists: z.literal(true), sha256: digest,
  files: z.array(z.strictObject({path: z.string().refine(safeAsset), bytes: z.number().int().nonnegative(), sha256: digest})).min(1)});
export const Tested = z.strictObject({schemaVersion: z.literal(1), status: z.literal("verified-preproduction"),
  config: PublicConfig, artifactRoot: absolute, artifact: Inventory,
  checks: z.tuple([z.literal("typecheck"), z.literal("frontend-tests"), z.literal("artifact-http")]),
  source: z.strictObject({sha256: digest}), tools: z.strictObject({sha256: digest}),
  releaseId: digest, backend: z.strictObject({snapshotDir: absolute, inventory: backendInventory}),
});

// These four read backend files outside web/ (three through ../../../, EvidenceAnswer through
// sourcePath("../../src/harbor/...")), which the isolated source layout does not carry. The
// child's vitest run skips them; they still run in the full `vitest run` gate.
export const ISOLATED_LAYOUT_SKIPS = Object.freeze([
  "src/assistant/EvidenceAnswer.browser.test.ts", "src/assistant/failureReasons.test.ts",
  "src/copilot/uiActions.test.ts", "src/copilot/viewContext.test.tsx",
]);

export const webRoot = resolve(new URL("../", import.meta.url).pathname);

export async function regularJson(path) {
  if (!isAbsolute(path) || path.split(/[\\/]/).some(part => part.startsWith(".env"))) throw new PreproductionError("manifest-path");
  const info = await lstat(path);
  if (!info.isFile() || info.isSymbolicLink() || info.nlink !== 1 || info.size > 2_000_000) throw new PreproductionError("manifest-file");
  return JSON.parse(await readFile(path, "utf8"));
}

export async function isolatedPath(path) {
  if (!isAbsolute(path)) throw new PreproductionError("absolute-path-required");
  const canonical = await assertIsolatedOutput(webRoot, path);
  const repository = resolve(webRoot, "..");
  if (within(repository, canonical) || within(canonical, repository)) throw new PreproductionError("shared-repository-overlap");
  return canonical;
}

export async function assetInventory(root) {
  await isolatedPath(root);
  async function inspect(path, prefix = "") {
    const info = await lstat(path);
    if (info.isSymbolicLink() || info.nlink > 1 && info.isFile()) throw new PreproductionError("linked-asset");
    if (info.isDirectory()) {
      for (const name of await readdir(path)) {
        if (!/^[A-Za-z0-9_-]+(?:\.[A-Za-z0-9]+)?$/.test(name)) throw new PreproductionError("asset-name");
        await inspect(join(path, name), prefix ? `${prefix}/${name}` : name);
      }
    } else if (!info.isFile() || !safeAsset(prefix)) throw new PreproductionError("asset-type");
  }
  await inspect(root);
  const inventory = Inventory.parse(await hashTree(root));
  if (!inventory.files.some(file => file.path === "index.html")) throw new PreproductionError("missing-index");
  return inventory;
}

export async function checkedArtifact(path) {
  const tested = Tested.parse(await regularJson(path));
  if (!sameTree(tested.artifact, await assetInventory(tested.artifactRoot))) throw new PreproductionError("artifact-changed");
  await isolatedPath(tested.backend.snapshotDir);
  if (!sameTree(tested.backend.inventory, await hashTree(tested.backend.snapshotDir))) throw new PreproductionError("backend-changed");
  if (tested.releaseId !== releaseIdentity(tested)) throw new PreproductionError("release-binding");
  return tested;
}

export function releaseIdentity(tested) {
  return sha256(JSON.stringify({source: tested.source.sha256, backend: tested.backend.inventory.sha256,
    configuration: sha256(JSON.stringify(tested.config)), tools: tested.tools.sha256}));
}

export async function disjointDestination(destination, inputs) {
  const output = await isolatedPath(destination);
  for (const input of inputs) {
    const source = await canonicalPath(input);
    if (within(source, output) || within(output, source)) throw new PreproductionError("input-output-overlap");
  }
  return output;
}

import { mkdir, mkdtemp, readFile, realpath, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, isAbsolute, join, resolve } from "node:path";
import { spawnSync } from "node:child_process";
import { assertIsolatedOutput, hashTree, sameTree } from "./build-safety.mjs";
import { hashBuildInputs } from "./build-inputs.mjs";
import { captureBackend, hashBackend } from "./build-backend.mjs";
export { assertIsolatedOutput, canonicalPath, hashTree } from "./build-safety.mjs";

export function runCommand(args, cwd) {
  const result = spawnSync("pnpm", args, {cwd, stdio: "inherit", shell: false});
  if (result.error) throw result.error;
  if (result.status !== 0) throw new Error(`pnpm ${args.join(" ")} failed (${result.signal ?? result.status}).`);
}

export function verificationCommands(testScope, output) {
  return [
    ["exec", "tsc", "--noEmit"],
    ["exec", "vitest", "run", ...(testScope === "all" ? ["src", "scripts"] : [
      "src/graph/GraphCanvas.browser.test.ts", "src/graph/GraphCommands.test.ts",
      "src/graph/GraphPath.browser.test.ts", "src/graph/GraphProposals.browser.test.ts",
      "src/graph/GraphViews.browser.test.ts", "src/graph/graphApi.test.ts", "src/graph/graphDraw.test.ts",
      "src/graph/graphHook.build.test.ts", "src/graph/graphHook.test.ts", "src/graph/graphModel.test.ts",
      "src/graph/graphView.test.ts", "src/graph/iconCache.test.ts",
      "scripts/build-verification.test.mjs",
    ])],
    ["exec", "vite", "build", "--outDir", output],
  ];
}

export async function verifyBuild({webRoot, outDir, run = runCommand, evidenceParent = tmpdir(), testScope = "all"}) {
  if (testScope !== "all" && testScope !== "graph") throw new Error("Test scope must be all or graph.");
  const web = await realpath(webRoot);
  if (outDir) await assertIsolatedOutput(web, resolve(outDir));
  const prefix = join(evidenceParent, "harbor-ledger-verify-");
  await assertIsolatedOutput(web, prefix);
  const runDir = await mkdtemp(prefix);
  const output = await assertIsolatedOutput(web, outDir ? resolve(outDir) : join(runDir, "artifact"));
  await mkdir(output);
  const manifestPath = join(runDir, "tested-artifact.json");
  const before = await hashTree(join(web, "dist"));
  const inputsBefore = await hashBuildInputs(web);
  await writeFile(join(runDir, "live-dist-before.json"), JSON.stringify(before, null, 2), {flag: "wx"});
  const commands = verificationCommands(testScope, output);
  const completed = [];
  let failure;
  let artifact;
  let backendBefore, backendAfter;
  const sourceRoot = dirname(web), snapshotDir = join(runDir, "backend");
  try {
    backendBefore = await captureBackend(sourceRoot, snapshotDir);
    for (const args of commands) {
      await run(args, web);
      completed.push({command: "pnpm", args, exitCode: 0});
    }
    artifact = await hashTree(output);
    if (!artifact.exists || !artifact.files.some(file => file.path === "index.html")) {
      throw new Error("Verification build did not produce index.html.");
    }
    backendAfter = await hashBackend(sourceRoot);
    if (!sameTree(backendBefore, backendAfter) || !sameTree(backendBefore, await hashTree(snapshotDir))) {
      throw new Error("Backend source changed during verification.");
    }
  } catch (error) { failure = error; }
  const after = await hashTree(join(web, "dist"));
  const liveUnchanged = sameTree(before, after);
  const inputsAfter = await hashBuildInputs(web);
  const inputsUnchanged = sameTree(inputsBefore, inputsAfter);
  const manifest = {schemaVersion: 1, status: failure || !liveUnchanged || !inputsUnchanged ? "failed" : "verified",
    createdAt: new Date().toISOString(), webRoot: web, outDir: output, testScope, commands: completed,
    liveDist: {before, after, unchanged: liveUnchanged}, artifact,
    buildInputs: {before: inputsBefore, after: inputsAfter, unchanged: inputsUnchanged},
    backend: {sourceRoot, snapshotDir, inventory: backendBefore, after: backendAfter,
      unchanged: !!backendBefore && sameTree(backendBefore, backendAfter)},
    error: failure instanceof Error ? failure.message : failure ? String(failure) : null};
  await writeFile(manifestPath, JSON.stringify(manifest, null, 2), {flag: "wx"});
  if (!liveUnchanged) throw new Error(`Live web/dist changed during verification. See ${manifestPath}`);
  if (!inputsUnchanged) throw new Error(`Build inputs changed during verification. See ${manifestPath}`);
  if (failure) throw new Error(`Verification failed; see ${manifestPath}`, {cause: failure});
  return {manifestPath, ...manifest};
}

export function validateTestedManifest(manifest) {
  if (!manifest || manifest.schemaVersion !== 1 || manifest.status !== "verified" || manifest.error !== null
    || !["all", "graph"].includes(manifest.testScope) || !Number.isFinite(Date.parse(manifest.createdAt))
    || !manifest.liveDist?.before?.sha256 || !manifest.liveDist?.unchanged
    || !sameTree(manifest.liveDist.before, manifest.liveDist.after) || typeof manifest.outDir !== "string"
    || !manifest.buildInputs?.unchanged || !manifest.buildInputs.before
    || !sameTree(manifest.buildInputs.before, manifest.buildInputs.after)
    || !manifest.backend?.unchanged || !manifest.backend.inventory?.exists
    || !sameTree(manifest.backend.inventory, manifest.backend.after)
    || typeof manifest.backend.snapshotDir !== "string" || !isAbsolute(manifest.backend.snapshotDir)
    || typeof manifest.webRoot !== "string" || !isAbsolute(manifest.webRoot) || !isAbsolute(manifest.outDir)
    || manifest.backend.sourceRoot !== dirname(manifest.webRoot)
    || !manifest.artifact?.exists
    || !manifest.artifact.files?.some(file => file.path === "index.html")) {
    throw new Error("Not a successful tested-artifact manifest.");
  }
  const expected = verificationCommands(manifest.testScope, manifest.outDir)
    .map(args => ({command: "pnpm", args, exitCode: 0}));
  if (!sameTree(manifest.commands, expected)) throw new Error("Manifest does not record the complete test/build commands.");
  return manifest;
}

export async function checkArtifact(manifestPath) {
  await hashTree(manifestPath);
  const manifest = validateTestedManifest(JSON.parse(await readFile(manifestPath, "utf8")));
  await assertIsolatedOutput(manifest.webRoot, manifest.outDir);
  if (!sameTree(manifest.artifact, await hashTree(manifest.outDir))) {
    throw new Error("Artifact does not match the tested manifest; do not deploy it.");
  }
  await assertIsolatedOutput(manifest.webRoot, manifest.backend.snapshotDir);
  if (!sameTree(manifest.backend.inventory, await hashTree(manifest.backend.snapshotDir))) {
    throw new Error("Retained backend snapshot does not match the tested manifest.");
  }
  return manifest;
}

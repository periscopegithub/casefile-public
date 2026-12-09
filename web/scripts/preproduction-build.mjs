import { spawnSync } from "node:child_process";
import { copyFile, mkdir, readFile, readdir, symlink, writeFile } from "node:fs/promises";
import { constants } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { assetInventory, disjointDestination, PreproductionError, PublicConfig, regularJson, releaseIdentity, webRoot } from "./preproduction-contract.mjs";
import { captureBackend, hashBackend } from "./build-backend.mjs";
import { hashTree, isOsMetadata, sameTree, sha256 } from "./build-safety.mjs";
import { verifyArtifactHttp } from "./preproduction-http.mjs";

const inputs = ["src", "public", "index.html", "tsconfig.json", "package.json", "pnpm-lock.yaml",
  // Browser tests in src import this helper; the .d.mts types it for tsc.
  "scripts/assistant-test-screenshots.mjs", "scripts/assistant-test-screenshots.d.mts"];
const child = fileURLToPath(new URL("./preproduction-build-child.mjs", import.meta.url));
const forbidden = path => isOsMetadata(path) || path.split(/[\\/]/).some(part => part.startsWith(".env") || part === "credentials" || part === ".git");

export async function snapshotInputs(source, destination) {
  const files = [];
  for (const name of inputs) {
    const inventory = await hashTree(join(source, name), {ignore: forbidden});
    if (!inventory.exists && name !== "public") throw new PreproductionError("missing-source-input");
    for (const file of inventory.files) files.push({...file, path: file.path ? `${name}/${file.path}` : name});
  }
  files.sort((left, right) => left.path.localeCompare(right.path, "en"));
  if (destination) {
    await mkdir(destination, {mode: 0o700});
    for (const file of files) {
      const target = join(destination, file.path);
      await mkdir(dirname(target), {recursive: true});
      await copyFile(join(source, file.path), target, constants.COPYFILE_EXCL);
      if (sha256(await readFile(target)) !== file.sha256) throw new PreproductionError("source-copy-changed");
    }
  }
  return {files, sha256: sha256(JSON.stringify(files))};
}

export const sourceIdentity = web => ({sha256: sha256(JSON.stringify({web: web.sha256}))});

export const buildEnvironment = () => ({PATH: `${dirname(process.execPath)}:/usr/bin:/bin`, LANG: "en_US.UTF-8", CI: "1", NODE_ENV: "production"});

async function assertBackendInputs(root) {
  for (const item of await readdir(root, {withFileTypes: true})) {
    if (item.name.startsWith(".env") || item.name === "credentials" || item.isSymbolicLink()) throw new PreproductionError("unsafe-backend-source");
    if (item.isDirectory() && item.name !== "__pycache__") await assertBackendInputs(join(root, item.name));
  }
}

export async function buildFrontend({configPath, destination}) {
  const config = PublicConfig.parse(await regularJson(configPath));
  const root = await disjointDestination(destination, [configPath]);
  await mkdir(root, {mode: 0o700});
  const source = join(root, "source"), artifactRoot = join(root, "artifact");
  const before = await snapshotInputs(webRoot, source);
  const identity = sourceIdentity(before);
  const tools = await hashTree(join(webRoot, "scripts"), {ignore: path => !path.endsWith("/scripts") && !/\/(?:preproduction-[^/]+|build-safety|build-backend)\.mjs$/.test(path)});
  await assertBackendInputs(join(dirname(webRoot), "src"));
  const backend = {snapshotDir: join(root, "backend"), inventory: await captureBackend(dirname(webRoot), join(root, "backend"))};
  const releaseId = releaseIdentity({config, source: identity, tools, backend});
  await symlink(join(webRoot, "node_modules"), join(source, "node_modules"), "dir");
  const savedConfig = join(root, "public-config.json");
  await writeFile(savedConfig, JSON.stringify({...config, releaseId}), {flag: "wx", mode: 0o600});
  const commands = [
    [join(webRoot, "node_modules/typescript/bin/tsc"), "--noEmit", "--project", join(source, "tsconfig.json")],
    [child, "test", source, artifactRoot, savedConfig],
    [child, "build", source, artifactRoot, savedConfig],
  ];
  for (const args of commands) {
    const result = spawnSync(process.execPath, args, {cwd: source, env: buildEnvironment(), stdio: "inherit", shell: false});
    if (result.error || result.status !== 0) throw new PreproductionError("isolated-command-failed");
  }
  const artifact = await assetInventory(artifactRoot);
  await verifyArtifactHttp(artifactRoot);
  const after = await snapshotInputs(webRoot);
  if (!sameTree(before, after) || !sameTree(before, await snapshotInputs(source))) throw new PreproductionError("source-changed");
  const toolsAfter = await hashTree(join(webRoot, "scripts"), {ignore: path => !path.endsWith("/scripts") && !/\/(?:preproduction-[^/]+|build-safety|build-backend)\.mjs$/.test(path)});
  await assertBackendInputs(join(dirname(webRoot), "src"));
  if (!sameTree(backend.inventory, await hashBackend(dirname(webRoot)))) throw new PreproductionError("backend-source-changed");
  if (!sameTree(tools, toolsAfter) || !sameTree(artifact, await assetInventory(artifactRoot))) throw new PreproductionError("verified-inputs-changed");
  const tested = {schemaVersion: 1, status: "verified-preproduction", config, artifactRoot, artifact, releaseId, backend,
    checks: ["typecheck", "frontend-tests", "artifact-http"], source: identity, tools: {sha256: tools.sha256}};
  const manifestPath = join(root, "tested-preproduction.json");
  await writeFile(manifestPath, JSON.stringify(tested, null, 2), {flag: "wx", mode: 0o600});
  return {manifestPath, tested};
}

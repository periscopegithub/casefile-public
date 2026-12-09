import { cp, mkdir } from "node:fs/promises";
import { join, sep } from "node:path";
import { assertIsolatedOutput, canonicalPath, hashTree, isOsMetadata, sameTree, sha256, within } from "./build-safety.mjs";

export const backendPaths = ["src", "pyproject.toml", "uv.lock", "web/package.json", "web/pnpm-lock.yaml"];
const generated = path => path.split(sep).includes("__pycache__") || path.endsWith(".pyc") || isOsMetadata(path);

export async function hashBackend(root) {
  const files = [];
  for (const path of backendPaths) {
    const inventory = await hashTree(join(root, path), {ignore: generated});
    if (!inventory.exists || inventory.files.length === 0) throw new Error(`Required backend source/lock is missing: ${path}`);
    for (const file of inventory.files) files.push({...file, path: file.path ? `${path}/${file.path}` : path});
  }
  files.sort((a, b) => a.path < b.path ? -1 : a.path > b.path ? 1 : 0);
  return {exists: true, files, sha256: sha256(JSON.stringify(files))};
}

export async function captureBackend(root, destination) {
  const output = await assertIsolatedOutput(join(root, "web"), destination);
  const source = await canonicalPath(join(root, "src"));
  if (within(source, output) || within(output, source)) throw new Error("Backend snapshot overlaps backend source.");
  const before = await hashBackend(root);
  await mkdir(destination, {mode: 0o700});
  await mkdir(join(destination, "web"));
  for (const path of backendPaths) {
    await cp(join(root, path), join(destination, path),
      {recursive: true, errorOnExist: true, force: false, filter: path => !generated(path)});
  }
  if (!sameTree(before, await hashBackend(root)) || !sameTree(before, await hashTree(destination))) {
    throw new Error("Backend source changed during snapshot.");
  }
  return before;
}

export async function checkBackendSource(tested) {
  if (!sameTree(tested.backend.inventory, await hashBackend(tested.backend.sourceRoot))) {
    throw new Error("Current backend source/locks differ from the tested manifest; verify again before deployment.");
  }
}

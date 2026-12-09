import { createHash } from "node:crypto";
import { lstat, readFile, readdir, realpath } from "node:fs/promises";
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { isDeepStrictEqual } from "node:util";

export const sha256 = value => createHash("sha256").update(value).digest("hex");
export const sameTree = (before, after) => isDeepStrictEqual(before, after);
// Finder and Explorer drop these into any folder that is opened; they are never source. Source
// inventories skip them, while artifact and package inventories still see every file they would serve.
const osMetadataNames = new Set([".DS_Store", ".Spotlight-V100", ".Trashes", ".fseventsd", ".TemporaryItems", "Thumbs.db", "desktop.ini", "Icon\r"]);
export const isOsMetadata = path => { const name = basename(path); return osMetadataNames.has(name) || name.startsWith("._"); };
export const isMissing = error => error instanceof Error && "code" in error && error.code === "ENOENT";
export const within = (root, path) => {
  const fold = value => ["darwin", "win32"].includes(process.platform) ? value.toLowerCase() : value;
  const part = relative(fold(root), fold(path));
  return part === "" || (part !== ".." && !part.startsWith(`..${sep}`) && !isAbsolute(part));
};

export async function canonicalPath(path) {
  const absolute = resolve(path);
  try { return await realpath(absolute); }
  catch (error) {
    if (!isMissing(error)) throw error;
    // realpath cannot resolve a dangling link; never treat that link as a new directory.
    const stat = await lstat(absolute).catch(failure => { if (!isMissing(failure)) throw failure; });
    if (stat?.isSymbolicLink()) throw new Error(`Refusing dangling symlink: ${absolute}`);
    return join(await canonicalPath(dirname(absolute)), basename(absolute));
  }
}

export async function assertIsolatedOutput(webRoot, outDir) {
  const web = await canonicalPath(webRoot);
  const output = await canonicalPath(outDir);
  const live = await canonicalPath(join(webRoot, "dist"));
  if (within(web, output) || within(output, web) || within(live, output) || within(output, live)) {
    throw new Error("Build output must be outside the web source tree and must not overlap live web/dist.");
  }
  return output;
}

export async function hashTree(root, {ignore = () => false} = {}) {
  const files = [];
  try { await lstat(root); }
  catch (error) {
    if (!isMissing(error)) throw error;
    return {exists: false, files: [], sha256: sha256("absent")};
  }
  async function visit(path, name) {
    if (ignore(path)) return;
    const stat = await lstat(path);
    if (stat.isSymbolicLink()) throw new Error(`Refusing symlink in manifest: ${path}`);
    if (stat.isDirectory()) {
      for (const child of (await readdir(path)).sort()) await visit(join(path, child), name ? `${name}/${child}` : child);
    } else if (stat.isFile()) {
      if (stat.nlink !== 1) throw new Error(`Refusing hard-linked artifact: ${path}`);
      files.push({path: name, bytes: stat.size, sha256: sha256(await readFile(path))});
    } else throw new Error(`Refusing non-regular artifact: ${path}`);
  }
  await visit(root, "");
  return {exists: true, files, sha256: sha256(JSON.stringify(files))};
}

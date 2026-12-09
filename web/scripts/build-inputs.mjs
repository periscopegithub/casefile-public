import { readdir } from "node:fs/promises";
import { join } from "node:path";
import { hashTree } from "./build-safety.mjs";

export async function hashBuildInputs(web) {
  const configs = (await readdir(web)).filter(name =>
    name.startsWith(".env") || /\.(json|yaml|ts|html)$/.test(name));
  const paths = [...new Set(["src", "scripts", "public", ...configs])].sort();
  const entries = await Promise.all(paths.map(async path => [path, await hashTree(join(web, path))]));
  return Object.fromEntries(entries);
}

import { randomUUID } from "node:crypto";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { assertIsolatedOutput, hashTree } from "./build-safety.mjs";

const webRoot = fileURLToPath(new URL("../", import.meta.url));
export const isolatedOutDir = join(tmpdir(), `harbor-ledger-build-${randomUUID()}`, "artifact");
let config;
const guard = async output => {
  await assertIsolatedOutput(webRoot, output);
  await hashTree(output);
};
export const releaseGuard = {
  name: "harbor-release-protection",
  apply: "build",
  enforce: "post",
  async configResolved(resolved) {
    config = resolved;
    await guard(resolve(config.root, config.build.outDir));
    const outputs = config.build.rollupOptions.output;
    for (const output of Array.isArray(outputs) ? outputs : outputs ? [outputs] : []) {
      if (output.dir) await guard(resolve(output.dir));
      if (output.file) await guard(resolve(output.file));
    }
  },
  async buildStart() { await guard(resolve(config.root, config.build.outDir)); },
  async generateBundle(output) {
    await guard(resolve(config.root, config.build.outDir));
    if (output.dir) await guard(resolve(output.dir));
    if (output.file) await guard(resolve(output.file));
  },
};

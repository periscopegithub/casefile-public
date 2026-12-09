import { fileURLToPath } from "node:url";
import { checkArtifact, verifyBuild } from "./build-verification.mjs";

const args = process.argv.slice(2);
if (args.length === 1 && args[0] === "--help") {
  console.log("pnpm run verify:build [--outDir <new directory outside web>] [--tests all|graph]\n"
    + "Typechecks, tests all src/scripts by default, and builds in isolation; hashes build inputs and live web/dist before/after.\n"
    + "Retains current backend source/locks and fails if they change during verification.\n"
    + "Only --tests all is eligible for release:deploy; --tests graph is focused verification.\n"
    + "pnpm run verify:build --check <tested-artifact.json> verifies the exact artifact without building or deploying.");
} else {
  try {
    if (args.length === 2 && args[0] === "--check") {
      const result = await checkArtifact(args[1]);
      console.log(`Tested artifact matches: ${result.outDir}\nTest scope: ${result.testScope}\nSHA-256: ${result.artifact.sha256}\nBackend snapshot SHA-256: ${result.backend.inventory.sha256}`);
    } else {
      const options = new Map();
      for (let index = 0; index < args.length; index += 2) {
        const key = args[index], value = args[index + 1];
        if (!["--outDir", "--tests"].includes(key) || !value || options.has(key)) {
          throw new Error("Expected --outDir <new directory>, --tests all|graph, --check <manifest>, or --help.");
        }
        options.set(key, value);
      }
      const result = await verifyBuild({webRoot: fileURLToPath(new URL("../", import.meta.url)),
        outDir: options.get("--outDir"), testScope: options.get("--tests") ?? "all"});
      console.log(`Verified artifact: ${result.outDir}\nManifest: ${result.manifestPath}\n`
        + `Retained backend: ${result.backend.snapshotDir}\nBackend SHA-256: ${result.backend.inventory.sha256}\n`
        + `Test scope: ${result.testScope}\nLive web/dist unchanged: ${result.liveDist.before.sha256}`);
    }
  } catch (error) {
    if (!(error instanceof Error)) throw error;
    console.error(error.message);
    process.exitCode = 1;
  }
}

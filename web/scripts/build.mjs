import { mkdir, mkdtemp, realpath, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { assertIsolatedOutput, hashTree, sameTree } from "./build-safety.mjs";
import { runCommand } from "./build-verification.mjs";

try {
  const args = process.argv.slice(2);
  if (args[0] === "--") args.shift();
  if (args.length && (args.length !== 2 || args[0] !== "--outDir" || !args[1])) {
    throw new Error("Usage: pnpm build [--outDir <new directory outside web>]");
  }
  const web = await realpath(fileURLToPath(new URL("../", import.meta.url)));
  if (args[1]) await assertIsolatedOutput(web, resolve(args[1]));
  const prefix = join(tmpdir(), "harbor-ledger-build-");
  await assertIsolatedOutput(web, prefix);
  const runDir = await mkdtemp(prefix);
  const output = await assertIsolatedOutput(web, args[1] ? resolve(args[1]) : join(runDir, "artifact"));
  await mkdir(output);
  const before = await hashTree(join(web, "dist"));
  let failure;
  try {
    runCommand(["exec", "tsc", "--noEmit"], web);
    runCommand(["exec", "vite", "build", "--outDir", output], web);
  } catch (error) { failure = error; }
  const after = await hashTree(join(web, "dist"));
  const unchanged = sameTree(before, after);
  const manifest = {schemaVersion: 1, status: failure || !unchanged ? "failed" : "built",
    outDir: output, webRoot: web, liveDist: {before, after, unchanged}, artifact: await hashTree(output)};
  await writeFile(join(runDir, "build-artifact.json"), JSON.stringify(manifest, null, 2), {flag: "wx"});
  if (failure) throw failure;
  if (!unchanged) throw new Error("Live web/dist changed during build.");
  console.log(`Isolated build: ${output}\nBuild manifest: ${join(runDir, "build-artifact.json")}\nUse verify:build for tested release evidence.`);
} catch (error) {
  if (!(error instanceof Error)) throw error;
  console.error(error.message);
  process.exitCode = 1;
}

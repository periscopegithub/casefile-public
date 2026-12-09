import { build } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { configDefaults } from "vitest/config";
import { startVitest } from "vitest/node";
import { realpath } from "node:fs/promises";
import { BuildConfig, ISOLATED_LAYOUT_SKIPS, regularJson, PreproductionError } from "./preproduction-contract.mjs";

const [action, sourceRoot, outDir, configPath] = process.argv.slice(2);
const root = await realpath(sourceRoot);
const config = BuildConfig.parse(await regularJson(configPath));
const define = {
  "import.meta.env.VITE_DEPLOYMENT_PROFILE": JSON.stringify("preproduction"),
  "import.meta.env.VITE_PREPRODUCTION_ORIGIN": JSON.stringify(config.publicOrigin),
  "import.meta.env.VITE_SUPABASE_URL": JSON.stringify(config.supabaseUrl),
  "import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY": JSON.stringify(config.supabasePublishableKey),
  "import.meta.env.VITE_CASEFILE_RELEASE_ID": JSON.stringify(config.releaseId),
};
if (action === "test") {
  const context = await startVitest("test", ["src"], {
    root, config: false, watch: false, fileParallelism: false,
    reporters: ["dot"], cache: false,
    // ISOLATED_LAYOUT_SKIPS need backend files outside web/; they run in the full `vitest run` gate.
    exclude: [...configDefaults.exclude, ...ISOLATED_LAYOUT_SKIPS],
  }, {root, configFile: false, envDir: false, define});
  if (!context) throw new PreproductionError("test-runner-unavailable");
  const failed = context.state.getFiles().some(file => file.result?.state === "fail")
    || context.state.getFiles().length === 0 || context.state.getUnhandledErrors().length > 0;
  await context.close();
  if (failed || process.exitCode) throw new PreproductionError("frontend-tests-failed");
} else if (action === "build") {
  await build({root, configFile: false, envDir: false, envPrefix: [], plugins: [react(), tailwindcss()], define,
    build: {outDir, emptyOutDir: false, sourcemap: false}});
} else throw new PreproductionError("unknown-child-action");

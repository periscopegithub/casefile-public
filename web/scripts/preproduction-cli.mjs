import { parseArgs } from "node:util";
import { buildFrontend } from "./preproduction-build.mjs";
import { packageFrontend } from "./preproduction-package.mjs";
import { PreproductionError } from "./preproduction-contract.mjs";

try {
  const {values, positionals} = parseArgs({allowPositionals: true, options: {
    manifest: {type: "string"}, destination: {type: "string"}, help: {type: "boolean"},
    "origin-secret-stdin": {type: "boolean"},
  }});
  if (values.help) {
    console.log("build --manifest ABS_PUBLIC_JSON --destination NEW_ABS_DIRECTORY\npackage --manifest ABS_TESTED_JSON --destination NEW_ABS_DIRECTORY --origin-secret-stdin\nNever deploys. All API routing secrets remain in private server routing config.");
  } else {
    if (positionals.length !== 1 || !values.manifest || !values.destination) throw new PreproductionError("explicit-arguments-required");
    if (positionals[0] === "build" && !values["origin-secret-stdin"]) {
      const result = await buildFrontend({configPath: values.manifest, destination: values.destination});
      console.log(`Verified artifact manifest: ${result.manifestPath}`);
    } else if (positionals[0] === "package" && values["origin-secret-stdin"]) {
      if (process.stdin.isTTY) throw new PreproductionError("secret-must-use-protected-stdin");
      let secret = "";
      for await (const chunk of process.stdin) {
        secret += chunk.toString("utf8");
        if (secret.length > 513) throw new PreproductionError("secret-length");
      }
      const result = await packageFrontend({manifestPath: values.manifest, destination: values.destination, secret: secret.replace(/\n$/, "")});
      console.log(`Packaged; not deployed: ${result.output}`);
    } else throw new PreproductionError("unsupported-command");
  }
} catch (error) {
  if (!(error instanceof Error)) throw error;
  console.error(error instanceof PreproductionError ? error.message : "Preproduction command rejected; inspect paths and manifest schema. No deployment attempted.");
  process.exitCode = 1;
}

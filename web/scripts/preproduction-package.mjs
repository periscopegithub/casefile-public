import { copyFile, mkdir, readFile, writeFile } from "node:fs/promises";
import { constants } from "node:fs";
import { dirname, join } from "node:path";
import { assetInventory, checkedArtifact, disjointDestination, PreproductionError } from "./preproduction-contract.mjs";
import { hashTree, sameTree, sha256 } from "./build-safety.mjs";
import { routing } from "./preproduction-routing.mjs";

export async function packageFrontend({manifestPath, destination, secret}) {
  const tested = await checkedArtifact(manifestPath);
  const configuration = routing(tested.config, secret);
  const root = await disjointDestination(destination, [manifestPath, tested.artifactRoot, tested.backend.snapshotDir]);
  for (const file of tested.artifact.files) {
    const content = await readFile(join(tested.artifactRoot, file.path));
    if (content.includes(secret) || /(?:sb_secret_[A-Za-z0-9_-]+|-----BEGIN [A-Z ]*PRIVATE KEY-----)/.test(content.toString("utf8"))) {
      throw new PreproductionError("sensitive-static-content");
    }
  }
  await mkdir(root, {mode: 0o700});
  const output = join(root, ".vercel/output");
  const staticRoot = join(output, "static");
  await mkdir(staticRoot, {recursive: true, mode: 0o700});
  for (const file of tested.artifact.files) {
    const target = join(staticRoot, file.path);
    await mkdir(dirname(target), {recursive: true});
    await copyFile(join(tested.artifactRoot, file.path), target, constants.COPYFILE_EXCL);
  }
  if (!sameTree(tested.artifact, await assetInventory(staticRoot))
      || !sameTree(tested.artifact, await assetInventory(tested.artifactRoot))) throw new PreproductionError("copy-changed");
  const configText = JSON.stringify(configuration, null, 2);
  await writeFile(join(output, "config.json"), configText, {flag: "wx", mode: 0o600});
  const receipt = {schemaVersion: 1, status: "packaged-not-deployed", sourceRevision: tested.config.sourceRevision, releaseId: tested.releaseId,
    artifact: tested.artifact, routingSha256: sha256(configText), manifestSha256: sha256(await readFile(manifestPath)),
    packageInventory: await hashTree(output)};
  await writeFile(join(root, "package-receipt.json"), JSON.stringify(receipt, null, 2), {flag: "wx", mode: 0o600});
  return {output, receipt};
}

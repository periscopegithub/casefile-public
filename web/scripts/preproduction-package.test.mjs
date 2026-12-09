import { afterEach, describe, expect, it } from "vitest";
import { mkdtemp, mkdir, readFile, rm, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { randomBytes } from "node:crypto";
import { hashTree } from "./build-safety.mjs";
import { releaseIdentity } from "./preproduction-contract.mjs";

const roots = [];
afterEach(async () => { await Promise.all(roots.splice(0).map(root => rm(root, {recursive: true, force: true}))); });
const publicConfig = () => ({schemaVersion: 1, sourceRevision: "a".repeat(40),
  publicOrigin: "https://casefile.test.invalid", upstreamOrigin: "https://origin.test.invalid",
  supabaseUrl: "https://identity.test.invalid", supabasePublishableKey: `sb_publishable_${randomBytes(24).toString("hex")}`});

async function fixture() {
  const root = await mkdtemp(join(tmpdir(), "casefile-preproduction-test-"));
  roots.push(root);
  const artifact = join(root, "artifact");
  await mkdir(join(artifact, "assets"), {recursive: true});
  await writeFile(join(artifact, "index.html"), '<script type="module" src="/assets/main.js"></script>');
  await writeFile(join(artifact, "assets/main.js"), 'document.title="preproduction";');
  const config = publicConfig();
  const backendRoot = join(root, "backend");
  await mkdir(join(backendRoot, "src"), {recursive: true});
  await writeFile(join(backendRoot, "src/backend.py"), "release = 1\n");
  const tested = {schemaVersion: 1, status: "verified-preproduction", config,
    artifactRoot: artifact, artifact: await hashTree(artifact),
    checks: ["typecheck", "frontend-tests", "artifact-http"],
    source: {sha256: "b".repeat(64)}, tools: {sha256: "c".repeat(64)},
    backend: {snapshotDir: backendRoot, inventory: await hashTree(backendRoot)}};
  tested.releaseId = releaseIdentity(tested);
  const manifest = join(root, "tested.json");
  await writeFile(manifest, JSON.stringify(tested));
  return {root, artifact, config, manifest, tested};
}

describe("preproduction packaging", () => {
  it("copies exact tested assets and keeps secret outside static output", async () => {
    const f = await fixture();
    const { packageFrontend } = await import("./preproduction-package.mjs");
    const secret = randomBytes(32).toString("hex");
    const result = await packageFrontend({manifestPath: f.manifest, destination: join(f.root, "package"), secret});
    expect(await hashTree(join(result.output, "static"))).toEqual(f.tested.artifact);
    const routing = JSON.parse(await readFile(join(result.output, "config.json"), "utf8"));
    expect(routing.version).toBe(3);
    expect(JSON.stringify(routing)).toContain(secret);
    expect(await readFile(join(result.output, "static/assets/main.js"), "utf8")).not.toContain(secret);
  });

  it("rejects modified assets after verification", async () => {
    const f = await fixture();
    await writeFile(join(f.artifact, "assets/main.js"), "changed");
    const { packageFrontend } = await import("./preproduction-package.mjs");
    await expect(packageFrontend({manifestPath: f.manifest, destination: join(f.root, "package"), secret: randomBytes(32).toString("hex")})).rejects.toThrow();
  });

  it("allows the SDK's secret-key prefix detector without a key value", async () => {
    const f = await fixture();
    await writeFile(join(f.artifact, "assets/main.js"), 'const isSecret = value => value.startsWith("sb_secret_");');
    f.tested.artifact = await hashTree(f.artifact);
    await writeFile(f.manifest, JSON.stringify(f.tested));
    const { packageFrontend } = await import("./preproduction-package.mjs");
    const result = await packageFrontend({manifestPath: f.manifest, destination: join(f.root, "package"), secret: randomBytes(32).toString("hex")});
    expect(await hashTree(join(result.output, "static"))).toEqual(f.tested.artifact);
  });

  it.each(["supabase", "private-key", "origin"])("rejects embedded %s secrets", async kind => {
    const f = await fixture();
    const secret = randomBytes(32).toString("hex");
    const value = kind === "supabase" ? `sb_secret_${randomBytes(24).toString("hex")}`
      : kind === "private-key" ? "-----BEGIN PRIVATE KEY-----" : secret;
    await writeFile(join(f.artifact, "assets/main.js"), `const forbidden = ${JSON.stringify(value)};`);
    f.tested.artifact = await hashTree(f.artifact);
    await writeFile(f.manifest, JSON.stringify(f.tested));
    const { packageFrontend } = await import("./preproduction-package.mjs");
    await expect(packageFrontend({manifestPath: f.manifest, destination: join(f.root, "package"), secret})).rejects.toThrow("sensitive-static-content");
  });

  it("rejects a backend snapshot changed after release binding", async () => {
    const f = await fixture();
    await writeFile(join(f.tested.backend.snapshotDir, "src/backend.py"), "changed\n");
    const { packageFrontend } = await import("./preproduction-package.mjs");
    await expect(packageFrontend({manifestPath: f.manifest, destination: join(f.root, "package"), secret: randomBytes(32).toString("hex")})).rejects.toThrow("backend-changed");
  });

  it("rejects public configuration changed after release binding", async () => {
    const f = await fixture();
    f.tested.config.publicOrigin = "https://different.test.invalid";
    await writeFile(f.manifest, JSON.stringify(f.tested));
    const { packageFrontend } = await import("./preproduction-package.mjs");
    await expect(packageFrontend({manifestPath: f.manifest, destination: join(f.root, "package"), secret: randomBytes(32).toString("hex")})).rejects.toThrow("release-binding");
  });

  it.each([".env", "assets/private.map", "api/status.json", "../escape.js"])("rejects unsafe inventory path %s", async name => {
    const f = await fixture();
    f.tested.artifact.files.push({path: name, bytes: 0, sha256: "d".repeat(64)});
    await writeFile(f.manifest, JSON.stringify(f.tested));
    const { packageFrontend } = await import("./preproduction-package.mjs");
    await expect(packageFrontend({manifestPath: f.manifest, destination: join(f.root, "package"), secret: randomBytes(32).toString("hex")})).rejects.toThrow();
  });

  it("rejects symlink artifacts", async () => {
    const f = await fixture();
    await symlink(join(f.artifact, "index.html"), join(f.artifact, "assets/linked.js"));
    const { packageFrontend } = await import("./preproduction-package.mjs");
    await expect(packageFrontend({manifestPath: f.manifest, destination: join(f.root, "package"), secret: randomBytes(32).toString("hex")})).rejects.toThrow();
  });

  it("refuses output overlapping inputs or existing directories", async () => {
    const f = await fixture();
    const { packageFrontend } = await import("./preproduction-package.mjs");
    await expect(packageFrontend({manifestPath: f.manifest, destination: f.root, secret: randomBytes(32).toString("hex")})).rejects.toThrow();
    await expect(packageFrontend({manifestPath: f.manifest, destination: join(f.artifact, "package"), secret: randomBytes(32).toString("hex")})).rejects.toThrow();
  });

  it.each([null, {}, {schemaVersion: 1, status: "built"}])("rejects incomplete verification evidence", async value => {
    const f = await fixture();
    await writeFile(f.manifest, JSON.stringify(value));
    const { packageFrontend } = await import("./preproduction-package.mjs");
    await expect(packageFrontend({manifestPath: f.manifest, destination: join(f.root, "package"), secret: randomBytes(32).toString("hex")})).rejects.toThrow();
  });
});

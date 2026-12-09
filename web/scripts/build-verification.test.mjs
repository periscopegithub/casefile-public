import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mkdir, mkdtemp, readFile, readdir, realpath, rm, stat, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { assertIsolatedOutput, checkArtifact, hashTree, verificationCommands, verifyBuild } from "./build-verification.mjs";

let root;
let web;
beforeEach(async () => {
  root = await realpath(await mkdtemp(join(tmpdir(), "harbor-build-test-")));
  web = join(root, "web");
  await mkdir(join(web, "dist"), {recursive: true});
  await writeFile(join(web, "dist", "index.html"), "LIVE ASSETS");
  await mkdir(join(root, "src"));
  await writeFile(join(root, "src/app.py"), "BACKEND");
  for (const path of ["pyproject.toml", "uv.lock", "web/package.json", "web/pnpm-lock.yaml"]) {
    await writeFile(join(root, path), `fixture ${path}`);
  }
});
afterEach(async () => { await rm(root, {recursive: true, force: true}); });

const fixtureBuild = async (args, cwd) => {
  expect(cwd).toBe(web);
  if (args[1] === "vite") await writeFile(join(args[4], "index.html"), "TESTED ARTIFACT");
};
const options = () => ({webRoot: web, evidenceParent: root, run: fixtureBuild});

describe("isolated verification safeguards", () => {
  it.each(["dist", "dist/child", "dist/../dist/child", ".", "..", "src/output"])("rejects overlapping output %s before commands run", async suffix => {
    const run = vi.fn();
    await expect(verifyBuild({...options(), run, outDir: join(web, suffix)})).rejects.toThrow("outside");
    expect(run).not.toHaveBeenCalled();
    expect(await readFile(join(web, "dist", "index.html"), "utf8")).toBe("LIVE ASSETS");
  });

  it("rejects an outside symlink into live assets", async () => {
    const alias = join(root, "alias");
    await symlink(join(web, "dist"), alias);
    await expect(assertIsolatedOutput(web, join(alias, "nested/output"))).rejects.toThrow("overlap");
  });

  it("rejects the physical target of a symlinked live dist", async () => {
    const otherWeb = join(root, "other-web");
    await mkdir(otherWeb);
    await symlink(join(web, "dist"), join(otherWeb, "dist"));
    await expect(assertIsolatedOutput(otherWeb, join(web, "dist", "child"))).rejects.toThrow("overlap");
  });

  it("refuses any existing output so a prior artifact cannot be overwritten", async () => {
    const output = join(root, "existing");
    await mkdir(output);
    const run = vi.fn();
    await expect(verifyBuild({...options(), run, outDir: output})).rejects.toThrow("EEXIST");
    expect(run).not.toHaveBeenCalled();
  });

  it("runs separate typecheck, tests and Vite commands and persists exact hashes", async () => {
    const before = await hashTree(join(web, "dist"));
    const run = vi.fn(fixtureBuild);
    const result = await verifyBuild({...options(), run});
    expect(run.mock.calls.map(call => call[0])).toEqual([
      ["exec", "tsc", "--noEmit"],
      ["exec", "vitest", "run", "src", "scripts"],
      ["exec", "vite", "build", "--outDir", result.outDir],
    ]);
    expect(result.liveDist).toEqual({before, after: before, unchanged: true});
    expect(result.artifact.files[0].path).toBe("index.html");
    expect((await checkArtifact(result.manifestPath)).artifact).toEqual(result.artifact);
  });

  it("detects additions, removals and content changes to the tested artifact", async () => {
    const result = await verifyBuild(options());
    await writeFile(join(result.outDir, "extra.js"), "changed");
    await expect(checkArtifact(result.manifestPath)).rejects.toThrow("does not match");
    await rm(join(result.outDir, "extra.js"));
    await writeFile(join(result.outDir, "index.html"), "different");
    await expect(checkArtifact(result.manifestPath)).rejects.toThrow("does not match");
    await rm(join(result.outDir, "index.html"));
    await expect(checkArtifact(result.manifestPath)).rejects.toThrow("does not match");
  });

  it("checks live hashes and records failure when typecheck fails before Vite", async () => {
    const run = vi.fn(() => {throw new Error("typecheck failed");});
    await expect(verifyBuild({...options(), run})).rejects.toThrow("Verification failed");
    const directory = (await readdir(root)).find(name => name.startsWith("harbor-ledger-verify-"));
    const manifestPath = join(root, directory, "tested-artifact.json");
    const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
    expect(manifest).toMatchObject({status: "failed", liveDist: {unchanged: true}, commands: []});
    expect(run).toHaveBeenCalledTimes(1);
    await expect(checkArtifact(manifestPath)).rejects.toThrow("Not a successful");
  });

  it("fails verification if another process changes the fixture's live assets", async () => {
    const run = async (args, cwd) => {
      await fixtureBuild(args, cwd);
      if (args[1] === "vite") await writeFile(join(web, "dist", "index.html"), "EXTERNAL CHANGE");
    };
    await expect(verifyBuild({...options(), run})).rejects.toThrow("Live web/dist changed");
  });

  it("rejects symlinked artifacts instead of hashing files outside the artifact", async () => {
    const result = await verifyBuild(options());
    await symlink(join(web, "dist", "index.html"), join(result.outDir, "linked.html"));
    await expect(checkArtifact(result.manifestPath)).rejects.toThrow("symlink");
  });

  it("records explicit graph-only coverage while still typechecking the whole project", async () => {
    const run = vi.fn(fixtureBuild);
    const result = await verifyBuild({...options(), run, testScope: "graph"});
    expect(result.testScope).toBe("graph");
    expect(run.mock.calls[0][0]).toEqual(["exec", "tsc", "--noEmit"]);
    expect(run.mock.calls[1][0]).toEqual(["exec", "vitest", "run", "src/graph/GraphCanvas.browser.test.ts",
      "src/graph/GraphCommands.test.ts", "src/graph/GraphPath.browser.test.ts",
      "src/graph/GraphProposals.browser.test.ts", "src/graph/GraphViews.browser.test.ts",
      "src/graph/graphApi.test.ts", "src/graph/graphDraw.test.ts", "src/graph/graphHook.build.test.ts",
      "src/graph/graphHook.test.ts", "src/graph/graphModel.test.ts", "src/graph/graphView.test.ts",
      "src/graph/iconCache.test.ts", "scripts/build-verification.test.mjs"]);
    expect((await checkArtifact(result.manifestPath)).testScope).toBe("graph");
  });

  it.each(verificationCommands("graph", "/unused-output")[1].slice(3))(
    "requires quick-test path %s to exist as a file so Vitest cannot silently miss it", async path => {
      const file = new URL(`../${path}`, import.meta.url);
      await expect(stat(file).then(info => info.isFile()), path).resolves.toBe(true);
    });

  it("rejects unknown test scopes before running commands", async () => {
    const run = vi.fn();
    await expect(verifyBuild({...options(), run, testScope: "none"})).rejects.toThrow("Test scope");
    expect(run).not.toHaveBeenCalled();
  });

  it("records failure if backend source changes during frontend verification", async () => {
    // Given a backend edit between tests and artifact creation.
    const run = async (args, cwd) => {
      await fixtureBuild(args, cwd);
      if (args[1] === "vitest") await writeFile(join(root, "src/app.py"), "EDIT DURING TESTS");
    };
    // When verifying, then no successful source/artifact manifest is issued.
    await expect(verifyBuild({...options(), run})).rejects.toThrow("Verification failed");
  });

  it("rejects tampering with the backend snapshot retained by verification", async () => {
    // Given a successful verification followed by snapshot tampering.
    const result = await verifyBuild(options());
    await writeFile(join(result.backend.snapshotDir, "uv.lock"), "TAMPERED LOCK");
    // When checking the artifact, then its retained backend must also match.
    await expect(checkArtifact(result.manifestPath)).rejects.toThrow("backend snapshot");
  });
});

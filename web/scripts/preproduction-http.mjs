import { createServer, get } from "node:http";
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { once } from "node:events";
import { assetInventory, PreproductionError } from "./preproduction-contract.mjs";
import { sha256 } from "./build-safety.mjs";

export async function verifyArtifactHttp(root) {
  const inventory = await assetInventory(root);
  const allowed = new Map(inventory.files.map(file => [`/${file.path}`, file]));
  const html = await readFile(join(root, "index.html"), "utf8");
  for (const match of html.matchAll(/(?:src|href)=["']([^"']+)["']/g)) {
    if (!allowed.has(match[1])) throw new PreproductionError("index-asset-reference");
  }
  const server = createServer(async (request, response) => {
    const file = allowed.get(request.url === "/" ? "/index.html" : request.url);
    response.setHeader("Cache-Control", "no-store");
    if (!file) { response.writeHead(404); response.end(); return; }
    response.end(await readFile(join(root, file.path)));
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  try {
    const address = server.address();
    if (!address || typeof address === "string") throw new PreproductionError("test-listener");
    for (const path of [...allowed.keys(), "/api/missing"]) {
      const result = await new Promise((resolve, reject) => {
        const request = get({hostname: "127.0.0.1", port: address.port, path}, response => {
          const chunks = [];
          response.on("data", chunk => chunks.push(chunk));
          response.on("end", () => resolve({status: response.statusCode, bytes: Buffer.concat(chunks)}));
          response.on("error", reject);
        });
        request.setTimeout(5000, () => request.destroy(new PreproductionError("artifact-timeout")));
        request.on("error", reject);
      });
      const expected = allowed.get(path);
      if (expected ? result.status !== 200 || sha256(result.bytes) !== expected.sha256 : result.status !== 404) {
        throw new PreproductionError("artifact-http-check");
      }
    }
  } finally {
    await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()));
  }
}

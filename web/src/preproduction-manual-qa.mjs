import { createServer } from "node:http";
import { randomUUID } from "node:crypto";
import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { build } from "vite";

const root = fileURLToPath(new URL("../", import.meta.url));
const releaseId = "a".repeat(64);
const bundle = await build({ root, configFile: false, envDir: false, logLevel: "error", plugins: [react(), tailwindcss()],
  define: { "import.meta.env.VITE_CASEFILE_RELEASE_ID": JSON.stringify(releaseId) },
  build: { write: false, minify: false,
    rollupOptions: { input: `${root}/src/main.tsx`, output: { inlineDynamicImports: true } } } });
if (!("output" in bundle)) throw new TypeError("Expected an in-memory bundle");
const script = bundle.output.filter(item => item.type === "chunk").map(item => item.code).join("\n");
const styles = bundle.output.filter(item => item.type === "asset" && item.fileName.endsWith(".css")).map(item => String(item.source)).join("\n");
const operations = new Map();
const identities = new Map();
const attempts = new Map();
let generation = 1;
let submissions = 0;
let pollUnavailable = false;
let origin = "";
let model = "model-a";
let effort = "high";

function operationView(operation) {
  return { id: operation.id, status: operation.status, error: operation.error };
}
function controlPanel() {
  const actions = ["running", "completed", "failed", "cancelled", "generation", "offline", "online"];
  return `<!doctype html><html lang="en"><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Mock auth/inference QA controls</title>
    <body><h1>Mock external auth and inference</h1><p>No backend or provider is contacted. Use fake passwords only.</p>
    <p><a href="/" target="_blank">Open Ontograph console</a> · Generation ${generation} · POST submissions ${submissions} · Poll unavailable: ${pollUnavailable}</p>
    ${actions.map(action => `<form method="post" action="/__qa/state?next=${action}" style="display:inline"><button>${action}</button></form>`).join(" ")}
    <p>Running/completed/failed/cancelled affects existing operations. Generation invalidates prior operations. Offline/online affects operation polling only.</p>
    <ul>${[...operations.values()].map(operation => `<li>${operation.id} · ${operation.account} · ${operation.generation} · ${operation.status}</li>`).join("")}</ul>
    <p><a href="/__qa">Refresh controls and counters</a></p></body></html>`;
}
const server = createServer(async (request, response) => {
  const send = (body, status = 200, type = "application/json") => {
    response.writeHead(status, { "Content-Type": type, "Cache-Control": "no-store",
      "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:" });
    response.end(type === "application/json" ? JSON.stringify(body) : body);
  };
  try {
    const url = new URL(request.url ?? "/", origin);
    if (url.pathname === "/") return send('<!doctype html><html class="dark" lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>MOCK auth/inference · Ontograph QA</title><link rel="stylesheet" href="/qa.css"></head><body><aside>MOCK EXTERNAL AUTH AND INFERENCE · <a href="/__qa" target="_blank">QA controls</a> · Use fake passwords only.</aside><div id="root"></div><script type="module" src="/qa.js"></script></body></html>', 200, "text/html");
    if (url.pathname === "/qa.js") return send(script, 200, "text/javascript");
    if (url.pathname === "/qa.css") return send(styles, 200, "text/css");
    if (url.pathname === "/favicon.ico") return send("", 204, "text/plain");
    if (url.pathname === "/__qa") return send(controlPanel(), 200, "text/html");
    if (url.pathname === "/__qa/state" && request.method === "POST") {
      const next = url.searchParams.get("next");
      if (next === "generation") generation += 1;
      else if (next === "offline" || next === "online") pollUnavailable = next === "offline";
      else if (["running", "completed", "failed", "cancelled"].includes(next)) {
        for (const operation of operations.values()) { operation.status = next; operation.error = next === "failed" ? "Mock interrupted inference; explicitly start a new attempt." : null; }
      }
      response.writeHead(303, { Location: "/__qa" }); return response.end();
    }
    let input = "";
    for await (const chunk of request) { input += chunk; if (input.length > 8192) return send({ detail: "QA request too large" }, 413); }
    const body = input ? JSON.parse(input) : {};
    if (url.pathname === "/auth/v1/token" && request.method === "POST") {
      const account = body.email === "admin-two@example.test" ? "qa-admin-two" : "qa-admin-one";
      const token = `mock-${randomUUID()}`; identities.set(token, account);
      return send({ access_token: token, token_type: "bearer", expires_in: 3600, refresh_token: "mock-unused",
        user: { id: account, aud: "authenticated", email: `${account}@example.test` } });
    }
    if (url.pathname === "/api/config") return send({ auth_mode: "supabase", supabase_url: origin,
      supabase_publishable_key: "mock-public-key", ai_available: false, deployment_profile: "preproduction_console", connection_console_url: `${origin}/`, release_id: releaseId });
    if (url.pathname.startsWith("/api/") && request.method === "POST" && request.headers["x-casefile-release"] !== releaseId)
      return send({ detail: "Mock release mismatch" }, 409);
    const account = identities.get(request.headers.authorization?.replace(/^Bearer /, ""));
    if (!account) return send({ detail: "Sign in with a simulated QA identity." }, 401);
    if (url.pathname === "/api/session") return send({ user: { staff_id: account, display_name: account, is_admin: false },
      team: { id: "T0001", label: "Head office Global Global (T0001)", function: "read_approve" }, ai_admin: true });
    if (url.pathname === "/api/personal-ai/status") return send({ enabled: true, connected: true,
      ready: [...operations.values()].some(operation => operation.generation === String(generation) && operation.status === "completed"),
      model, generation: String(generation), error: null, effort, supported_efforts: ["model_default", "high"], tested_effort: null,
      time_budget_seconds: 300, capability_registry_version: "mock-v1", can_manage: true, connection_mode: "local",
      connection_console_url: `${origin}/`, asynchronous_tests: true, queued: 0, running: 0 });
    if (url.pathname === "/api/personal-ai/models") return send(["model-a", "model-b"].map(slug => ({ slug, display_name: slug, supported_efforts: ["model_default", "high"] })));
    if (url.pathname === "/api/personal-ai/admin/events") return send([]);
    if (url.pathname === "/api/personal-ai/admin/usage") return send({ today: [], last_7_days: [] });
    if (url.pathname === "/api/personal-ai/tests" && request.method === "POST") {
      submissions += 1;
      const key = JSON.stringify([account, body.expected_generation, body.idempotency_key]);
      const existing = attempts.get(key);
      if (existing) return send(operationView(existing));
      if (body.expected_generation !== String(generation)) return send({ detail: "Mock stale generation" }, 409);
      const operation = { id: randomUUID(), account, generation: String(generation), status: "queued", error: null };
      operations.set(operation.id, operation); attempts.set(key, operation); return send(operationView(operation), 202);
    }
    const match = /^\/api\/personal-ai\/tests\/([^/]+)(\/cancel)?$/.exec(url.pathname);
    if (match) {
      const operation = operations.get(match[1]);
      if (!operation || operation.account !== account) return send({ detail: "Mock operation unavailable" }, 404);
      if (match[2] && request.method === "POST") operation.status = "cancelled";
      else if (pollUnavailable) return send({ detail: "Mock polling interruption" }, 503);
      return send(operationView(operation));
    }
    if (["/api/personal-ai/model", "/api/personal-ai/effort"].includes(url.pathname) && request.method === "POST") {
      generation += 1; if (body.model) model = body.model; if (body.effort) effort = body.effort; return send({});
    }
    return send({ detail: "Not provided by this mock harness. No real service was contacted." }, 404);
  } catch (error) { send({ detail: error instanceof Error ? error.message : "Mock harness request failed" }, 400); }
});
server.listen(0, "127.0.0.1", () => {
  const address = server.address();
  if (!address || typeof address === "string") throw new TypeError("Expected a loopback port");
  origin = `http://127.0.0.1:${address.port}`;
  console.log(`Mock external auth/inference only.\nConsole: ${origin}/\nControls: ${origin}/__qa\nSign in: admin-one@example.test or admin-two@example.test; any fake password.\nStop: Ctrl-C. No .env, backend, provider, or default build assets used.`);
});
const stop = () => { server.closeAllConnections(); server.close(); };
process.on("SIGINT", stop); process.on("SIGTERM", stop);

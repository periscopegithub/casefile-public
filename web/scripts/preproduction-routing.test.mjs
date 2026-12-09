import { describe, expect, it } from "vitest";
import { randomBytes } from "node:crypto";
import { routing } from "./preproduction-routing.mjs";

const secret = randomBytes(32).toString("hex");
const config = {schemaVersion: 1, sourceRevision: "a".repeat(40),
  publicOrigin: "https://casefile.test.invalid", upstreamOrigin: "https://origin.test.invalid",
  supabaseUrl: "https://identity.test.invalid", supabasePublishableKey: `sb_publishable_${randomBytes(24).toString("hex")}`};

function route(path, host = "casefile.test.invalid") {
  const headers = {"x-origin-secret": "forged-browser-value", authorization: "Bearer identity-one"};
  for (const candidate of routing(config, secret).routes) {
    if (!candidate.src || !new RegExp(candidate.src, candidate.caseSensitive === false ? "i" : "").test(path)) continue;
    if (candidate.missing?.some(condition => condition.value.eq === host)) continue;
    if (candidate.continue) continue;
    for (const transform of candidate.transforms ?? []) {
      if (transform.type === "request.headers" && transform.op === "set") headers[transform.target.key] = transform.args;
    }
    return {candidate, headers};
  }
  throw new Error("No terminal route");
}

describe("preproduction Vercel route contract", () => {
  it.each(["connect", "callback", "test", "sync"])("blocks public %s", endpoint => {
    expect(route(`/api/personal-ai/${endpoint}`).candidate.status).toBe(404);
    expect(route(`/api/personal-ai/${endpoint}/`).candidate.status).toBe(404);
  });
  it.each(["/api", "/api/missing", "/api/personal-ai/test-operations", "/api/personal-ai/status"])("terminates %s at private upstream without SPA fallback", path => {
    const result = route(path);
    expect(result.candidate.dest).toBe("https://origin.test.invalid$1");
    expect(result.candidate.continue).not.toBe(true);
    expect(result.candidate.headers["Cache-Control"]).toBe("private, no-store, max-age=0");
    expect(result.candidate.headers["Vercel-CDN-Cache-Control"]).toBe("no-store");
    expect(result.headers["x-origin-secret"]).toBe(secret);
    expect(result.headers.authorization).toBe("Bearer identity-one");
  });
  it.each(["branch-preview.vercel.app", "casefile.test.invalid.attacker.invalid", ""])("blocks nonstable hostname %s", hostname => {
    expect(route("/api/cases", hostname).candidate.status).toBe(404);
  });
  it.each(["/api/personal-ai/%63onnect", "//api/personal-ai/connect", "/api%2fpersonal-ai/callback", "/api/../%63onnect", "/api/personal-ai/../personal-ai/connect"])("rejects ambiguous encoded path %s", path => {
    expect(route(path).candidate.status).toBe(400);
  });
  it("allows blob: images and keeps every other CSP directive unchanged", () => {
    const page = routing(config, secret).routes.find(candidate => candidate.continue === true);
    expect(page.headers["Content-Security-Policy"]).toBe("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
      + "img-src 'self' data: blob:; connect-src 'self' https://identity.test.invalid; frame-ancestors 'none'; base-uri 'self'; object-src 'none'");
  });
  // Known limit: any path containing % is rejected, even an otherwise harmless encoded one.
  it.each(["/graph%20view", "/assets/index%2Fx.js", "/%"])("rejects every path containing %% (%s)", path => {
    expect(route(path).candidate.status).toBe(400);
  });
});

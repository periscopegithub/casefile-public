import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "./api/client";
import { configSchema } from "./api/contracts";
import { releaseMatches } from "./release";

const artifact = "a".repeat(64);
const backend = "b".repeat(64);
const NativeRequest = Request;
afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals(); });
describe("compiled release identity", () => {
  it("sends the compiled identity, never the different public-config identity", async () => {
    vi.stubEnv("VITE_CASEFILE_RELEASE_ID", artifact);
    const headers: Headers[] = [];
    vi.stubGlobal("Request", class extends NativeRequest {
      constructor(input: RequestInfo | URL, init?: RequestInit) { super(typeof input === "string" ? new URL(input, "https://casefile.test") : input, init); }
    });
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => { headers.push(request.headers); return new Response("{}"); }));
    expect(releaseMatches({ deployment_profile: "preproduction", release_id: backend })).toBe(false);
    await api("mock-token").post("personal-ai/tests", { json: {} });
    expect(headers[0]?.get("X-Casefile-Release")).toBe(artifact);
    expect(headers[0]?.get("Authorization")).toBe("Bearer mock-token");
  });
  it.each(["preproduction", "preproduction_console"] as const)("requires a matching compiled identity for %s", profile => {
    vi.stubEnv("VITE_CASEFILE_RELEASE_ID", artifact);
    expect(releaseMatches({ deployment_profile: profile, release_id: artifact })).toBe(true);
    expect(releaseMatches({ deployment_profile: profile, release_id: null })).toBe(false);
    vi.stubEnv("VITE_CASEFILE_RELEASE_ID", "");
    expect(releaseMatches({ deployment_profile: profile, release_id: artifact })).toBe(false);
  });
  it("leaves ordinary local requests and legacy config unchanged", async () => {
    vi.stubEnv("VITE_CASEFILE_RELEASE_ID", "");
    const config = configSchema.parse({ auth_mode: "development", supabase_url: "", supabase_publishable_key: "", ai_available: false });
    expect(config.release_id).toBeNull(); expect(releaseMatches(config)).toBe(true);
    vi.stubGlobal("Request", class extends NativeRequest {
      constructor(input: RequestInfo | URL, init?: RequestInit) { super(typeof input === "string" ? new URL(input, "http://127.0.0.1") : input, init); }
    });
    const fetch = vi.fn(async (request: Request) => { expect(request.headers.has("X-Casefile-Release")).toBe(false); return new Response("{}"); });
    vi.stubGlobal("fetch", fetch); await api("").post("local"); expect(fetch).toHaveBeenCalledOnce();
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { authorizeURLSchema, personalLocationAllowed, PersonalAISession } from "./personalAI";
import type { PersonalStatus } from "./personalAI";

const disconnected: PersonalStatus = { enabled: true, connected: false, ready: false, model: null, generation: "g1", error: null,
  effort: "model_default", supported_efforts: ["model_default", "high"], tested_effort: null,
  time_budget_seconds: 120, capability_registry_version: "personal-reasoning-20261001-v1" };
const connected = { ...disconnected, connected: true, model: "model-a", generation: "g2" };
const ready = { ...connected, ready: true };
const models = [{ slug: "model-a", display_name: "Model A", supported_efforts: ["model_default"] },
  { slug: "model-b", display_name: "Model B", supported_efforts: ["model_default"] }];
const NativeRequest = Request;
const sessions: PersonalAISession[] = [];
function session(manage = true) { const value = new PersonalAISession("workspace-token", { manage }); sessions.push(value); return value; }
function reply(body: unknown, status = 200) { return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }); }
beforeEach(() => vi.stubGlobal("Request", class extends NativeRequest {
  constructor(input: RequestInfo | URL, init?: RequestInit) { super(typeof input === "string" ? new URL(input, "http://127.0.0.1") : input, init); }
}));
afterEach(() => { sessions.splice(0).forEach(value => value.stop()); vi.unstubAllGlobals(); vi.useRealTimers(); });

describe("Personal AI connection boundary", () => {
  it("pins explicit effort changes to the selected model and generation", async () => {
    let status: PersonalStatus = ready;
    const writes: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      if (request.method === "POST") {
        writes.push(await request.json());
        status = { ...status, effort: "high", time_budget_seconds: 300, ready: false, generation: "g3" };
      }
      return reply(request.url.endsWith("/models") ? models : status);
    }));
    const connection = session(); await connection.start(); await connection.setEffort("high");
    expect(writes).toEqual([{ model: "model-a", effort: "high", expected_generation: "g2" }]);
    expect(connection.snapshot().status).toMatchObject({ effort: "high", ready: false, time_budget_seconds: 300 });
  });
  it("lets an explicit high-effort connection test run beyond the old browser timeout", async () => {
    vi.useFakeTimers();
    const status: PersonalStatus = { ...connected, effort: "high", time_budget_seconds: 300 };
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      if (request.method === "POST") await new Promise(resolve => setTimeout(resolve, 40000));
      return reply(request.url.endsWith("/models") ? models : status);
    }));
    const connection = session(); await connection.start();
    const testing = connection.action("test");
    await vi.advanceTimersByTimeAsync(40001); await testing;
    expect(connection.snapshot().error).toBe("");
    expect(connection.snapshot().notice).toBe("Connection test completed.");
  });
  it.each(["javascript:alert(1)", "http://auth.openai.com/login", "https://auth.openai.com.evil.test/", "https://user@auth.openai.com/", "https://auth.openai.com:444/", "https://example.com/"])("rejects untrusted authorization URL %s", url => {
    expect(authorizeURLSchema.safeParse(url).success).toBe(false);
  });
  it("accepts only the trusted HTTPS authorization origin", () => {
    expect(authorizeURLSchema.parse("https://auth.openai.com/oauth/authorize?state=opaque")).toBe("https://auth.openai.com/oauth/authorize?state=opaque");
    expect(personalLocationAllowed({ protocol: "http:", hostname: "127.0.0.1" })).toBe(true);
    for (const location of [{ protocol: "https:", hostname: "127.0.0.1" }, { protocol: "http:", hostname: "localhost" }, { protocol: "http:", hostname: "0.0.0.0" }])
      expect(personalLocationAllowed(location)).toBe(false);
  });
  it("keeps a disconnected status usable without fetching authenticated models", async () => {
    const fetcher = vi.fn(async () => reply(disconnected)); vi.stubGlobal("fetch", fetcher);
    const connection = session(); await connection.start();
    expect(connection.snapshot().status).toEqual(disconnected);
    expect(fetcher).toHaveBeenCalledOnce();
  });
  it("never fetches the administrator's model catalog for a member", async () => {
    const fetcher = vi.fn(async () => reply({ ...ready, can_manage: false })); vi.stubGlobal("fetch", fetcher);
    const connection = session(false); await connection.start();
    expect(connection.snapshot().status?.ready).toBe(true);
    expect(fetcher).toHaveBeenCalledOnce();
  });
  it("prepares an authorization link without navigating, then polls callback readiness", async () => {
    vi.useFakeTimers(); let status: PersonalStatus = disconnected;
    const open = vi.fn(); vi.stubGlobal("open", open);
    const fetcher = vi.fn(async (request: Request) => {
      if (request.method === "POST") { expect(await request.json()).toEqual({}); return reply({ authorize_url: "https://auth.openai.com/oauth/authorize" }); }
      return reply(request.url.endsWith("/models") ? models : status);
    }); vi.stubGlobal("fetch", fetcher);
    const connection = session(); await connection.start(); await connection.action("connect");
    expect(connection.snapshot().authorizeURL).toBe("https://auth.openai.com/oauth/authorize");
    expect(open).not.toHaveBeenCalled();
    status = ready;
    await vi.advanceTimersByTimeAsync(3000);
    expect(connection.snapshot().status?.ready).toBe(true);
    expect(connection.snapshot().authorizeURL).toBeNull();
    expect(connection.snapshot().models).toEqual(models);
    connection.stop(); const count = fetcher.mock.calls.length;
    await vi.advanceTimersByTimeAsync(6000); expect(fetcher).toHaveBeenCalledTimes(count);
  });
  it("sends only explicit model/test/disconnect payloads and refreshes status", async () => {
    let status = connected;
    const writes: { path: string; body: unknown }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      if (request.method === "POST") {
        writes.push({ path: new URL(request.url).pathname, body: await request.json() });
        if (request.url.endsWith("/model")) status = { ...connected, model: "model-b", generation: "g3" };
        if (request.url.endsWith("/test")) status = { ...status, ready: true };
        if (request.url.endsWith("/disconnect")) status = { ...disconnected, model: "model-b" };
        return reply(status);
      }
      return reply(request.url.endsWith("/models") ? models : status);
    }));
    const connection = session(); await connection.start();
    await connection.action("model", "model-b"); await connection.action("test");
    expect(connection.snapshot().status?.ready).toBe(true);
    await connection.action("disconnect");
    expect(writes).toEqual([{ path: "/api/personal-ai/model", body: { model: "model-b" } },
      { path: "/api/personal-ai/test", body: {} }, { path: "/api/personal-ai/disconnect", body: {} }]);
    expect(connection.snapshot().status?.connected).toBe(false);
    expect(connection.snapshot().models).toEqual([]);
  });
  it("keeps disconnect available when the model catalog fails", async () => {
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => request.url.endsWith("/models")
      ? reply({ detail: "Catalog unavailable" }, 503) : reply(connected)));
    const connection = session(); await connection.start();
    expect(connection.snapshot().status?.connected).toBe(true);
    expect(connection.snapshot().status?.ready).toBe(false);
    expect(connection.snapshot().error).toBe("Catalog unavailable");
  });
  it("reads the status at once when restarted while the paused read is still in flight", async () => {
    // Given a member session whose first status read is still in flight when it is paused and started again.
    let calls = 0;
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      calls += 1;
      if (calls === 1) await new Promise((_, reject) => request.signal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError"))));
      return reply(ready);
    }));
    const connection = session(false);
    void connection.start();
    connection.pause();
    // When it starts again.
    await connection.start();
    // Then it reads the status straight away rather than waiting for the next poll.
    expect(calls).toBe(2);
    expect(connection.snapshot().status).toMatchObject({ ready: true });
  });
  it("drops pending responses when the identity changes or the screen unmounts", async () => {
    let release: ((response: Response) => void) | undefined;
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(resolve => { release = resolve; })));
    const connection = session(); const pending = connection.start();
    await vi.waitFor(() => expect(release).toBeDefined()); connection.stop(); release?.(reply(ready)); await pending;
    expect(connection.snapshot().status).toBeNull();
  });
  it("does not expose an untrusted authorization response", async () => {
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => reply(request.method === "POST" ? { authorize_url: "https://evil.test/" } : disconnected)));
    const connection = session(); await connection.start(); await connection.action("connect");
    expect(connection.snapshot().authorizeURL).toBeNull(); expect(connection.snapshot().error).not.toBe("");
  });
  it("keeps a trusted reconnect link while expired-auth polling returns 503", async () => {
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => request.method === "POST"
      ? reply({ authorize_url: "https://auth.openai.com/oauth/authorize" })
      : reply({ detail: "Organisation AI unavailable (expired). Evidence search remains available." }, 503)));
    const connection = session(); await connection.start(); await connection.action("connect"); await connection.refresh();
    expect(connection.snapshot().status).toBeNull();
    expect(connection.snapshot().authorizeURL).toBe("https://auth.openai.com/oauth/authorize");
    expect(connection.snapshot().error).toContain("expired");
  });
});

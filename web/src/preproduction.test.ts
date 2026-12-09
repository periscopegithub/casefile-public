import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { configSchema } from "./api/contracts";
import { PersonalAISession, personalStatusSchema } from "./personalAI";

const remote = { enabled: true, connected: true, ready: false, model: "model-a", generation: "g1", error: null,
  effort: "model_default", supported_efforts: ["model_default"], tested_effort: null, time_budget_seconds: 120,
  capability_registry_version: "v1", can_manage: true, connection_mode: "mac_console",
  connection_console_url: "http://127.0.0.1:8020/", asynchronous_tests: true };
const NativeRequest = Request;
const sessions: PersonalAISession[] = [];
function connection() { const value = new PersonalAISession("admin-token", { manage: true }); sessions.push(value); return value; }
function reply(body: unknown) { return new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } }); }
beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("Request", class extends NativeRequest {
    constructor(input: RequestInfo | URL, init?: RequestInit) { super(typeof input === "string" ? new URL(input, "https://ontograph.test") : input, init); }
  });
});
afterEach(() => { sessions.splice(0).forEach(value => value.stop()); vi.unstubAllGlobals(); vi.useRealTimers(); });

describe("pre-production contracts", () => {
  it("defaults legacy public config to the local profile", () => {
    expect(configSchema.parse({ auth_mode: "development", supabase_url: "", supabase_publishable_key: "", ai_available: false }))
      .toMatchObject({ deployment_profile: "local", connection_console_url: null });
  });
  it("retains remote connection capabilities", () => {
    expect(personalStatusSchema.parse(remote)).toMatchObject({ connection_mode: "mac_console", asynchronous_tests: true,
      connection_console_url: "http://127.0.0.1:8020/" });
  });
});

describe("background connection tests at the HTTP seam", () => {
  it("submits once with generation and idempotency, polls to terminal, then refreshes readiness", async () => {
    let complete = false;
    const requests: Request[] = [];
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      requests.push(request.clone());
      if (request.url.endsWith("/tests")) return reply({ id: "op-1", status: "queued", error: null });
      if (request.url.endsWith("/tests/op-1")) { complete = true; return reply({ id: "op-1", status: "completed", error: null }); }
      return reply(request.url.endsWith("/models") ? [] : { ...remote, ready: complete });
    }));
    const value = connection(); await value.start(); await value.action("test"); await value.action("test");
    await vi.advanceTimersByTimeAsync(6000);
    const writes = requests.filter(request => request.method === "POST");
    expect(writes).toHaveLength(1);
    expect(new URL(writes[0]?.url ?? "").pathname).toBe("/api/personal-ai/tests");
    expect(await writes[0]?.json()).toEqual({ expected_generation: "g1", idempotency_key: expect.any(String) });
    expect(value.snapshot().status?.ready).toBe(true);
    expect(requests.filter(request => request.url.endsWith("/tests/op-1"))).toHaveLength(1);
    expect(requests.every(request => new URL(request.url).origin === "https://ontograph.test")).toBe(true);
  });
  it("never starts remote OAuth or repeats an uncertain submission automatically", async () => {
    const writes: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      if (request.method === "POST") { writes.push(await request.json()); throw new TypeError("Connection lost"); }
      return reply(request.url.endsWith("/models") ? [] : remote);
    }));
    const value = connection(); await value.start(); await value.action("connect");
    expect(writes).toHaveLength(0);
    await value.action("test"); await vi.advanceTimersByTimeAsync(12000);
    expect(writes).toHaveLength(1);
    await value.action("test");
    expect(writes).toHaveLength(2);
    expect(writes[1]).toEqual(writes[0]);
  });
  it("cancels the known operation without another inference submission", async () => {
    const paths: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      paths.push(new URL(request.url).pathname);
      if (request.url.endsWith("/tests")) return reply({ id: "op-1", status: "running", error: null });
      if (request.url.endsWith("/cancel")) return reply({ id: "op-1", status: "cancelled", error: null });
      return reply(request.url.endsWith("/models") ? [] : remote);
    }));
    const value = connection(); await value.start(); await value.action("test"); await value.cancelTest();
    await vi.advanceTimersByTimeAsync(6000);
    expect(paths.filter(path => path === "/api/personal-ai/tests")).toHaveLength(1);
    expect(paths).toContain("/api/personal-ai/tests/op-1/cancel");
    expect(paths).not.toContain("/api/personal-ai/tests/op-1");
  });
  it.each(["failed", "cancelled"])("stops polling a %s test without submitting again", async outcome => {
    const paths: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      paths.push(new URL(request.url).pathname);
      if (request.url.endsWith("/tests")) return reply({ id: "op-1", status: "queued", error: null });
      if (request.url.endsWith("/tests/op-1")) return reply({ id: "op-1", status: outcome, error: "interrupted" });
      return reply(request.url.endsWith("/models") ? [] : remote);
    }));
    const value = connection(); await value.start(); await value.action("test"); await vi.advanceTimersByTimeAsync(9000);
    expect(paths.filter(path => path === "/api/personal-ai/tests/op-1")).toHaveLength(1);
    expect(paths.filter(path => path === "/api/personal-ai/tests")).toHaveLength(1);
    expect(value.snapshot().test?.status).toBe(outcome);
    expect(value.snapshot().status?.ready).toBe(false);
  });
  it("resumes read-only polling after a lost response without repeating inference", async () => {
    let polls = 0; let writes = 0;
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      if (request.method === "POST") { writes += 1; return reply({ id: "op-1", status: "running", error: null }); }
      if (request.url.endsWith("/tests/op-1")) {
        polls += 1; if (polls === 1) throw new TypeError("Offline");
        return reply({ id: "op-1", status: "completed", error: null });
      }
      return reply(request.url.endsWith("/models") ? [] : remote);
    }));
    const value = connection(); await value.start(); await value.action("test"); await value.refresh();
    expect(value.snapshot().testError).not.toBe("");
    await value.refresh();
    expect(value.snapshot().test?.status).toBe("completed");
    expect(value.snapshot().testError).toBe("");
    expect(writes).toBe(1);
  });
  it("discards an obsolete test when the connection generation changes", async () => {
    let generation = "g1";
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      if (request.url.includes("/tests")) return reply({ id: "op-1", status: "running", error: null });
      return reply(request.url.endsWith("/models") ? [] : { ...remote, generation });
    }));
    const value = connection(); await value.start(); await value.action("test"); generation = "g2"; await value.refresh();
    expect(value.snapshot().test).toBeNull();
    expect(value.snapshot().status?.generation).toBe("g2");
  });
  it("drops a pending operation response and its timer when the identity changes or the screen unmounts", async () => {
    let release: ((response: Response) => void) | undefined;
    const fetcher = vi.fn(async (request: Request) => {
      if (request.url.endsWith("/tests")) return new Promise<Response>(resolve => { release = resolve; });
      return reply(request.url.endsWith("/models") ? [] : remote);
    });
    vi.stubGlobal("fetch", fetcher);
    const value = connection(); await value.start(); const pending = value.action("test");
    await vi.advanceTimersByTimeAsync(0); expect(release).toBeDefined(); value.stop();
    release?.(reply({ id: "op-1", status: "running", error: null })); await pending;
    const calls = fetcher.mock.calls.length; await vi.advanceTimersByTimeAsync(9000);
    expect(value.snapshot().test).toBeNull(); expect(value.snapshot().status).toBeNull();
    expect(fetcher).toHaveBeenCalledTimes(calls);
  });
  it("ignores a status read started before an explicit background-test submission", async () => {
    let reads = 0;
    let release: ((response: Response) => void) | undefined;
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      if (request.url.endsWith("/tests")) return reply({ id: "op-1", status: "running", error: null });
      if (request.url.endsWith("/models")) return reply([]);
      reads += 1;
      if (reads === 2) return new Promise<Response>(resolve => { release = resolve; });
      return reply(remote);
    }));
    const value = connection(); await value.start(); const refreshing = value.refresh();
    await vi.advanceTimersByTimeAsync(0); expect(release).toBeDefined();
    await value.action("test"); release?.(reply({ ...remote, generation: "obsolete" })); await refreshing;
    expect(value.snapshot().status?.generation).toBe("g1");
    expect(value.snapshot().test?.status).toBe("running");
  });
});

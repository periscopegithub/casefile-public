import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PersonalAISession } from "./personalAI";

const NativeRequest = Request;
const stored = new Map<string, string>();
const sessions: PersonalAISession[] = [];
const requests: string[] = [];
let generation = "generation-one";
let outcome = "running";
function session(accountId = "account-one", token = "bearer-secret") {
  const value = new PersonalAISession(token, { manage: true, accountId }); sessions.push(value); return value;
}
beforeEach(() => {
  vi.useFakeTimers(); generation = "generation-one"; outcome = "running";
  vi.stubGlobal("localStorage", {
    get length() { return stored.size; }, key: (index: number) => [...stored.keys()][index] ?? null,
    getItem: (key: string) => stored.get(key) ?? null, setItem: (key: string, value: string) => stored.set(key, value),
    removeItem: (key: string) => stored.delete(key),
  });
  vi.stubGlobal("Request", class extends NativeRequest {
    constructor(input: RequestInfo | URL, init?: RequestInit) { super(typeof input === "string" ? new URL(input, "https://ontograph.test") : input, init); }
  });
  vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
    const path = new URL(request.url).pathname; requests.push(`${request.method} ${path}`);
    const body = path.includes("/tests") ? { id: "opaque-operation", status: outcome, error: null }
      : path.endsWith("/models") ? [] : { enabled: true, connected: true, ready: outcome === "completed", model: "model-a",
        generation, error: null, effort: "high", supported_efforts: ["high"], tested_effort: null,
        time_budget_seconds: 300, capability_registry_version: "v1", can_manage: true, asynchronous_tests: true };
    return new Response(JSON.stringify(body));
  }));
});
afterEach(() => {
  sessions.splice(0).forEach(value => value.stop()); stored.clear(); requests.length = 0;
  vi.unstubAllGlobals(); vi.useRealTimers();
});

describe("persisted background-test recovery", () => {
  it("persists the request before POST and only replays a lost response after explicit recovery", async () => {
    const first = session(); await first.start();
    let submitted: unknown;
    vi.mocked(fetch).mockImplementationOnce(async request => {
      if (!(request instanceof NativeRequest)) throw new TypeError("Expected Request");
      submitted = await request.json();
      expect([...stored.values()]).toEqual([expect.any(String)]);
      expect(submitted).toEqual({ expected_generation: "generation-one", idempotency_key: [...stored.values()][0] });
      throw new TypeError("Accepted but response lost");
    });
    await first.action("test"); first.stop(); requests.length = 0;
    const reopened = session(); await reopened.start();
    expect(reopened.snapshot().testUncertain).toBe(true);
    expect(requests.some(request => request.includes("/tests"))).toBe(false);
    await vi.advanceTimersByTimeAsync(3000);
    expect(requests.every(request => request.startsWith("GET "))).toBe(true);
    let recovered: unknown;
    vi.mocked(fetch).mockImplementationOnce(async request => {
      if (!(request instanceof NativeRequest)) throw new TypeError("Expected Request");
      expect(request.method).toBe("POST"); recovered = await request.json();
      return new Response(JSON.stringify({ id: "opaque-operation", status: "running", error: null }));
    });
    await reopened.action("test");
    expect(recovered).toEqual(submitted);
    expect([...stored.values()]).toEqual(["opaque-operation"]);
  });
  it("does not submit if it cannot save recovery metadata", async () => {
    const first = session(); await first.start(); requests.length = 0;
    vi.spyOn(localStorage, "setItem").mockImplementation(() => { throw new DOMException("Storage blocked", "SecurityError"); });
    await first.action("test");
    expect(requests.some(request => request.startsWith("POST "))).toBe(false);
    expect(first.snapshot().testError).toContain("Storage blocked");
  });
  it("reopens under the same account with a new bearer and only polls the saved operation", async () => {
    const first = session(); await first.start(); await first.action("test"); first.stop();
    expect([...stored.values()]).toEqual(["opaque-operation"]);
    expect([...stored.keys()][0]).toContain("account-one");
    expect([...stored.keys()][0]).toContain("generation-one");
    expect(JSON.stringify([...stored])).not.toContain("bearer-secret");
    requests.length = 0;
    const reopened = session("account-one", "replacement-bearer"); await reopened.start();
    expect(requests).toContain("GET /api/personal-ai/tests/opaque-operation");
    expect(requests.every(request => request.startsWith("GET "))).toBe(true);
    expect(reopened.snapshot().test?.status).toBe("running");
  });
  it.each(["completed", "failed", "cancelled"])("clears the saved ID on %s and refreshes connection status", async terminal => {
    const first = session(); await first.start(); await first.action("test"); first.stop();
    outcome = terminal; requests.length = 0;
    const reopened = session(); await reopened.start();
    expect(stored.size).toBe(0);
    expect(reopened.snapshot().test?.status).toBe(terminal);
    expect(requests.lastIndexOf("GET /api/personal-ai/status")).toBeGreaterThan(requests.indexOf("GET /api/personal-ai/tests/opaque-operation"));
    expect(reopened.snapshot().status?.ready).toBe(terminal === "completed");
  });
  it("clears another account's saved ID without requesting its operation", async () => {
    const first = session(); await first.start(); await first.action("test"); first.stop(); requests.length = 0;
    expect(stored.size).toBe(1);
    const other = session("account-two"); await other.start();
    expect(stored.size).toBe(0);
    expect(requests.some(request => request.includes("/tests"))).toBe(false);
    expect(other.snapshot().test).toBeNull();
  });
  it("clears an obsolete generation before polling any operation", async () => {
    const first = session(); await first.start(); await first.action("test"); first.stop();
    generation = "generation-two"; requests.length = 0;
    expect(stored.size).toBe(1);
    const reopened = session(); await reopened.start();
    expect(stored.size).toBe(0);
    expect(requests.some(request => request.includes("/tests"))).toBe(false);
  });
});

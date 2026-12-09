import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { searchMentionObjects } from "./contextMentionApi";

const hits = { items: [{ id: "object-1", type_id: "account", name: "Cedar account" },
  { id: "object-2", type_id: "person", name: "Cedar Tan" }] };
const client = api("synthetic-token");
const NativeRequest = Request;
beforeEach(() => vi.stubGlobal("Request", class extends NativeRequest {
  constructor(input: RequestInfo | URL, init?: RequestInit) {
    super(typeof input === "string" ? new URL(input, "http://127.0.0.1:8077") : input, init);
  }
}));
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks(); });
function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("context mention HTTP contracts", () => {
  it("uses the authorized entity search route with the trimmed query", async () => {
    // Given the entity search answering two hits.
    const fetcher = vi.fn(async () => reply(hits));
    vi.stubGlobal("fetch", fetcher);
    // When the composer searches with surrounding spaces.
    const found = await searchMentionObjects(client, "  Cedar & Co  ", new AbortController().signal);
    // Then one authorized GET of entities/search carries the trimmed q and the hits come back parsed.
    expect(found).toEqual(hits.items);
    const request = vi.mocked(fetch).mock.calls[0]?.[0];
    if (!(request instanceof Request)) throw new Error("Missing entity search request");
    const url = new URL(request.url);
    expect(url.pathname).toBe("/api/entities/search");
    expect(Object.fromEntries(url.searchParams)).toEqual({ q: "Cedar & Co" });
    expect(request.method).toBe("GET");
    expect(request.headers.get("Authorization")).toBe("Bearer synthetic-token");
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it("validates the entity hits at the HTTP boundary", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply({ items: [{ id: "missing-name", type_id: "account" }] })));
    await expect(searchMentionObjects(client, "Cedar", new AbortController().signal)).rejects.toThrow();
  });
  it.each(["", "   "])("asks nothing for an empty or blank query %j", async query => {
    // Given a query with no characters after trimming.
    const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
    // When the composer searches it, then nothing is found and nothing is requested.
    await expect(searchMentionObjects(client, query, new AbortController().signal)).resolves.toEqual([]);
    expect(fetcher).not.toHaveBeenCalled();
  });
  it("reports HTTP failures rather than turning unauthorized data into an empty list", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply({ detail: "Ask a system admin to assign you to a Team." }, 403)));
    await expect(searchMentionObjects(client, "Cedar", new AbortController().signal)).rejects.toMatchObject({ response: { status: 403 } });
  });
  it("propagates abort to the pending entity search", async () => {
    // Given an entity search that has not answered.
    const requests: Request[] = [];
    vi.stubGlobal("fetch", vi.fn((request: Request) => {
      requests.push(request);
      return new Promise<Response>((_resolve, reject) => request.signal.addEventListener("abort", () => reject(request.signal.reason), { once: true }));
    }));
    const controller = new AbortController();
    const result = searchMentionObjects(client, "Cedar", controller.signal);
    await vi.waitFor(() => expect(requests).toHaveLength(1));
    // When the composer aborts it, then the request is aborted and the search rejects.
    controller.abort();
    await expect(result).rejects.toMatchObject({ name: "AbortError" });
    expect(requests.every(request => request.signal.aborted)).toBe(true);
  });
  it("rejects queries over the existing 200-character route limit before HTTP", async () => {
    const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
    await expect(searchMentionObjects(client, "q".repeat(201), new AbortController().signal)).rejects.toThrow("200");
    expect(fetcher).not.toHaveBeenCalled();
  });
});

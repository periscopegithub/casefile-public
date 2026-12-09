import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {api} from "../api/client";
import {searchConversations} from "./conversationSearch";

const NativeRequest = Request;
const match = {conversation: {id: "one", title: "Shipment review", created_at: "now", updated_at: "now"},
  snippet: "The amber shipment arrived intact.", matched_field: "answer", turn_id: "turn-one", status: "failed"};
beforeEach(() => vi.stubGlobal("Request", class extends NativeRequest {
  constructor(input: RequestInfo | URL, init?: RequestInit) { super(typeof input === "string" ? new URL(input, "http://127.0.0.1:8077") : input, init); }
}));
afterEach(() => {vi.unstubAllGlobals(); vi.clearAllMocks();});
const reply = (value: unknown) => new Response(JSON.stringify(value), {headers: {"Content-Type": "application/json"}});

describe("private conversation search client", () => {
  it("makes a bounded read-only search and retains the server's latest status", async () => {
    const fetcher = vi.fn(async (_request: Request) => reply([match])); vi.stubGlobal("fetch", fetcher);
    expect(await searchConversations(api("test-token"), "  amber & intact  ", new AbortController().signal)).toEqual([match]);
    const request: unknown = fetcher.mock.calls[0]?.[0];
    if (!(request instanceof Request)) throw new Error("Expected a request");
    expect(request.method).toBe("GET");
    expect(new URL(request.url).pathname).toBe("/api/conversations/search");
    expect(new URL(request.url).searchParams.get("q")).toBe("amber & intact");
  });
  it("handles an empty search and rejects oversized input before sending", async () => {
    const fetcher = vi.fn(async () => reply([])); vi.stubGlobal("fetch", fetcher);
    expect(await searchConversations(api("test"), "", new AbortController().signal)).toEqual([]);
    await expect(searchConversations(api("test"), "x".repeat(201), new AbortController().signal)).rejects.toThrow();
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it("refuses malformed or oversized results", async () => {
    for (const row of [{...match, status: "unknown"}, {...match, snippet: "x".repeat(241)},
      {...match, matched_field: "other"}]) {
      vi.stubGlobal("fetch", vi.fn(async () => reply([row])));
      await expect(searchConversations(api("test"), "amber", new AbortController().signal)).rejects.toThrow();
    }
  });
});

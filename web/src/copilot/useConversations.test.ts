import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { isHiddenTurn, turnRequestSchema } from "../assistant/chatContracts";
import { ConversationSession, POLL_MS } from "./useConversations";

const conversation = { id: "c1", title: "Private question", created_at: "now", updated_at: "now" };
const run = { id: "r1", question: "Find sources", mode: "evidence_search", status: "completed", created_at: "now", result: null, steps: [], error: null, model: "", attempts: 0 };
const turn = { id: "t1", sequence: 1, selected_objects: [], related_objects: [], run };
const payload = { question: "Find sources", mode: "evidence_search", selected_ids: [], analytical_context: null } satisfies Parameters<ConversationSession["send"]>[0];
const sessions: ConversationSession[] = [];
const NativeRequest = Request;
beforeEach(() => {
  vi.stubGlobal("Request", class extends NativeRequest {
    constructor(input: RequestInfo | URL, init?: RequestInit) {
      super(typeof input === "string" ? new URL(input, "http://localhost") : input, init);
    }
  });
});
function session() {
  const value = new ConversationSession(api("token"));
  sessions.push(value);
  return value;
}
function firstRun(chat: ConversationSession) {
  const first = chat.snapshot().detail?.turns[0];
  return first && !isHiddenTurn(first) ? first.run : undefined;
}
function reply(body: unknown) { return new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } }); }

afterEach(() => { sessions.forEach(value => value.stop()); sessions.length = 0; vi.unstubAllGlobals(); vi.useRealTimers(); });

describe("private conversation lifecycle", () => {
  it("rotates an uncertain personal request when its pinned published runs change", async () => {
    const requests: ReturnType<typeof turnRequestSchema.parse>[] = [];
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      if (request.method === "POST") {
        requests.push(turnRequestSchema.parse(await request.json()));
        throw new TypeError("Connection lost");
      }
      return reply(request.url.endsWith("/conversations") ? [conversation] : { conversation, turns: [] });
    }));
    const chat = session(); await chat.start();
    const personal = { ...payload, mode: "personal" as const, analytical_context: { runs: [{ summary_id: "balances", run_id: "run-1" }] } };
    await chat.send(personal); await chat.send(personal);
    const comparison = { ...personal, analytical_context: { runs: [...personal.analytical_context.runs, { summary_id: "balances", run_id: "run-2" }] } };
    chat.resetPayload(comparison); await chat.send(comparison);
    expect(requests[0]?.request_id).toBe(requests[1]?.request_id);
    expect(requests[2]?.request_id).not.toBe(requests[0]?.request_id);
    expect(requests[2]).toMatchObject(comparison);
  });

  it.each(["failed", "cancelled"] as const)("polls a private personal run into its %s terminal state", async status => {
    let final = false;
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => reply(request.url.endsWith("/conversations") ? [conversation] : {
      conversation, turns: [{ ...turn, run: { ...run, mode: "personal", status: final ? status : "running", error: final ? "Provider interrupted" : null,
        analytical_context: { runs: [{ summary_id: "balances", run_id: "run-1" }] }, analytical_result: null } }],
    })));
    const chat = session(); await chat.start(); final = true; await chat.poll();
    expect(firstRun(chat)).toMatchObject({ mode: "personal", status, error: "Provider interrupted" });
    expect(chat.snapshot().busy).toBe(false);
  });

  it("reuses a request ID after an uncertain send without creating another conversation", async () => {
    // Given an empty conversation list and a lost first turn response.
    const requests: Request[] = [];
    const bodies: unknown[] = [];
    let sends = 0;
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      requests.push(request);
      if (request.method === "POST" && request.url.endsWith("/turns")) {
        bodies.push(await request.json());
        if (++sends === 1) throw new TypeError("Connection lost");
        return reply(turn);
      }
      if (request.method === "POST") return reply(conversation);
      return reply(request.url.endsWith("/conversations") ? [] : { conversation, turns: [] });
    }));
    const chat = session();
    await chat.start();
    await chat.send(payload);
    // When the same question is retried.
    await chat.send(payload);
    // Then one durable conversation receives the same idempotent request twice.
    expect(bodies[0]).toEqual(bodies[1]);
    expect(requests.filter(r => r.method === "POST" && r.url.endsWith("/conversations"))).toHaveLength(1);
    expect(chat.snapshot().detail?.turns).toHaveLength(1);
  });

  it("discards delayed detail responses after switching conversations", async () => {
    // Given a pending detail request from the previous selection.
    let release: ((response: Response) => void) | undefined;
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      if (request.url.endsWith("/conversations")) return reply([]);
      if (request.url.endsWith("/c1")) return new Promise<Response>(resolve => { release = resolve; });
      return reply({ conversation: { ...conversation, id: "c2" }, turns: [] });
    }));
    const chat = session();
    await chat.start();
    const previous = chat.select("c1");
    await vi.waitFor(() => expect(release).toBeDefined());
    // When selection changes before the old response arrives.
    await chat.select("c2");
    release?.(reply({ conversation, turns: [turn] }));
    await previous;
    // Then only the newly selected private conversation is visible.
    expect(chat.snapshot().detail?.conversation.id).toBe("c2");
    expect(chat.snapshot().detail?.turns).toEqual([]);
  });

  it("rotates the request ID when the question or explicit context changes", async () => {
    // Given a send whose response is uncertain.
    const bodies: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      if (request.method === "POST") { bodies.push(await request.json()); throw new TypeError("Offline"); }
      return reply(request.url.endsWith("/conversations") ? [conversation] : { conversation, turns: [] });
    }));
    const chat = session();
    await chat.start();
    await chat.send(payload);
    // When the context changes and the revised question is sent.
    await chat.send({ ...payload, selected_ids: ["object-a"] });
    // Then it is a different idempotency request with explicit context.
    expect(bodies[0]).not.toEqual(bodies[1]);
    expect(bodies[1]).toMatchObject({ selected_ids: ["object-a"] });
  });

  it("polls private detail every three seconds and stops when unmounted", async () => {
    vi.useFakeTimers();
    const fetcher = vi.fn(async (request: Request) => reply(request.url.endsWith("/conversations") ? [conversation] : { conversation, turns: [turn] }));
    vi.stubGlobal("fetch", fetcher);
    const chat = session();
    await chat.start();
    await vi.advanceTimersByTimeAsync(6000);
    expect(fetcher.mock.calls.filter(([request]) => request.url.endsWith("/c1"))).toHaveLength(3);
    chat.stop();
    await vi.advanceTimersByTimeAsync(3000);
    expect(fetcher).toHaveBeenCalledTimes(4);
  });

  it("updates a cancelled turn through the private cancel endpoint", async () => {
    const fetcher = vi.fn(async (request: Request) => {
      if (request.method === "POST") return reply({ ...turn, run: { ...run, status: "cancelled" } });
      return reply(request.url.endsWith("/conversations") ? [conversation] : { conversation, turns: [turn] });
    });
    vi.stubGlobal("fetch", fetcher);
    const chat = session();
    await chat.start();
    await chat.cancel(turn.id);
    expect(fetcher.mock.calls.at(-1)?.[0].url).toBe("http://localhost/api/conversations/c1/turns/t1/cancel");
    expect(firstRun(chat)?.status).toBe("cancelled");
  });

  it("does not create a conversation on mount and uses a bounded title on first send", async () => {
    const bodies: unknown[] = [];
    const fetcher = vi.fn(async (request: Request) => {
      if (request.method === "POST") { bodies.push(await request.json()); return reply(request.url.endsWith("/turns") ? turn : conversation); }
      return reply([]);
    });
    vi.stubGlobal("fetch", fetcher);
    const chat = session();
    await chat.start();
    expect(bodies).toEqual([]);
    await chat.send({ ...payload, question: "x".repeat(120) });
    expect(bodies[0]).toEqual({ title: "x".repeat(100) });
    expect(turnRequestSchema.parse(bodies[1]).selected_ids).toEqual([]);
    expect(fetcher.mock.calls.filter(([request]) => request.method === "GET")).toHaveLength(2);
  });

  it("clips the first question to 100 characters for the title without splitting a character", async () => {
    // Given a first question whose 100th character is an emoji outside the Basic Multilingual Plane.
    const bodies: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      if (request.method === "POST") { bodies.push(await request.json()); return reply(request.url.endsWith("/turns") ? turn : conversation); }
      return reply([]);
    }));
    const chat = session();
    await chat.start();
    // When it is sent.
    await chat.send({ ...payload, question: "x".repeat(99) + "\u{1F600}" + "y".repeat(10) });
    // Then the title keeps 100 whole characters, the emoji included, as the server counts them.
    expect(bodies[0]).toEqual({ title: "x".repeat(99) + "\u{1F600}" });
  });

  it("surfaces the server turn limit and preserves the draft request for retry", async () => {
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      if (request.method === "POST") return new Response(JSON.stringify({ detail: "Conversation has reached 100 turns" }), { status: 409 });
      return reply(request.url.endsWith("/conversations") ? [conversation] : { conversation, turns: [] });
    }));
    const chat = session();
    await chat.start();
    expect(await chat.send(payload)).toBe(false);
    expect(chat.snapshot().error).toBe("Conversation has reached 100 turns");
    expect(chat.snapshot().busy).toBe(false);
  });

  it("rejects malformed API JSON and more than five context IDs", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply([{ id: "missing-fields" }])));
    const chat = session();
    await chat.start();
    expect(chat.snapshot().conversations).toEqual([]);
    expect(chat.snapshot().error).not.toBe("");
    expect(turnRequestSchema.safeParse({ ...payload, selected_ids: ["1", "2", "3", "4", "5", "6"], request_id: crypto.randomUUID() }).success).toBe(false);
  });

  it("resets idempotency when a draft changes away and back", async () => {
    const ids: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      if (request.method === "POST") { ids.push(turnRequestSchema.parse(await request.json()).request_id); throw new TypeError("Offline"); }
      return reply(request.url.endsWith("/conversations") ? [conversation] : { conversation, turns: [] });
    }));
    const chat = session();
    await chat.start();
    await chat.send(payload);
    chat.resetPayload({ ...payload, question: "" });
    chat.resetPayload(payload);
    await chat.send(payload);
    expect(ids).toHaveLength(2);
    expect(ids[0]).not.toBe(ids[1]);
  });

  it("forwards a turn source and reuses a request ID only for the same source", async () => {
    const bodies: Record<string, unknown>[] = [];
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      if (request.method === "POST") { bodies.push(await request.json()); throw new TypeError("Offline"); }
      return reply(request.url.endsWith("/conversations") ? [conversation] : { conversation, turns: [turn] });
    }));
    const chat = session();
    await chat.start();
    const rerun = { ...payload, source_turn_id: turn.id, source_relation: "regenerate" as const };
    await chat.send(rerun, "resend");
    await chat.send(rerun, "resend");
    await chat.send({ ...rerun, source_relation: "edit" }, "resend");
    await chat.send(payload, "resend");
    const [first, retried, edited, plain] = bodies;
    expect(first).toMatchObject({ source_turn_id: "t1", source_relation: "regenerate" });
    expect(retried?.request_id).toBe(first?.request_id);
    expect(edited).toMatchObject({ source_turn_id: "t1", source_relation: "edit" });
    expect(new Set(bodies.map(body => body.request_id)).size).toBe(3);
    expect(plain).not.toHaveProperty("source_turn_id");
    expect(plain).not.toHaveProperty("source_relation");
  });

  it("polls the selected conversation every 3 seconds while active", async () => {
    // Given an active session with a selected conversation.
    vi.useFakeTimers();
    const fetcher = vi.fn(async (request: Request) => reply(request.url.endsWith("/conversations") ? [conversation] : { conversation, turns: [turn] }));
    vi.stubGlobal("fetch", fetcher);
    const detailReads = () => fetcher.mock.calls.filter(([request]) => request.url.endsWith("/conversations/c1")).length;
    const chat = session();
    await chat.start();
    expect(POLL_MS).toBe(3000);
    // When 3 seconds pass, the detail is read again; while stopped it is not.
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(detailReads()).toBe(2);
    chat.stop();
    await vi.advanceTimersByTimeAsync(POLL_MS * 2);
    expect(detailReads()).toBe(2);
    // Then starting again reads the same conversation and polls on.
    await chat.start();
    expect(chat.snapshot().selectedId).toBe("c1");
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(detailReads()).toBe(4);
  });

  it("starts a new conversation without a request and creates it with the first question", async () => {
    // Given an active session showing its most recent conversation.
    const requests: { readonly method: string; readonly path: string; readonly body: unknown }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      requests.push({ method: request.method, path, body: request.method === "POST" ? await request.json() : null });
      if (request.method === "POST" && path.endsWith("/turns")) return reply({ ...turn, id: "t9" });
      if (request.method === "POST") return reply({ ...conversation, id: "c2", title: "Who signed it?" });
      return reply(path.endsWith("/conversations") ? [conversation] : { conversation, turns: [turn] });
    }));
    const chat = session();
    await chat.start();
    const before = requests.length;
    // When a new conversation is started.
    chat.startNew();
    // Then the selection clears and nothing is requested, not even after a poll or a restart.
    expect(chat.snapshot()).toMatchObject({ selectedId: "", detail: null });
    await chat.poll();
    chat.stop(); await chat.start();
    expect(chat.snapshot().selectedId).toBe("");
    expect(requests.slice(before).filter(request => request.method === "POST")).toEqual([]);
    expect(requests.slice(before).filter(request => request.path !== "/api/conversations")).toEqual([]);
    // When the first question is sent.
    expect(await chat.send({ ...payload, question: "Who signed it?" })).toBe(true);
    // Then one conversation is created with the question as its title, and the turn is posted to it.
    const posts = requests.filter(request => request.method === "POST");
    expect(posts.map(request => request.path)).toEqual(["/api/conversations", "/api/conversations/c2/turns"]);
    expect(posts[0]?.body).toEqual({ title: "Who signed it?" });
    expect(chat.snapshot().selectedId).toBe("c2");
    expect(chat.snapshot().detail?.turns.map(row => row.id)).toEqual(["t9"]);
  });

  it("parses a hidden turn in place", async () => {
    // Given a conversation whose first turn is hidden by access rules.
    const hidden = { id: "t0", sequence: 1, hidden: true, notice: "This turn is no longer available." };
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => reply(request.url.endsWith("/conversations") ? [conversation]
      : { conversation, turns: [hidden, { ...turn, sequence: 2 }], last_sequence: 2 })));
    const chat = session();
    // When it is loaded.
    await chat.start();
    // Then the hidden turn keeps its place before the readable one.
    const turns = chat.snapshot().detail?.turns ?? [];
    expect(turns.map(row => row.id)).toEqual(["t0", "t1"]);
    expect(turns.map(isHiddenTurn)).toEqual([true, false]);
    expect(turns[0]).toEqual(hidden);
    expect(chat.snapshot().error).toBe("");
  });
});

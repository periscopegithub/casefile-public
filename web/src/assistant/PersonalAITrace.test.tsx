import { useEffect, useState } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { api } from "../api/client";
import { SessionContext, type SignedIn } from "../api/session";
import { analyticalTraceSchema, loadAnalyticalTrace } from "./analyticalTrace";
import type { TraceScope } from "./analyticalTrace";
import { analyticalTrace } from "./analyticalTestFixtures";
import { PersonalAITrace, TraceRecord, useAnalyticalTrace } from "./PersonalAITrace";

vi.mock("react", async importOriginal => {
  const actual = await importOriginal<typeof import("react")>();
  return { ...actual, useEffect: vi.fn(actual.useEffect), useState: vi.fn(actual.useState) };
});
const scope: TraceScope = { conversationId: "conversation/id", turnId: "turn/id", runId: "private-1" };
const signedIn: SignedIn = {
  token: "private-owner", signOut: () => {}, refresh: () => {},
  config: { auth_mode: "development", supabase_url: "", supabase_publishable_key: "", ai_available: true,
    deployment_profile: "local", connection_console_url: null, release_id: null, qa: false },
  session: { user: { staff_id: "S1", display_name: "Owner", is_admin: false }, team: { id: "T1", label: "Team", function: "read" }, ai_admin: false },
};
const signed = (children: ReactNode) => <SessionContext.Provider value={signedIn}>{children}</SessionContext.Provider>;
const graphView = { view: "graph", title: "Graph", route: "/graph", type_id: null, query: "", sort: null, order: null, page: 1,
  object_ids: [], focus_id: null, selection_ids: ["A", "B"], graph: null };
const NativeRequest = Request;
beforeEach(() => vi.stubGlobal("Request", class extends NativeRequest {
  constructor(input: RequestInfo | URL, init?: RequestInit) { super(typeof input === "string" ? new URL(input, "http://127.0.0.1") : input, init); }
}));
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks(); });
const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
function mount(open: boolean) {
  const updates = vi.fn();
  vi.mocked(useState).mockReturnValueOnce([{ kind: "idle" }, updates]);
  function Harness() { useAnalyticalTrace(scope, open, 0, "completed"); return null; }
  renderToStaticMarkup(signed(<Harness />));
  const cleanup = vi.mocked(useEffect).mock.calls.at(-1)?.[0]();
  return { updates, stop: () => { if (typeof cleanup === "function") cleanup(); } };
}

describe("private read-only personal trace", () => {
  it("only loads on disclosure and reads the encoded owner-authenticated current-row route", async () => {
    const fetcher = vi.fn(async () => reply(analyticalTrace)); vi.stubGlobal("fetch", fetcher);
    const closed = mount(false); expect(fetcher).not.toHaveBeenCalled(); closed.stop();
    const opened = mount(true);
    await vi.waitFor(() => expect(opened.updates).toHaveBeenCalledWith({ kind: "ready", trace: analyticalTrace }));
    expect(fetcher).toHaveBeenCalledTimes(1);
    const request = vi.mocked(fetch).mock.calls[0]?.[0];
    if (!(request instanceof Request)) throw new TypeError("Expected request");
    expect(request.url).toBe("http://127.0.0.1/api/conversations/conversation%2Fid/turns/turn%2Fid/trace");
    expect(request.method).toBe("GET"); expect(request.headers.get("Authorization")).toBe("Bearer private-owner");
    expect(request.url).not.toContain("private-owner"); opened.stop();
  });
  it("rejects another run even when the schema is valid", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply({ ...analyticalTrace, run_id: "other" })));
    await expect(loadAnalyticalTrace(api("private-owner"), scope, new AbortController().signal))
      .rejects.toThrow("Trace response does not match this turn.");
  });
  it("reads the view a turn was asked from and the next steps the server dropped", () => {
    // Given a trace as the server records it, with and without the optional fields.
    const recorded = analyticalTraceSchema.parse({ ...analyticalTrace, view: graphView, dropped_next_steps: 2 });
    // Then the view and the dropped count are kept, absent ones default, and an extra scope key is refused.
    expect(recorded.view?.selection_ids).toEqual(["A", "B"]);
    expect(recorded.dropped_next_steps).toBe(2);
    expect(analyticalTraceSchema.parse(analyticalTrace).dropped_next_steps).toBe(0);
    expect(analyticalTraceSchema.parse(analyticalTrace).view).toBeUndefined();
    for (const invalid of [{ ...analyticalTrace, dropped_next_steps: 4 }, { ...analyticalTrace, ["cas" + "e_id"]: "lab" },
      { ...analyticalTrace, view: { ...graphView, view: "dossier" } }]) expect(analyticalTraceSchema.safeParse(invalid).success).toBe(false);
  });
  it("aborts and discards pending metadata when the disclosure or identity scope is disposed", async () => {
    let release: ((response: Response) => void) | undefined;
    const requests: Request[] = [];
    vi.stubGlobal("fetch", vi.fn((request: Request) => { requests.push(request); return new Promise<Response>(resolve => { release = resolve; }); }));
    const opened = mount(true); await vi.waitFor(() => expect(release).toBeDefined()); opened.stop();
    release?.(reply(analyticalTrace));
    await new Promise<void>(resolve => setTimeout(resolve, 0));
    expect(requests[0]?.signal.aborted).toBe(true); expect(opened.updates.mock.calls).toEqual([[{ kind: "loading" }]]);
  });
  it("shows safe authorization errors and allows a later fresh read", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply({ detail: "Private trace unavailable" }, 403)));
    const failed = mount(true);
    await vi.waitFor(() => expect(failed.updates).toHaveBeenCalledWith({ kind: "error", message: "Private trace unavailable" })); failed.stop();
    vi.stubGlobal("fetch", vi.fn(async () => reply(analyticalTrace)));
    const retried = mount(true); await vi.waitFor(() => expect(retried.updates).toHaveBeenCalledWith({ kind: "ready", trace: analyticalTrace })); retried.stop();
  });
  it("renders actual recorded versions, usage and interrupted outcomes without HTML or credentials", () => {
    const html = renderToStaticMarkup(<TraceRecord trace={{ ...analyticalTrace, outcome: "interrupted" }} />);
    for (const text of ["model-b", "personal-analyst-v1", "analytical-tools-v1", "interrupted", "123", "45", "168", "230", "search_evidence"]) expect(html).toContain(text);
    expect(html).toContain("&lt;b&gt;balance&lt;/b&gt;"); expect(html).not.toContain("<b>balance</b>");
    expect(html).not.toContain("fixture-owner"); expect(html).not.toContain("fixture-model");
    const empty = renderToStaticMarkup(<TraceRecord trace={{ ...analyticalTrace, usage: [], tools: [] }} />);
    expect(empty).toContain("No usage recorded. This does not imply zero usage."); expect(empty).toContain("No tool calls recorded.");
    expect(renderToStaticMarkup(signed(<PersonalAITrace {...scope} outcome="failed" />))).toContain("Organisation AI trace · only you can see this trace");
  });
  it("accepts the backend's plugin attribution and plugin-supplied tool names within its limits", () => {
    const tool = analyticalTrace.tools[0]; if (!tool) throw new TypeError("Missing fixture tool");
    const attributed = { ...analyticalTrace, provider: "harbor/model-personal-chatgpt", tools: [
      { ...tool, plugin: "harbor/tool-search-evidence", refusal: null },
      { ...tool, sequence: 2, outcome: "failed", call: { ...tool.call, tool: "case_timeline" }, plugin: "qa/timeline", refusal: "Disabled in this profile" },
    ] };
    expect(analyticalTraceSchema.safeParse(attributed).success).toBe(true);
    const second = attributed.tools[1]; if (!second) throw new TypeError("Missing second tool");
    for (const invalid of [
      { ...attributed, provider: "p".repeat(129) },
      { ...attributed, tools: [{ ...second, plugin: "p".repeat(129) }] },
      { ...attributed, tools: [{ ...second, refusal: "r".repeat(201) }] },
      { ...attributed, tools: [{ ...second, call: { ...second.call, tool: "Bad Tool" } }] },
      { ...attributed, tools: [{ ...second, call: { ...second.call, tool: "t".repeat(65) } }] },
      { ...attributed, unexpected: true },
    ]) expect(analyticalTraceSchema.safeParse(invalid).success).toBe(false);
  });
  it("shows the recorded provider, tool plugins and refusals as text", () => {
    const tool = analyticalTrace.tools[0]; if (!tool) throw new TypeError("Missing fixture tool");
    const trace = analyticalTraceSchema.parse({ ...analyticalTrace, provider: "harbor/model-personal-chatgpt", tools: [
      { ...tool, outcome: "failed", plugin: "harbor/tool-search-evidence", refusal: "<i>Refused</i> by policy" },
    ] });
    const html = renderToStaticMarkup(<TraceRecord trace={trace} />);
    for (const text of ["harbor/model-personal-chatgpt", "harbor/tool-search-evidence", "&lt;i&gt;Refused&lt;/i&gt; by policy"]) expect(html).toContain(text);
    expect(renderToStaticMarkup(<TraceRecord trace={analyticalTrace} />)).toContain("Provider: Not recorded");
  });
  it("validates tool outcomes, limits and actual nonnegative usage", () => {
    const tool = analyticalTrace.tools[0]; if (!tool) throw new TypeError("Missing fixture tool");
    expect(analyticalTraceSchema.safeParse({ ...analyticalTrace, tools: [{ ...tool, outcome: "started", call: { ...tool.call, offset: 2000 } }] }).success).toBe(true);
    expect(analyticalTraceSchema.safeParse({ ...analyticalTrace, tools: [{ ...tool, call: { ...tool.call, offset: 2001 } }] }).success).toBe(false);
    expect(analyticalTraceSchema.safeParse({ ...analyticalTrace, usage: [{ request: 1, input_tokens: -1, output_tokens: 0, total_tokens: 0 }] }).success).toBe(false);
    expect(analyticalTraceSchema.safeParse({ ...analyticalTrace, reasoning: "not allowed" }).success).toBe(false);
  });
  it("uses the wrapping JSON primitive for expanded recorded arguments", () => {
    const html = renderToStaticMarkup(<TraceRecord trace={analyticalTrace} />);
    expect(html).toContain('<pre class="property-value">');
  });
});

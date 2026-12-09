import {useEffect} from "react";
import type {EffectCallback} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {summaryRunSchema} from "./summaryContracts";
import {summaryDecision} from "./summaryHelpers";
import {readyRun, summaryRun, withSession} from "./summaryFixtures";
import {useInsightsMutation} from "./useInsightsMutation";

vi.mock("react", async importOriginal => {
  const actual = await importOriginal<typeof import("react")>();
  return {...actual, useEffect: vi.fn(actual.useEffect)};
});
const NativeRequest = Request;
beforeEach(() => vi.stubGlobal("Request", class extends NativeRequest {
  constructor(input: RequestInfo | URL, init?: RequestInit) {
    super(typeof input === "string" ? new URL(input, "http://localhost") : input, init);
  }
}));
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks(); });

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const APPROVE = "summaries/balances/runs/run-1/approve";
const RUNS = "summaries/balances/runs";
function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {status, headers: {"Content-Type": "application/json"}});
}
const flush = () => new Promise<void>(resolve => setTimeout(resolve, 50));

type Controls = ReturnType<typeof useInsightsMutation<typeof summaryRun>>;
function mount(onSuccess: (run: typeof summaryRun) => void) {
  const captured: {current: Controls | null} = {current: null};
  function Harness() { captured.current = useInsightsMutation(summaryRunSchema, onSuccess); return null; }
  renderToStaticMarkup(withSession(<Harness />));
  const cleanups = vi.mocked(useEffect).mock.calls.map(call => (call[0] as EffectCallback)());
  if (!captured.current) throw new TypeError("Expected the mutation controls");
  return {controls: captured.current,
    stop: () => { for (const cleanup of cleanups) if (typeof cleanup === "function") cleanup(); }};
}

describe("the insights mutation", () => {
  it("sends one write with a request id and the exact payload", async () => {
    // Given a write that is still pending.
    const bodies: unknown[] = []; const paths: string[] = [];
    let release: ((response: Response) => void) | undefined;
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      paths.push(new URL(request.url).pathname); bodies.push(await request.json());
      return new Promise<Response>(resolve => { release = resolve; });
    }));
    const onSuccess = vi.fn(); const mutation = mount(onSuccess);
    // When a preview is queued, and a second one is asked for before the first answers.
    mutation.controls.submit({path: RUNS, payload: {definition_version: 2, input_revision_id: "input-1", expected_version: 7}});
    mutation.controls.submit({path: RUNS, payload: {definition_version: 9, input_revision_id: "input-2", expected_version: 8}});
    await vi.waitFor(() => expect(release).toBeDefined());
    // Then exactly one write is sent, with the exact payload, the expected version and a request id.
    expect(paths).toEqual(["/api/summaries/balances/runs"]);
    expect(bodies).toEqual([{definition_version: 2, input_revision_id: "input-1", expected_version: 7,
      request_id: expect.stringMatching(UUID)}]);
    expect(bodies[0]).not.toHaveProperty("expected_case_version");
    // And the answer reaches the screen once.
    release?.(reply(readyRun));
    await vi.waitFor(() => expect(onSuccess).toHaveBeenCalledTimes(1));
    expect(onSuccess).toHaveBeenCalledWith(readyRun);
    mutation.stop();
  });

  it("retries an uncertain save with the exact payload and request id", async () => {
    // Given a publication whose first response is lost.
    const bodies: unknown[] = []; const onSuccess = vi.fn();
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      bodies.push(await request.json());
      if (bodies.length === 1) throw new TypeError("Response lost");
      return reply(summaryRun);
    }));
    const mutation = mount(onSuccess);
    mutation.controls.submit({path: APPROVE, payload: summaryDecision(readyRun)});
    await vi.waitFor(() => expect(vi.mocked(fetch).mock.settledResults[0]?.type).toBe("rejected"));
    await flush();
    // When it is retried.
    mutation.controls.retry();
    // Then the same body, with the same request id, is sent again and the result is taken once.
    await vi.waitFor(() => expect(onSuccess).toHaveBeenCalledTimes(1));
    expect(bodies).toHaveLength(2);
    expect(bodies[1]).toEqual(bodies[0]);
    expect(bodies[1]).toMatchObject({expected_version: 7, input_revision_id: "input-1",
      source_lineage_sha256: "f".repeat(64), acknowledged: true, request_id: expect.stringMatching(UUID)});
    mutation.stop();
  });

  it("forgets a definitive refusal so the next submit is new", async () => {
    // Given a preview the server refuses with a conflict.
    const bodies: Record<string, unknown>[] = []; const onSuccess = vi.fn();
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      bodies.push(await request.json() as Record<string, unknown>);
      return bodies.length === 1 ? reply({detail: "Preview is stale"}, 409) : reply(readyRun);
    }));
    const mutation = mount(onSuccess);
    mutation.controls.submit({path: RUNS, payload: {definition_version: 2, input_revision_id: "input-1", expected_version: 6}});
    await vi.waitFor(() => expect(vi.mocked(fetch).mock.settledResults[0]?.type).toBe("fulfilled"));
    await flush();
    // When retry is asked for, nothing is resent.
    mutation.controls.retry();
    await flush();
    expect(bodies).toHaveLength(1);
    // When a new preview is submitted.
    mutation.controls.submit({path: RUNS, payload: {definition_version: 2, input_revision_id: "input-1", expected_version: 7}});
    // Then it is sent as a new request with its own request id.
    await vi.waitFor(() => expect(onSuccess).toHaveBeenCalledTimes(1));
    expect(bodies).toHaveLength(2);
    expect(bodies[1]).toMatchObject({expected_version: 7});
    expect(bodies[1]?.request_id).toMatch(UUID);
    expect(bodies[1]?.request_id).not.toBe(bodies[0]?.request_id);
    mutation.stop();
  });

  it("ignores a late result after unmount", async () => {
    // Given a pending write.
    let release: ((response: Response) => void) | undefined;
    const requests: Request[] = [];
    vi.stubGlobal("fetch", vi.fn((request: Request) => {
      requests.push(request);
      return new Promise<Response>(resolve => { release = resolve; });
    }));
    const onSuccess = vi.fn(); const mutation = mount(onSuccess);
    mutation.controls.submit({path: RUNS, payload: {definition_version: 2, input_revision_id: "input-1", expected_version: 7}});
    await vi.waitFor(() => expect(release).toBeDefined());
    // When the screen unmounts and the answer arrives afterwards.
    mutation.stop();
    release?.(reply(readyRun));
    await flush();
    // Then the request was aborted and the late answer is not taken.
    expect(requests[0]?.signal.aborted).toBe(true);
    expect(onSuccess).not.toHaveBeenCalled();
  });
});

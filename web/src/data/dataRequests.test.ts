import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {z} from "zod";
import {api} from "../api/client";
import {revisionDecisionSchema, revisionSchema} from "./datasetContracts";
import {DataRequests} from "./dataRequests";
import {joinReferenceFixture, joinRevisionFixture, pipelineRevisionFixture} from "./dataFixtures";

const NativeRequest = Request;
beforeEach(() => vi.stubGlobal("Request", class extends NativeRequest {
  constructor(input: RequestInfo | URL, init?: RequestInit) {
    super(typeof input === "string" ? new URL(input, "http://localhost") : input, init);
  }
}));
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks(); });
const saved = z.object({id: z.string()});
const reply = (body: unknown = {id: "saved"}) => new Response(JSON.stringify(body), {headers: {"Content-Type": "application/json"}});

function record(answer: (request: Request) => Response | Promise<Response> = () => reply()) {
  const requests: Request[] = [];
  vi.stubGlobal("fetch", vi.fn(async (request: Request) => { requests.push(request.clone()); return answer(request); }));
  return requests;
}

describe("data request ownership", () => {
  it("reuses the same request ID after an uncertain response", async () => {
    // Given a lost response for a dataset write.
    const bodies: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      bodies.push(await request.json());
      if (bodies.length === 1) throw new TypeError("Offline");
      return reply();
    }));
    const requests = new DataRequests(api("token"));
    const command = () => requests.post("datasets", {name: "People"}, saved);
    await expect(command()).rejects.toThrow("Offline");
    // When the same write is retried.
    await command();
    // Then its request ID stays the same.
    expect(bodies[0]).toEqual(bodies[1]);
    expect(bodies[0]).toMatchObject({name: "People", request_id: expect.stringMatching(/^[0-9a-f-]{36}$/)});
  });

  it("suppresses a duplicate request while one is pending", async () => {
    // Given a write with a delayed response.
    let release: ((value: Response) => void) | undefined;
    const fetcher = vi.fn(() => new Promise<Response>(resolve => { release = resolve; }));
    vi.stubGlobal("fetch", fetcher);
    const requests = new DataRequests(api("token"));
    const command = () => requests.post("datasets", {name: "People"}, saved);
    const first = command();
    await vi.waitFor(() => expect(release).toBeDefined());
    // When another submission arrives before completion.
    const second = await command();
    release?.(reply());
    await first;
    // Then only one HTTP request was sent.
    expect(second).toBeNull();
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it("discards the old response after disposal", async () => {
    // Given a response that ignores transport cancellation.
    let release: ((value: Response) => void) | undefined;
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(resolve => { release = resolve; })));
    const requests = new DataRequests(api("old-token"));
    const pending = requests.post("datasets", {name: "People"}, saved);
    await vi.waitFor(() => expect(release).toBeDefined());
    // When the identity changes before the request finishes.
    requests.stop();
    release?.(reply());
    // Then no result can be applied to the new identity.
    expect(await pending.catch(() => null)).toBeNull();
    expect(requests.active).toBe(false);
  });

  it("sends exact revision pipeline bindings with the request ID", async () => {
    // Given a ready revision of a pipeline output.
    const requests = record(() => reply(pipelineRevisionFixture));
    const client = new DataRequests(api("editor-token"));
    const decision = revisionDecisionSchema.omit({request_id: true}).parse({...pipelineRevisionFixture, acknowledged: true});
    // When its approval is sent.
    await client.post("datasets/people/revisions/r1/approve", decision, revisionSchema);
    // Then the bindings, the request ID and the bearer go with it.
    const sent = requests[0];
    if (!sent) throw new TypeError("Expected HTTP request");
    expect(new URL(sent.url).pathname).toBe("/api/datasets/people/revisions/r1/approve");
    expect(sent.headers.get("Authorization")).toBe("Bearer editor-token");
    const payload = revisionDecisionSchema.parse(await sent.json());
    expect(payload).toMatchObject({pipeline: {pipeline_id: "people-cleanup", version: 2}, engine_version: "1", output_sha256: "c".repeat(64)});
    client.stop();
  });

  it("retains reference bindings and the request ID when retrying an uncertain approval", async () => {
    // Given a lost response for the approval of a join revision.
    const bodies: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => {
      bodies.push(await request.json());
      if (bodies.length === 1) throw new TypeError("Connection lost");
      return reply(joinRevisionFixture);
    }));
    const client = new DataRequests(api("reviewer-token"));
    const decision = revisionDecisionSchema.omit({request_id: true}).parse({...joinRevisionFixture, acknowledged: true});
    const path = "datasets/accounts/revisions/r1/approve";
    // When it is retried.
    await expect(client.post(path, decision, revisionSchema)).rejects.toThrow("Connection lost");
    await client.post(path, decision, revisionSchema);
    // Then both bodies are the same and keep the pinned reference.
    expect(bodies).toHaveLength(2);
    expect(bodies[0]).toEqual(bodies[1]);
    expect(revisionDecisionSchema.parse(bodies[1]).reference_manifest).toEqual(joinReferenceFixture.manifest);
    client.stop();
  });

  it("uploads a file with its name and media type", async () => {
    // Given a CSV file.
    const requests = record(() => reply());
    const client = new DataRequests(api("token"));
    const file = new File(["source_id,display_name\n001,Mira Tan\n"], "people-v1.csv");
    // When it is uploaded.
    await client.upload("datasets/d1/uploads", file, saved);
    // Then the name rides in the query, the media type in the header and the bytes in the body.
    const sent = requests[0];
    if (!sent) throw new TypeError("Expected HTTP request");
    const url = new URL(sent.url);
    expect([sent.method, url.pathname, url.searchParams.get("filename")]).toEqual(["POST", "/api/datasets/d1/uploads", "people-v1.csv"]);
    expect(sent.headers.get("Content-Type")).toBe("text/csv");
    expect(await sent.text()).toBe("source_id,display_name\n001,Mira Tan\n");
    client.stop();
  });

  it("sends an exact body without a request ID", async () => {
    // Given an import decision and a cancellation.
    const requests = record(() => reply());
    const client = new DataRequests(api("token"));
    const payload = {source_sha256: "a".repeat(64), expected_version: 7, acknowledged: true};
    // When each is sent.
    await client.send("imports/b1/approve", payload, saved);
    await client.send("datasets/d1/revisions/r1/cancel", null, saved);
    // Then the decision body is the payload exactly and the cancellation has no body.
    const [decision, cancel] = requests;
    if (!decision || !cancel) throw new TypeError("Expected two HTTP requests");
    expect([decision.method, new URL(decision.url).pathname]).toEqual(["POST", "/api/imports/b1/approve"]);
    expect(await decision.json()).toEqual(payload);
    expect([cancel.method, new URL(cancel.url).pathname]).toEqual(["POST", "/api/datasets/d1/revisions/r1/cancel"]);
    expect(await cancel.text()).toBe("");
    client.stop();
  });
});

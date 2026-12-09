import {HTTPError} from "ky";
import {afterEach, describe, expect, it, vi} from "vitest";
import {ACCOUNT_NOT_SET_UP, NO_TEAM, api, errorMessage, onIdentityRefusal, reportIdentityRefusal} from "./client";

const artifact = "a".repeat(64);
const NativeRequest = Request;
const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), {status, headers: {"content-type": "application/json"}});

function serve(answer: () => Response) {
  const requests: Request[] = [];
  vi.stubGlobal("Request", class extends NativeRequest {
    constructor(input: RequestInfo | URL, init?: RequestInit) {
      super(typeof input === "string" ? new URL(input, "http://127.0.0.1:8077") : input, init);
    }
  });
  vi.stubGlobal("fetch", vi.fn(async (request: Request) => { requests.push(request); return answer(); }));
  return requests;
}

const settled = () => new Promise(resolve => setTimeout(resolve, 20));

afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals(); });

describe("the shell's API client", () => {
  it("sends the bearer and the compiled release header and nothing when empty", async () => {
    // Given a page compiled with a release identity.
    vi.stubEnv("VITE_CASEFILE_RELEASE_ID", artifact);
    const requests = serve(() => json(200, {}));
    // When a signed-in request goes out.
    await api("synthetic-token").get("session").json();
    // Then it carries the bearer and the release identity under the /api prefix.
    expect(new URL(requests[0]?.url ?? "").pathname).toBe("/api/session");
    expect(requests[0]?.headers.get("Authorization")).toBe("Bearer synthetic-token");
    expect(requests[0]?.headers.get("X-Casefile-Release")).toBe(artifact);
    // When a page without a release identity sends a request without a token.
    vi.stubEnv("VITE_CASEFILE_RELEASE_ID", "");
    await api("").get("config").json();
    // Then neither header is sent.
    expect(requests[1]?.headers.has("Authorization")).toBe(false);
    expect(requests[1]?.headers.has("X-Casefile-Release")).toBe(false);
  });

  it("reports a 403 with either D6 sentence to identity listeners with the token", async () => {
    // Given an identity listener.
    const heard: [string, string][] = [];
    const stop = onIdentityRefusal((sentence, token) => { heard.push([sentence, token]); });
    try {
      for (const sentence of [ACCOUNT_NOT_SET_UP, NO_TEAM]) {
        // When a request is refused with a D6 sentence.
        serve(() => json(403, {detail: sentence}));
        await expect(api("synthetic-token").get("presentation").json()).rejects.toBeInstanceOf(HTTPError);
      }
      // Then the listener hears each sentence with the token that was refused.
      await vi.waitFor(() => expect(heard).toEqual([[ACCOUNT_NOT_SET_UP, "synthetic-token"], [NO_TEAM, "synthetic-token"]]));
      expect([ACCOUNT_NOT_SET_UP, NO_TEAM]).toEqual(["Your account isn't set up in Ontograph. Ask a system admin.",
        "Ask a system admin to assign you to a Team."]);
      // When a sentence is reported directly, and something else is.
      reportIdentityRefusal(NO_TEAM, "other-token");
      reportIdentityRefusal("System admins only.", "other-token");
      reportIdentityRefusal({detail: NO_TEAM}, "other-token");
      // Then only the D6 sentence is heard.
      expect(heard.at(-1)).toEqual([NO_TEAM, "other-token"]);
      expect(heard).toHaveLength(3);
    } finally { stop(); }
    // When the listener has unsubscribed.
    reportIdentityRefusal(NO_TEAM, "synthetic-token");
    // Then it hears nothing more.
    expect(heard).toHaveLength(3);
  });

  it("does not report other 403s or 401s", async () => {
    // Given an identity listener.
    const heard: string[] = [];
    const stop = onIdentityRefusal(sentence => { heard.push(sentence); });
    try {
      // When requests are refused with other sentences, a D6 sentence on a 401, or a body that is not JSON.
      for (const answer of [() => json(403, {detail: "System admins only."}), () => json(401, {detail: NO_TEAM}),
        () => new Response("forbidden", {status: 403}), () => json(403, {detail: {path: "x", message: NO_TEAM}})]) {
        serve(answer);
        await expect(api("synthetic-token").get("presentation").json()).rejects.toBeInstanceOf(HTTPError);
      }
      await settled();
      // Then nothing is reported.
      expect(heard).toEqual([]);
    } finally { stop(); }
  });

  it("still rejects the request with an HTTPError", async () => {
    // Given a request refused with a D6 sentence.
    const stop = onIdentityRefusal(() => undefined);
    serve(() => json(403, {detail: NO_TEAM}));
    try {
      // When it is awaited.
      const error: unknown = await api("synthetic-token").get("entities/search").json().catch((cause: unknown) => cause);
      // Then it rejects with the untouched response, whose body can still be read.
      expect(error).toBeInstanceOf(HTTPError);
      if (!(error instanceof HTTPError)) throw new Error("Expected an HTTPError");
      expect(error.response.status).toBe(403);
      expect(await error.response.json()).toEqual({detail: NO_TEAM});
      await expect(errorMessage(error)).resolves.toBe(NO_TEAM);
    } finally { stop(); }
  });

  it("describes detail, located and listed errors", async () => {
    // Given failures of each shape the backend sends.
    const respond = (body: unknown, status = 422) => new HTTPError(json(status, body),
      new NativeRequest("http://local/api/x"), {} as never);
    // Then each is described in one sentence.
    await expect(errorMessage(respond({detail: "Session expired or invalid"}, 401))).resolves.toBe("Session expired or invalid");
    await expect(errorMessage(respond({detail: {path: "definition.edits.0.type", message: "Unknown link type owns"}})))
      .resolves.toBe("definition.edits.0.type: Unknown link type owns");
    await expect(errorMessage(respond({detail: [{loc: ["body", "definition", "id"], msg: "String should match pattern"}]})))
      .resolves.toBe("definition.id: String should match pattern");
    await expect(errorMessage(respond({unexpected: true}, 500))).resolves.toBe("Request failed (500)");
    await expect(errorMessage(new Error("Network down"))).resolves.toBe("Network down");
    await expect(errorMessage("odd")).resolves.toBe("Unexpected request failure");
  });
});

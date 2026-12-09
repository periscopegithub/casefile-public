import {useEffect} from "react";
import type {EffectCallback} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {api} from "../api/client";
import type {Config, Session} from "../api/contracts";
import {SessionContext} from "../api/session";
import type {SignedIn} from "../api/session";
import {DataRequests} from "./dataRequests";
import {joinReferenceFixture, joinRevisionFixture} from "./dataFixtures";
import {downloadJoinReferenceSource, readJoinReferences} from "./joinReferences";
import {useJoinReferences} from "./useJoinReferences";

vi.mock("react", async importOriginal => {
  const actual = await importOriginal<typeof import("react")>();
  return {...actual, useEffect: vi.fn(actual.useEffect)};
});
const NativeRequest = Request;
beforeEach(() => vi.stubGlobal("Request", class extends NativeRequest {
  constructor(input: RequestInfo | URL, init?: RequestInit) { super(typeof input === "string" ? new URL(input, "http://localhost") : input, init); }
}));
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks(); });
function reply(body: unknown) { return new Response(JSON.stringify(body), {headers: {"Content-Type": "application/json"}}); }
const signal = () => new AbortController().signal;
const signedIn = (token: string): SignedIn => ({config: {} as Config, token, session: {} as Session, signOut() {}, refresh() {}});

describe("authorized join reference loading", () => {
  it("uses the authorized route without silently replacing a pinned reference", async () => {
    // Given the reference list holding the pinned revision.
    const fetcher = vi.fn(async (_request: Request) => reply([joinReferenceFixture]));
    vi.stubGlobal("fetch", fetcher);
    // When the editor reads its references.
    const result = await readJoinReferences(api("analyst-token"), signal(), {dataset_id: "banks", revision_id: "banks-r1"});
    // Then one authorized read returns the list unchanged.
    expect(result).toEqual([joinReferenceFixture]);
    expect(fetcher).toHaveBeenCalledTimes(1);
    const request = fetcher.mock.calls[0]?.[0];
    if (!(request instanceof Request)) throw new TypeError("Expected authorized Request");
    expect(request.url).toBe("http://localhost/api/join-references");
    expect(request.headers.get("Authorization")).toBe("Bearer analyst-token");
  });

  it("loads an explicitly pinned older revision when it is absent from the list", async () => {
    // Given an empty list and a pinned revision with path-like ids.
    const older = {...joinReferenceFixture, manifest: {...joinReferenceFixture.manifest, dataset_id: "bank/list", revision_id: "r/1"}};
    const fetcher = vi.fn(async (request: Request) => reply(request.url.endsWith("/join-references") ? [] : older));
    vi.stubGlobal("fetch", fetcher);
    // When the editor reads its references.
    const result = await readJoinReferences(api("token"), signal(), {dataset_id: "bank/list", revision_id: "r/1"});
    // Then the pinned revision is read by its encoded path.
    expect(result).toEqual([older]);
    expect(fetcher.mock.calls.at(-1)?.[0].url).toBe("http://localhost/api/join-references/bank%2Flist/r%2F1");
  });

  it("rejects a detail response for a different pinned revision", async () => {
    // Given a detail answer for another revision.
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => reply(request.url.endsWith("/join-references") ? [] : joinReferenceFixture)));
    // Then the read fails rather than pin the wrong revision.
    await expect(readJoinReferences(api("token"), signal(), {dataset_id: "banks", revision_id: "another-revision"}))
      .rejects.toThrow(TypeError);
  });

  it("propagates revoked-access failures instead of using stale references", async () => {
    // Given a refused read.
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({detail: "Forbidden"}), {status: 403})));
    // Then the refusal reaches the caller.
    await expect(readJoinReferences(api("revoked"), signal(), null)).rejects.toMatchObject({response: {status: 403}});
  });

  it("cancels outstanding reference reads when the editor scope is disposed", async () => {
    // Given the hook mounted for a signed-in user.
    vi.stubGlobal("fetch", vi.fn(async (_request: Request) => reply([joinReferenceFixture])));
    function Harness() { useJoinReferences(true, null); return null; }
    renderToStaticMarkup(<SessionContext.Provider value={signedIn("token")}><Harness /></SessionContext.Provider>);
    // When its effects run and the scope is then disposed.
    const effects = vi.mocked(useEffect).mock.calls.map(call => call[0] as EffectCallback);
    const cleanups = effects.map(effect => effect());
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
    const request = vi.mocked(fetch).mock.calls[0]?.[0];
    if (!(request instanceof Request)) throw new TypeError("Expected authorized Request");
    expect(request.headers.get("Authorization")).toBe("Bearer token");
    for (const cleanup of cleanups) if (typeof cleanup === "function") cleanup();
    // Then the outstanding read is aborted.
    expect(request.signal.aborted).toBe(true);
  });
});

describe("join reference downloads", () => {
  it("resolves the pinned revision upload and downloads it with authorization headers", async () => {
    // Given the pinned reference revision and its upload.
    const fetcher = vi.fn(async (request: Request) => request.url.endsWith("/source") ? new Response("id,name\nB-1,Bank")
      : reply({...joinRevisionFixture, id: "banks-r1", dataset_id: "banks", upload_id: "original/upload", status: "approved"}));
    vi.stubGlobal("fetch", fetcher);
    const client = new DataRequests(api("viewer-secret"));
    // When its source is downloaded.
    const result = await downloadJoinReferenceSource(client, joinReferenceFixture.manifest);
    // Then the revision is read, then its upload, both with the bearer and never with the token in the URL.
    expect(await result?.blob.text()).toBe("id,name\nB-1,Bank");
    expect(result?.filename).toBe("banks-revision-1-source");
    expect(fetcher.mock.calls.map(([request]) => request.url)).toEqual([
      "http://localhost/api/datasets/banks/revisions/banks-r1",
      "http://localhost/api/datasets/banks/uploads/original%2Fupload/source",
    ]);
    for (const [request] of fetcher.mock.calls) {
      expect(request.headers.get("Authorization")).toBe("Bearer viewer-secret");
      expect(request.url).not.toContain("viewer-secret");
    }
    client.stop();
  });

  it("does not download after reference revision access is denied", async () => {
    // Given a refused revision read.
    const fetcher = vi.fn(async () => new Response(JSON.stringify({detail: "Forbidden"}), {status: 403}));
    vi.stubGlobal("fetch", fetcher);
    const client = new DataRequests(api("revoked"));
    // Then the refusal reaches the caller and no download follows.
    await expect(downloadJoinReferenceSource(client, joinReferenceFixture.manifest)).rejects.toMatchObject({response: {status: 403}});
    expect(fetcher).toHaveBeenCalledTimes(1);
    client.stop();
  });
});

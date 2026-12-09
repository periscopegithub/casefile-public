import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {api} from "../api/client";
import {loadSummaries, loadSummary, summaryApprovalPath, summaryPath, summarySourcePath} from "./summaryApi";
import {summary, summaryRun, summarySource, summaryVersion} from "./summaryFixtures";

const NativeRequest = Request;
beforeEach(() => vi.stubGlobal("Request", class extends NativeRequest {
  constructor(input: RequestInfo | URL, init?: RequestInit) {
    super(typeof input === "string" ? new URL(input, "http://localhost") : input, init);
  }
}));
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks(); });

function reply(body: unknown) { return new Response(JSON.stringify(body), {headers: {"Content-Type": "application/json"}}); }
const signal = () => new AbortController().signal;
const pathOf = (request: unknown) => {
  if (!(request instanceof Request)) throw new TypeError("Expected a Request");
  return new URL(request.url).pathname;
};

describe("the insights summary requests", () => {
  it("reads summaries, versions and runs through unscoped paths", async () => {
    // Given the server's summary list, the summary's versions and its runs.
    const fetcher = vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/summaries") return reply([summary]);
      return reply(path.endsWith("/versions") ? [summaryVersion] : [summaryRun]);
    });
    vi.stubGlobal("fetch", fetcher);
    // When the list and the summary are read with ana's token.
    const list = await loadSummaries(api("ana-token"), signal());
    const detail = await loadSummary(api("ana-token"), "balances", signal());
    // Then each comes back parsed, from the paths without any scope prefix, with the bearer token.
    expect(list).toEqual([summary]);
    expect(detail).toEqual({versions: [summaryVersion], runs: [summaryRun]});
    expect(fetcher.mock.calls.map(([request]) => pathOf(request)).sort()).toEqual([
      "/api/summaries", "/api/summaries/balances/runs", "/api/summaries/balances/versions",
    ]);
    expect(fetcher.mock.calls.every(([request]) => request.headers.get("Authorization") === "Bearer ana-token")).toBe(true);
    // And the summary path encodes its id.
    expect(summaryPath()).toBe("summaries");
    expect(summaryPath("summary/id")).toBe("summaries/summary%2Fid");
  });

  it("rejects versions or runs of another summary", async () => {
    // Given a run that names another summary.
    vi.stubGlobal("fetch", vi.fn(async (request: Request) =>
      reply(request.url.endsWith("/versions") ? [summaryVersion] : [{...summaryRun, summary_id: "other"}])));
    // Then the read fails at the response boundary with the exact sentence.
    await expect(loadSummary(api("token"), "balances", signal()))
      .rejects.toThrow(new TypeError("Summary response does not match this definition."));
    // And so does a version that names another summary.
    vi.stubGlobal("fetch", vi.fn(async (request: Request) =>
      reply(request.url.endsWith("/versions") ? [{...summaryVersion, summary_id: "other"}] : [summaryRun])));
    await expect(loadSummary(api("token"), "balances", signal()))
      .rejects.toThrow(new TypeError("Summary response does not match this definition."));
  });

  it("builds the upload source and publication eligibility paths", () => {
    // Given a contributing row's citation and a run id with a slash.
    // Then the original upload and the eligibility check are read from encoded unscoped paths.
    expect(summarySourcePath(summarySource.source)).toBe("datasets/accounts/uploads/raw%2Fupload/source");
    expect(summaryApprovalPath("balances", "run/1")).toBe("summaries/balances/runs/run%2F1/approval");
    expect(summaryApprovalPath("summary/id", "run-1")).toBe("summaries/summary%2Fid/runs/run-1/approval");
  });
});

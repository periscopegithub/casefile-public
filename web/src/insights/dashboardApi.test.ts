import {afterEach, beforeEach, describe, expect, it, vi} from "vitest";
import {api} from "../api/client";
import {dashboardPath, loadDashboard, loadDashboards, resolveDashboard, safeResolvedPanel} from "./dashboardApi";
import {dashboardEntry, dashboardVersion, graphPanel, graphPanelId, graphState, resolvedGraph, resolvedSummary,
  tablePanel, tablePanelId} from "./dashboardFixtures";
import {summaryRun, summaryVersion} from "./summaryFixtures";

const NativeRequest = Request;
beforeEach(() => vi.stubGlobal("Request", class extends NativeRequest {
  constructor(input: RequestInfo | URL, init?: RequestInit) {
    super(typeof input === "string" ? new URL(input, "http://localhost") : input, init);
  }
}));
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks(); });

function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {status, headers: {"Content-Type": "application/json"}});
}
const signal = () => new AbortController().signal;
const panelPath = (panelId: string) => `/api/dashboards/dashboard-1/versions/1/panels/${panelId}`;

describe("the insights dashboard requests", () => {
  it("reads the catalog, a version and its history through unscoped paths", async () => {
    // Given the catalog, the latest version, version 1 and the history.
    const fetcher = vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/dashboards") return reply([dashboardEntry]);
      if (path.endsWith("/versions")) return reply([dashboardVersion]);
      return reply(dashboardVersion);
    });
    vi.stubGlobal("fetch", fetcher);
    // When the catalog, the latest version and version 1 are read.
    expect(await loadDashboards(api("vic-token"), signal())).toEqual([dashboardEntry]);
    const latest = await loadDashboard(api("vic-token"), {id: "dashboard-1", version: null}, signal());
    const historical = await loadDashboard(api("vic-token"), {id: "dashboard-1", version: 1}, signal());
    // Then both come from the unscoped dashboard paths, with the bearer token, and agree.
    expect(latest).toEqual({version: dashboardVersion, versions: [dashboardVersion]});
    expect(historical.version).toEqual(latest.version);
    expect(fetcher.mock.calls.map(([request]) => new URL(request.url).pathname).sort()).toEqual([
      "/api/dashboards", "/api/dashboards/dashboard-1", "/api/dashboards/dashboard-1/versions",
      "/api/dashboards/dashboard-1/versions", "/api/dashboards/dashboard-1/versions/1",
    ]);
    expect(fetcher.mock.calls.every(([request]) => request.headers.get("Authorization") === "Bearer vic-token")).toBe(true);
    expect(dashboardPath()).toBe("dashboards");
    expect(dashboardPath("dashboard/id")).toBe("dashboards/dashboard%2Fid");
    // And a version that is not the one asked for is refused.
    await expect(loadDashboard(api("vic-token"), {id: "dashboard-1", version: 2}, signal()))
      .rejects.toThrow(new TypeError("Dashboard version mismatch."));
    // And so is a history of another dashboard.
    vi.stubGlobal("fetch", vi.fn(async (request: Request) => reply(request.url.endsWith("/versions")
      ? [{...dashboardVersion, dashboard_id: "other"}] : dashboardVersion)));
    await expect(loadDashboard(api("vic-token"), {id: "dashboard-1", version: null}, signal()))
      .rejects.toThrow(new TypeError("Dashboard version mismatch."));
  });

  it("leaves out a panel the server answers 404 for", async () => {
    // Given a version whose summary panel resolves and whose graph panel the server does not show this reader.
    const fetcher = vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === panelPath(tablePanelId)) return reply(resolvedSummary);
      return reply({detail: "Dashboard panel not found"}, 404);
    });
    vi.stubGlobal("fetch", fetcher);
    // When the version is resolved.
    const resolved = await resolveDashboard(api("vic-token"), dashboardVersion, signal());
    // Then one panel request is sent per panel and only the shown panel is in the result.
    expect(fetcher.mock.calls.map(([request]) => new URL(request.url).pathname).sort())
      .toEqual([panelPath(tablePanelId), panelPath(graphPanelId)].sort());
    expect([...resolved.keys()]).toEqual([tablePanelId]);
    expect(resolved.get(tablePanelId)).toEqual(resolvedSummary);
    // And any other failure is not taken for an absent panel.
    vi.stubGlobal("fetch", vi.fn(async () => reply({detail: "Server error"}, 500)));
    await expect(resolveDashboard(api("vic-token"), dashboardVersion, signal())).rejects.toThrow();
  });

  it("drops a summary panel whose run or definition does not match its binding", () => {
    // Given resolutions that do not match the table panel's pinned run.
    const mismatches: unknown[] = [
      {...resolvedSummary, status: "unavailable", message: "Not shown"},
      {...resolvedSummary, panel_id: graphPanelId},
      {...resolvedSummary, run: {...summaryRun, id: "run-other"}},
      {...resolvedSummary, run: {...summaryRun, summary_id: "other"}},
      {...resolvedSummary, definition: {...summaryVersion, summary_id: "other"}},
      {...resolvedSummary, definition: {...summaryVersion, version: 3}},
      {...resolvedSummary, definition: {...summaryVersion, dataset_id: "other"}},
      {...resolvedSummary, run: {...summaryRun, result: null}},
      {...resolvedSummary, run: null},
      {...resolvedSummary, definition: null},
      ...["ready", "blocked", "cancelled", "rejected", "failed"].map(status =>
        ({...resolvedSummary, run: {...summaryRun, status}})),
    ];
    // Then each leaves the panel out, and only the matching published run is kept.
    for (const raw of mismatches) expect(safeResolvedPanel(raw, tablePanel)).toBeNull();
    expect(safeResolvedPanel(resolvedSummary, tablePanel)).toEqual(resolvedSummary);
  });

  it("keeps the reader's graph state from the resolved panel", () => {
    // Given a graph panel saved with twelve nodes, of which the server resolves four for this reader.
    const reader = {...graphState, nodes: graphState.nodes.slice(0, 4)};
    // When the resolution is checked against the panel.
    const result = safeResolvedPanel({...resolvedGraph, graph: reader}, graphPanel);
    // Then the reader's graph is kept as the server sent it, not the saved layout.
    expect(result?.graph).toEqual(reader);
    expect(result?.graph?.nodes.map(node => node.id)).toEqual(["n1", "n2", "n3", "n4"]);
    expect(result?.run).toBeNull();
    // And a graph panel without a graph is left out.
    expect(safeResolvedPanel({...resolvedGraph, graph: null}, graphPanel)).toBeNull();
  });
});

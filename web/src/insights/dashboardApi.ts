import { z } from "zod";
import type { Api } from "../proposals/useProposalData";
import { dashboardEntrySchema, dashboardVersionSchema, resolvedPanelSchema } from "./dashboardContracts";
import type { DashboardEntry, DashboardPanel, DashboardVersion, ResolvedPanel } from "./dashboardContracts";

const entriesSchema = z.array(dashboardEntrySchema);
const versionsSchema = z.array(dashboardVersionSchema);

function status(cause: unknown): number {
  return typeof cause === "object" && cause !== null && "response" in cause && cause.response instanceof Response
    ? cause.response.status : 0;
}

export function dashboardPath(id?: string): string {
  return id ? `dashboards/${encodeURIComponent(id)}` : "dashboards";
}

export async function loadDashboards(api: Api, signal: AbortSignal): Promise<DashboardEntry[]> {
  return entriesSchema.parse(await api.get(dashboardPath(), { signal }).json());
}

export async function loadDashboard(api: Api, selection: { readonly id: string; readonly version: number | null },
  signal: AbortSignal): Promise<{ readonly version: DashboardVersion; readonly versions: DashboardVersion[] }> {
  const path = dashboardPath(selection.id);
  const [raw, history] = await Promise.all([
    api.get(selection.version === null ? path : `${path}/versions/${selection.version}`, { signal }).json(),
    api.get(`${path}/versions`, { signal }).json(),
  ]);
  const version = dashboardVersionSchema.parse(raw);
  const versions = versionsSchema.parse(history);
  if ([version, ...versions].some(item => item.dashboard_id !== selection.id)
    || (selection.version !== null && version.version !== selection.version)) {
    throw new TypeError("Dashboard version mismatch.");
  }
  return { version, versions };
}

export function safeResolvedPanel(raw: unknown, panel: DashboardPanel): ResolvedPanel | null {
  const result = resolvedPanelSchema.parse(raw);
  if (result.panel_id !== panel.id || result.status === "unavailable") return null;
  switch (panel.kind) {
    case "graph_link":
      return result.graph ? { ...result, run: null, definition: null, newer_run_id: null } : null;
    case "summary_table":
    case "summary_bar": {
      const { run, definition } = result;
      if (!run || !definition || run.status !== "published" || !run.result || run.id !== panel.run_id
        || run.summary_id !== panel.summary_id || definition.summary_id !== panel.summary_id
        || definition.version !== run.definition_version || definition.dataset_id !== run.dataset_id) return null;
      return { ...result, graph: null };
    }
  }
}

export async function resolveDashboard(api: Api, version: DashboardVersion, signal: AbortSignal):
  Promise<ReadonlyMap<string, ResolvedPanel>> {
  const path = `${dashboardPath(version.dashboard_id)}/versions/${version.version}/panels`;
  const resolved = await Promise.all(version.panels.map(async panel => {
    try {
      const raw = await api.get(`${path}/${encodeURIComponent(panel.id)}`, { signal }).json();
      return safeResolvedPanel(raw, panel);
    } catch (cause: unknown) {
      if (status(cause) === 404) return null;
      throw cause;
    }
  }));
  return new Map(resolved.flatMap(item => item ? [[item.panel_id, item] as const] : []));
}

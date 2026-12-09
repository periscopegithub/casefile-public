import {emptyGraphState} from "../graphContracts";
import {dashboardEntrySchema, dashboardPanelSchema, dashboardVersionSchema, resolvedPanelSchema} from "./dashboardContracts";
import type {DashboardPanel} from "./dashboardContracts";
import {summaryRequestId, summaryRun, summaryVersion} from "./summaryFixtures";

export const tablePanelId = "00000000-0000-4000-8000-000000000011";
export const graphPanelId = "00000000-0000-4000-8000-000000000012";

export const graphNodes = Array.from({length: 12}, (_, index) =>
  ({id: `n${index + 1}`, x: index * 10, y: index * 5, pinned: index === 0}));
export const graphState = {...emptyGraphState, nodes: graphNodes};

export const tablePanel = dashboardPanelSchema.parse({id: tablePanelId, title: "Balances by currency",
  kind: "summary_table", summary_id: "balances", run_id: "run-1"});
export const barPanel = dashboardPanelSchema.parse({id: tablePanelId, title: "Balance by currency", kind: "summary_bar",
  summary_id: "balances", run_id: "run-1", measure: "Balance", currency: "USD"});
export const graphPanel = dashboardPanelSchema.parse({id: graphPanelId, title: "Harbour network", kind: "graph_link",
  state: graphState});

export const dashboardVersion = dashboardVersionSchema.parse({dashboard_id: "dashboard-1", title: "Published balances",
  version: 1, request_id: summaryRequestId, expected_version: null, created_by: "ana", created_at: "2026-09-30",
  panels: [tablePanel, graphPanel]});

export const dashboardEntry = dashboardEntrySchema.parse({id: "dashboard-1", title: "Published balances", version: 1,
  created_by: "ana", created_at: "2026-09-30", updated_at: "2026-09-30", data_source_id: "T0003"});

export const resolvedSummary = resolvedPanelSchema.parse({panel_id: tablePanelId, status: "available", message: null,
  run: summaryRun, definition: summaryVersion, newer_run_id: null, graph: null});

export const resolvedGraph = resolvedPanelSchema.parse({panel_id: graphPanelId, status: "available", message: null,
  run: null, definition: null, newer_run_id: null, graph: graphState});

export function panelWith(index: number, base: DashboardPanel = tablePanel): DashboardPanel {
  return {...base, id: `00000000-0000-4000-8000-${String(index + 100).padStart(12, "0")}`};
}

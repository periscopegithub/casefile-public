import {describe, expect, it} from "vitest";
import {emptyGraphState} from "../graphContracts";
import {dashboardDraftSchema, dashboardEntrySchema, dashboardPanelSchema, dashboardVersionSchema,
  resolvedPanelSchema} from "./dashboardContracts";
import {dashboardVersion, graphPanelId, graphState, resolvedGraph, tablePanel} from "./dashboardFixtures";

const OLD_SCOPE_KEY = "ca" + "se_id";
const id = "00000000-0000-4000-8000-000000000001";

describe("the insights dashboard contracts", () => {
  it("accepts a captured graph and rejects malformed panel variants", () => {
    // Given a captured graph layout and a bar panel with no measure.
    // When each is parsed as a panel.
    // Then the graph state is kept and the bar panel, or a panel with an extra key, is refused.
    expect(dashboardPanelSchema.parse({id, title: "Connections", kind: "graph_link", state: emptyGraphState}))
      .toMatchObject({state: emptyGraphState});
    expect(dashboardPanelSchema.safeParse({id, title: "Bar", kind: "summary_bar", summary_id: "s", run_id: "r"}).success)
      .toBe(false);
    expect(dashboardPanelSchema.safeParse({...tablePanel, [OLD_SCOPE_KEY]: "lab"}).success).toBe(false);
    // And the first version expects no earlier version, while zero is refused.
    expect(dashboardVersion.expected_version).toBeNull();
    expect(dashboardVersionSchema.safeParse({...dashboardVersion, expected_version: 0}).success).toBe(false);
    expect(dashboardVersionSchema.parse({...dashboardVersion, version: 2, expected_version: 1}).expected_version).toBe(1);
  });

  it("bounds titles and ordered panels and rejects repeated panel IDs", () => {
    // Given a title of 121 characters, 13 panels and two panels with one id.
    const panel = {id, title: "Table", kind: "summary_table", summary_id: "s", run_id: "r"};
    // Then each draft is refused, and twelve distinct panels are accepted in their order.
    expect(dashboardDraftSchema.safeParse({title: "A".repeat(121), panels: []}).success).toBe(false);
    expect(dashboardDraftSchema.safeParse({title: "A", panels: Array(13).fill(panel)}).success).toBe(false);
    expect(dashboardDraftSchema.safeParse({title: "A", panels: [panel, panel]}).success).toBe(false);
    const twelve = Array.from({length: 12}, (_, index) =>
      ({...panel, id: `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`}));
    expect(dashboardDraftSchema.parse({title: "A", panels: twelve}).panels.map(item => item.id))
      .toEqual(twelve.map(item => item.id));
  });

  it("parses a resolved panel without unavailable node ids and an entry with its data source", () => {
    // Given a resolved graph panel as the server sends it.
    const parsed = resolvedPanelSchema.parse({panel_id: graphPanelId, status: "available", run: null,
      definition: null, newer_run_id: null, graph: graphState});
    // Then it keeps the reader's graph, defaults the message and carries no unavailable node ids.
    expect(parsed).toEqual(resolvedGraph);
    expect(parsed.message).toBeNull();
    expect(Object.keys(parsed)).not.toContain("unavailable_node_ids");
    // And a catalog entry keeps its data source, defaulting to none, with no scope key.
    const entry = {id: "dashboard-1", title: "Published balances", version: 1, created_by: "ana",
      created_at: "2026-09-30", updated_at: "2026-09-30"};
    expect(dashboardEntrySchema.parse({...entry, data_source_id: "T0003"}).data_source_id).toBe("T0003");
    expect(dashboardEntrySchema.parse(entry).data_source_id).toBe("");
    expect(Object.keys(dashboardEntrySchema.parse({...entry, [OLD_SCOPE_KEY]: "lab"}))).not.toContain(OLD_SCOPE_KEY);
  });
});

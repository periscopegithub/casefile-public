import {describe, expect, it} from "vitest";
import {normalizeView} from "../copilot/viewContextContract";
import {INSIGHTS_TAB_LABELS, insightsView} from "./insightsView";

const rest = {type_id: null, query: "", sort: null, order: null, page: 1, object_ids: [], selection_ids: [], graph: null};

describe("the insights view", () => {
  it("titles each tab and sends no object ids", () => {
    // Given each tab with and without a focused item.
    // Then the view names the page and the tab, carries the focus and lists no objects.
    expect(INSIGHTS_TAB_LABELS).toEqual({summaries: "Summaries", dashboards: "Dashboards"});
    expect(insightsView("summaries", null)).toEqual({view: "insights", title: "Summaries & dashboards · Summaries",
      object_ids: [], focus_id: null});
    expect(normalizeView(insightsView("summaries", null), "/insights")).toEqual({view: "insights",
      title: "Summaries & dashboards · Summaries", route: "/insights", ...rest, focus_id: null});
    expect(normalizeView(insightsView("summaries", "r1"), "/insights?tab=summaries&summary=s1&run=r1")).toEqual({
      view: "insights", title: "Summaries & dashboards · Summaries", route: "/insights?tab=summaries&summary=s1&run=r1",
      ...rest, focus_id: "r1"});
    expect(normalizeView(insightsView("dashboards", "d1"), "/insights?tab=dashboards&dashboard=d1")).toEqual({
      view: "insights", title: "Summaries & dashboards · Dashboards", route: "/insights?tab=dashboards&dashboard=d1",
      ...rest, focus_id: "d1"});
  });
});

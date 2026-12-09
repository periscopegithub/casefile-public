import {describe, expect, it} from "vitest";
import {normalizeView} from "../copilot/viewContextContract";
import {DASHBOARD_VIEW} from "./dashboardView";

describe("the dashboard view", () => {
  it("registers the dashboard view", () => {
    // Given the dashboard's view snapshot.
    // Then it names the screen only.
    expect(DASHBOARD_VIEW).toEqual({view: "dashboard", title: "Dashboard"});
    // And at the root it normalises to the dashboard context.
    expect(normalizeView(DASHBOARD_VIEW, "/")).toEqual({view: "dashboard", title: "Dashboard", route: "/",
      type_id: null, query: "", sort: null, order: null, page: 1, object_ids: [], focus_id: null, selection_ids: [],
      graph: null});
  });
});

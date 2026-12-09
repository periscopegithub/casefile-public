import {describe, expect, it} from "vitest";
import {normalizeView} from "../copilot/viewContextContract";
import {hypothesesView} from "./hypothesesView";

describe("the hypotheses view", () => {
  it("sends the search as the view query", () => {
    // Given the search text tan, and none.
    // Then the view names Hypotheses, carries the search as its query and lists no objects.
    expect(hypothesesView("tan")).toEqual({view: "hypotheses", title: "Hypotheses", query: "tan", object_ids: [],
      focus_id: null});
    expect(normalizeView(hypothesesView("tan"), "/hypotheses?q=tan")).toEqual({view: "hypotheses", title: "Hypotheses",
      route: "/hypotheses?q=tan", type_id: null, query: "tan", sort: null, order: null, page: 1, object_ids: [],
      focus_id: null, selection_ids: [], graph: null});
    expect(normalizeView(hypothesesView(""), "/hypotheses")).toMatchObject({view: "hypotheses", query: "",
      route: "/hypotheses"});
    // And a search longer than the view allows is cut to its limit.
    expect(normalizeView(hypothesesView("x".repeat(250)), "/hypotheses").query).toHaveLength(200);
  });
});

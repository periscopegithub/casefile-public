import {describe, expect, it} from "vitest";
import {normalizeView} from "../copilot/viewContextContract";
import {DATA_TAB_LABELS, dataView} from "./dataView";

const rest = {type_id: null, query: "", sort: null, order: null, page: 1, object_ids: [], selection_ids: [], graph: null};

describe("the data view", () => {
  it("registers the data view with the tab and its focus", () => {
    // Given each tab with its focus.
    // Then the context names the tab in its title and the focus id, and no objects.
    expect(DATA_TAB_LABELS).toEqual({datasets: "Datasets", pipelines: "Pipelines", quality: "Quality", imports: "Imports"});
    expect(dataView("datasets", null)).toEqual({view: "data", title: "Data · Datasets", object_ids: [], focus_id: null});
    expect(normalizeView(dataView("datasets", null), "/data")).toEqual({view: "data", title: "Data · Datasets",
      route: "/data", ...rest, focus_id: null});
    expect(normalizeView(dataView("datasets", "r1"), "/data?tab=datasets&dataset=d1&revision=r1")).toEqual({view: "data",
      title: "Data · Datasets", route: "/data?tab=datasets&dataset=d1&revision=r1", ...rest, focus_id: "r1"});
    expect(normalizeView(dataView("pipelines", "p1"), "/data?tab=pipelines&dataset=d1&pipeline=p1")).toEqual({view: "data",
      title: "Data · Pipelines", route: "/data?tab=pipelines&dataset=d1&pipeline=p1", ...rest, focus_id: "p1"});
    expect(normalizeView(dataView("quality", "d1"), "/data?tab=quality&dataset=d1")).toEqual({view: "data",
      title: "Data · Quality", route: "/data?tab=quality&dataset=d1", ...rest, focus_id: "d1"});
    expect(normalizeView(dataView("imports", null), "/data?tab=imports")).toEqual({view: "data",
      title: "Data · Imports", route: "/data?tab=imports", ...rest, focus_id: null});
  });
});

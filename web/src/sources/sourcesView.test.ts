import {describe, expect, it} from "vitest";
import {normalizeView} from "../copilot/viewContextContract";
import {sourceDetailSchema} from "./sourcesContracts";
import {sourceDetailView, sourcesView} from "./sourcesView";
import {sourceDocument} from "../dashboard/screensTestSupport";

const document = sourceDetailSchema.parse(sourceDocument);

describe("the sources views", () => {
  it("registers the sources view with the query and page", () => {
    // Given the list searched for geylang on page 2.
    // Then the view carries the query and the page.
    expect(sourcesView("geylang", 2)).toEqual({view: "sources", title: "Sources", query: "geylang", page: 2});
    expect(normalizeView(sourcesView("geylang", 2), "/sources?q=geylang&page=2")).toEqual({view: "sources",
      title: "Sources", route: "/sources?q=geylang&page=2", type_id: null, query: "geylang", sort: null, order: null,
      page: 2, object_ids: [], focus_id: null, selection_ids: [], graph: null});
  });

  it("registers the open document with its entities, and nothing while loading or missing", () => {
    // Given the loaded surveillance log.
    // Then the view names it, focuses it and lists its entities.
    expect(sourceDetailView({status: "ready", document}, "JD-TEXT-t1")).toEqual({view: "sources.detail",
      title: "Surveillance log 12", focus_id: "JD-TEXT-t1", object_ids: ["p01", "ph1"]});
    // Given a document naming 60 entities.
    const many = {...document, entity_ids: Array.from({length: 60}, (_, index) => `e${index}`)};
    // Then 50 are kept.
    expect(sourceDetailView({status: "ready", document: many}, "JD-TEXT-t1").object_ids).toEqual(
      Array.from({length: 50}, (_, index) => `e${index}`));
    // Given the page before the document has loaded.
    // Then the view names the URL's id only.
    expect(sourceDetailView({status: "loading", document: null}, "JD-TEXT-t1")).toEqual({view: "sources.detail",
      title: "Source document", focus_id: "JD-TEXT-t1", object_ids: []});
    for (const status of ["missing", "error"] as const) {
      // Given a hidden or unknown document, or a failed request.
      // Then the view says Not found and names nothing.
      expect(sourceDetailView({status, document: null}, "zz")).toEqual({view: "sources.detail", title: "Not found",
        focus_id: null, object_ids: []});
    }
  });
});

import {describe, expect, it} from "vitest";
import {entityDetailSchema, timelineSchema} from "./detailContracts";
import type {TimelineItem} from "./detailContracts";
import {detailView} from "./detailView";
import {manyTimeline, tanDetail, tanTimeline} from "./detailTestSupport";

const detail = entityDetailSchema.parse(tanDetail);
const timeline = (raw: unknown): TimelineItem[] => timelineSchema.parse(raw).items;

describe("the entity detail view", () => {
  it("registers the focus entity and up to 50 distinct related ids in timeline order", () => {
    // Given 60 timeline items naming 55 distinct entities, and a link back to the entity itself first.
    const [first] = timeline(tanTimeline);
    if (!first) throw new Error("No timeline item");
    const self: TimelineItem = {...first, link_id: "self", other: {id: "p01", type_id: "person", name: "Tan Wei Ming"}};
    // When the view is built for the loaded entity.
    const view = detailView({status: "ready", detail, items: [self, ...timeline(manyTimeline(60))]}, "person");
    // Then it names the entity and lists the first 50 distinct related ids, the focus excluded.
    expect(view).toEqual({view: "entities.detail", title: "Tan Wei Ming", type_id: "person", focus_id: "p01",
      object_ids: Array.from({length: 50}, (_, index) => `e${String(index + 1).padStart(2, "0")}`)});
    // And Tan Wei Ming's own timeline gives each related entity once.
    expect(detailView({status: "ready", detail, items: timeline(tanTimeline)}, "person").object_ids)
      .toEqual(["ph1", "ph2", "o1"]);
  });

  it("registers no ids while loading, for a missing entity or after a failure", () => {
    // Given the page before the entity has loaded.
    // Then the view names the screen and the URL's type only.
    expect(detailView({status: "loading", detail: null, items: []}, "person")).toEqual({view: "entities.detail",
      title: "Entity 360", type_id: "person", focus_id: null, object_ids: []});
    // Given a hidden or unknown entity, or a failed request, even with an earlier timeline.
    for (const status of ["missing", "error"] as const) {
      // Then the view says Not found and names nothing.
      expect(detailView({status, detail: null, items: timeline(tanTimeline)}, "person")).toEqual({view: "entities.detail",
        title: "Not found", type_id: null, focus_id: null, object_ids: []});
    }
  });
});

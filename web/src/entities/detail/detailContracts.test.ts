import {describe, expect, it} from "vitest";
import {entityDetailSchema, timelineSchema} from "./detailContracts";
import {manyTimeline, tanDetail, tanTimeline} from "./detailTestSupport";

type RawDetail = {object: Record<string, unknown>; assertions: Record<string, unknown>[]};

describe("the entity detail contracts", () => {
  it("parses the reader-projected object detail and defaults the omitted fields", () => {
    // Given Tan Wei Ming's reader-projected detail with the graph fields the page does not read.
    const parsed = entityDetailSchema.parse(tanDetail);
    // Then the object, definition and candidates parse and the extra keys are stripped.
    expect(parsed.object).toMatchObject({id: "p01", type_id: "person", name: "Tan Wei Ming", version: 3,
      name_source_id: "seed-ica", description: "Primary kingpin of Operation Jade Dragon."});
    expect(parsed.assertions).toHaveLength(12);
    expect(parsed.definition.properties.find(item => item.name === "idNumber")?.deprecated).toBe(true);
    expect(parsed.definition.properties.find(item => item.name === "name")?.deprecated).toBe(false);
    expect(parsed.source_labels["T0003"]).toBe("Intel unit Singapore APAC (T0003)");
    for (const key of ["links", "link_types", "violations", "value_types"]) expect(parsed).not.toHaveProperty(key);
    expect(parsed.assertions[0]?.source).toEqual({evidence_id: "JD-TEXT-t1", version: 1, locator: "line 1",
      quote: "Tan Wei Ming"});
    // And an object without pinned values or property sources gets empty maps.
    expect(parsed.object.pinned).toEqual({});
    const raw = tanDetail as RawDetail;
    const bare = entityDetailSchema.parse({...raw, object: {id: "p01", type_id: "person", name: "Tan Wei Ming", version: 1},
      assertions: [{id: "a1", object_id: "p01", property_name: "nationality", value: "Singaporean"}]});
    expect(bare.object).toMatchObject({description: "", properties: {}, name_source_id: "", property_sources: {}, pinned: {}});
    // And a candidate without proof, source, date or security gets null, "", null and null.
    expect(bare.assertions[0]).toEqual({id: "a1", object_id: "p01", property_name: "nationality", value: "Singaporean",
      source: null, data_source_id: "", source_date: null, security_level: null, reference: null});
    // And a version below 1 is refused.
    expect(entityDetailSchema.safeParse({...raw, object: {...raw.object, version: 0}}).success).toBe(false);
  });

  it("parses the timeline and refuses an unknown direction", () => {
    // Given Tan Wei Ming's timeline.
    const parsed = timelineSchema.parse(tanTimeline);
    // Then its four items parse in server order with their other ends.
    expect(parsed.items.map(item => [item.link_id, item.direction, item.other.id, item.date]))
      .toEqual([["l1", "outgoing", "ph1", "2025-06-10"], ["l2", "outgoing", "ph2", "2024-01-20"],
        ["l3", "outgoing", "o1", "2023-05-01"], ["l4", "incoming", "ph1", null]]);
    expect(parsed.truncated).toBe(false);
    // When an item has an unknown direction.
    const [first] = parsed.items;
    // Then the timeline is refused.
    expect(timelineSchema.safeParse({items: [{...first, direction: "sideways"}], truncated: false}).success).toBe(false);
    // And more than 500 items are refused.
    expect(timelineSchema.safeParse(manyTimeline(500)).success).toBe(true);
    expect(timelineSchema.safeParse(manyTimeline(501)).success).toBe(false);
  });
});

import {describe, expect, it} from "vitest";
import {presentationSchema} from "../../api/contracts";
import {presentation} from "../entitiesTestSupport";
import {timelineSchema} from "./detailContracts";
import type {TimelineItem} from "./detailContracts";
import {labelOptions, relationshipGroups} from "./relationshipGroups";
import {tanTimeline} from "./detailTestSupport";

const shown = presentationSchema.parse(presentation);
const items = (): TimelineItem[] => timelineSchema.parse(tanTimeline).items;
const vessel: TimelineItem = {link_id: "l9", type_id: "crewed", label: "CREWED", direction: "outgoing",
  other: {id: "v1", type_id: "vessel", name: "Jade Star"}, date: null, source_label: "MPA"};

describe("the relationship groups", () => {
  it("groups links by the other end's type in presentation order", () => {
    // Given Tan Wei Ming's links and a link to a type the presentation does not list, listed first.
    const groups = relationshipGroups([vessel, ...items()], shown, null);
    // Then organizations come before phones, as the presentation lists them, and the unlisted type comes last.
    expect(groups.map(group => [group.typeId, group.items.map(item => item.link_id)]))
      .toEqual([["organization", ["l3"]], ["phone", ["l1", "l2", "l4"]], ["vessel", ["l9"]]]);
    // And each group takes the presentation's label, colour and icon, with defaults for the unlisted type.
    expect(groups.map(group => [group.label, group.color, group.icon])).toEqual([
      ["Organization", "#f97316", "Building"], ["Phone", "#10b981", "Phone"], ["vessel", "#6b7280", "Circle"],
    ]);
    // And without a presentation every group keeps the defaults in first-seen order.
    expect(relationshipGroups(items(), null, null).map(group => [group.typeId, group.label, group.color, group.icon]))
      .toEqual([["phone", "phone", "#6b7280", "Circle"], ["organization", "organization", "#6b7280", "Circle"]]);
  });

  it("filters by link label and lists each label once", () => {
    // Given Tan Wei Ming's links.
    // Then each label is offered once, in first-seen order.
    expect(labelOptions(items())).toEqual(["USES", "OWNS", "BELONGS_TO"]);
    // When the USES label is chosen.
    const groups = relationshipGroups(items(), shown, "USES");
    // Then one phone group holds the two USES links.
    expect(groups.map(group => [group.typeId, group.items.map(item => item.link_id)])).toEqual([["phone", ["l1", "l2"]]]);
    expect(labelOptions([])).toEqual([]);
  });
});

import {describe, expect, it} from "vitest";
import {presentationSchema} from "../api/contracts";
import {entityDetailSchema} from "../entities/detail/detailContracts";
import {tanDetail} from "../entities/detail/detailTestSupport";
import {fieldsModel} from "../entities/detail/fieldRows";
import {presentation} from "../entities/entitiesTestSupport";
import {changeDraft, entityDraft, linkDraft, pinDraft, pinFromRow, retireDraft, taskDraft} from "./proposalDraft";

const cut = (text: string) => Array.from(text).slice(0, 200).join("");
const tan = {id: "p01", name: "Tan Wei Ming", type_id: "person"};
const phone = {id: "ph1", name: "+65 8777 8888", type_id: "phone"};

describe("the proposal drafts", () => {
  it("drafts a pin from a candidate row", () => {
    // Given the Malaysian nationality row of Tan Wei Ming's fields.
    const detail = entityDetailSchema.parse(tanDetail);
    const model = fieldsModel(detail, presentationSchema.parse(presentation).object_types["person"] ?? null);
    const group = model.groups.find(item => item.property === "nationality");
    const row = group?.rows.find(item => item.key === "a-nat-3");
    if (!group || !row) throw new Error("No Malaysian row");
    // When a pin is drafted from it.
    const pin = pinFromRow(detail, group, row);
    // Then the candidate carries the entity, its version, the property, the value, its source, date and proof.
    expect(pin).toEqual({object_id: "p01", object_name: "Tan Wei Ming", object_version: 3, property: "nationality",
      property_label: "Nationality", assertion_id: "a-nat-3", text: "Malaysian", source: "CNB Surveillance",
      source_date: "2022-01-01", evidence_id: "JD-TEXT-t1"});
    // And the draft selects that value under a title naming it.
    expect(pinDraft(pin)).toEqual({action: "select_property_value", pin, title: "Use “Malaysian” for Nationality"});
    // And a candidate without proof keeps a null evidence id.
    const bare = group.rows.find(item => item.key === "a-nat-2");
    if (!bare) throw new Error("No SPF row");
    expect(pinFromRow(detail, group, bare)).toMatchObject({assertion_id: "a-nat-2", evidence_id: null, source: "SPF"});
    // And a long value is cut to 200 code points.
    const long = {...pin, text: "🐉".repeat(250)};
    expect(pinDraft(long).title).toBe(cut(`Use “${"🐉".repeat(250)}” for Nationality`));
  });

  it("drafts retiring a link with its label and endpoints", () => {
    // Given a USES link from Tan Wei Ming to his phone.
    // Then the draft names the link, its endpoints and the title.
    expect(retireDraft({id: "l1", label: "USES", sourceName: "Tan Wei Ming", targetName: "+65 8777 8888"})).toEqual({
      action: "retire_link", entry: "graph_link", links: [{id: "l1", label: "USES · Tan Wei Ming → +65 8777 8888"}],
      title: "Retire USES: Tan Wei Ming → +65 8777 8888"});
    // Given only a link id, as the co-pilot passes it.
    // Then the draft names the id alone.
    expect(retireDraft({id: "l9"})).toEqual({action: "retire_link", entry: "graph_link", links: [{id: "l9"}],
      title: "Retire link l9"});
    expect(retireDraft({id: "l9", label: "USES"})).toEqual({action: "retire_link", entry: "graph_link", links: [{id: "l9"}],
      title: "Retire link l9"});
    // And a long title is cut to 200 code points.
    const long = "🐉".repeat(150);
    expect(retireDraft({id: "l3", label: "OWNS", sourceName: long, targetName: "Dragon Shipping"}).title)
      .toBe(cut(`Retire OWNS: ${long} → Dragon Shipping`));
  });

  it("drafts a new entity, a link between two entities, a change and a task", () => {
    // Given Tan Wei Ming and his phone.
    // Then a new entity draft proposes Create object, with the type when known and a source passage when given.
    expect(entityDraft("person")).toEqual({action: "create_object", entry: "evidence", parameters: {object_type: "person"}});
    expect(entityDraft()).toEqual({action: "create_object", entry: "evidence", parameters: {}});
    expect(entityDraft(undefined, {evidence_id: "JD-TEXT-t1", quote: "the Geylang stash house"})).toEqual({
      action: "create_object", entry: "evidence", parameters: {}, proof: {evidence_id: "JD-TEXT-t1",
        quote: "the Geylang stash house"}});
    // And a link draft names both entities from the graph pair entry, with the relationship when known.
    expect(linkDraft(tan, phone, "uses")).toEqual({action: "create_link", entry: "graph_pair", objects: [tan, phone],
      parameters: {link_type: "uses"}});
    expect(linkDraft(tan, phone)).toEqual({action: "create_link", entry: "graph_pair", objects: [tan, phone],
      parameters: {}});
    // And a change draft names the entity only, so every fitting type is offered.
    expect(changeDraft(tan)).toEqual({objects: [tan]});
    expect(changeDraft({id: "o1"})).toEqual({objects: [{id: "o1"}]});
    // And a task draft carries its title.
    expect(taskDraft("Check the Geylang lease")).toEqual({action: "create_task", title: "Check the Geylang lease"});
  });
});

import {describe, expect, it} from "vitest";
import {presentationSchema} from "../../api/contracts";
import {presentation} from "../entitiesTestSupport";
import {entityDetailSchema} from "./detailContracts";
import type {EntityDetail} from "./detailContracts";
import {canUse, fieldsModel, hasMore, visibleRows} from "./fieldRows";
import type {FieldGroup, FieldsModel} from "./fieldRows";
import {tanDetail} from "./detailTestSupport";

const person = presentationSchema.parse(presentation).object_types["person"] ?? null;
const tan = (): EntityDetail => entityDetailSchema.parse(tanDetail);

function withObject(change: (object: EntityDetail["object"]) => EntityDetail["object"]): EntityDetail {
  const detail = tan();
  return {...detail, object: change(detail.object)};
}

function withoutProperty(key: string): EntityDetail {
  return withObject(object => {
    const properties = {...object.properties};
    delete properties[key];
    return {...object, properties};
  });
}

function group(model: FieldsModel, property: string): FieldGroup {
  const found = model.groups.find(item => item.property === property);
  if (!found) throw new Error(`No group ${property}`);
  return found;
}

const flags = (item: FieldGroup) => item.rows.map(row => [row.key, row.primary, row.conflict]);

describe("the entity fields model", () => {
  it("puts the displayed value first and marks every differing value as a conflict", () => {
    // Given Tan Wei Ming, who shows "Singaporean" from ICA among four nationality candidates.
    const model = fieldsModel(tan(), person);
    // Then the displayed candidate leads, the others follow newest first, and only differing values are conflicts.
    expect(flags(group(model, "nationality"))).toEqual([
      ["a-nat-1", true, false], ["a-nat-2", false, false], ["a-nat-3", false, true], ["a-nat-4", false, true],
    ]);
    expect(flags(group(model, "dateOfBirth"))).toEqual([["a-dob-1", true, false], ["a-dob-2", false, true]]);
    // When the Malaysian candidate is pinned.
    const pinned = fieldsModel(withObject(object => ({...object, pinned: {nationality: "a-nat-3"}})), person);
    // Then it leads, and the Singaporean and Thai rows are conflicts.
    expect(flags(group(pinned, "nationality"))).toEqual([
      ["a-nat-3", true, false], ["a-nat-1", false, true], ["a-nat-2", false, true], ["a-nat-4", false, true],
    ]);
  });

  it("marks no row as displayed when the entity shows no value for the property", () => {
    // Given the retired ID Number property, which has a candidate but no displayed value.
    const model = fieldsModel(tan(), person);
    // Then its one row is neither displayed nor a conflict.
    expect(group(model, "idNumber").rows).toEqual([expect.objectContaining({key: "a-idn", assertionId: "a-idn",
      primary: false, conflict: false, text: "S7812345A", source: "ICA"})]);
    // When the displayed date of birth is absent.
    const hidden = fieldsModel(withoutProperty("dateOfBirth"), person);
    // Then both candidates are listed newest first, none displayed, and the newest is the reference.
    const rows = group(hidden, "dateOfBirth").rows;
    expect(rows.map(row => [row.key, row.sourceDate, row.primary, row.conflict])).toEqual([
      ["a-dob-1", "2024-05-01", false, false], ["a-dob-2", "2021-07-01", false, true],
    ]);
  });

  it("follows the presentation columns, then the definition, and lists no property without a readable value", () => {
    // Given Tan Wei Ming and the person presentation.
    const model = fieldsModel(tan(), person);
    // Then the groups follow the columns, then the definition; gender (null only), notes and properties are not groups.
    expect(model.groups.map(item => item.property))
      .toEqual(["name", "nationality", "dateOfBirth", "idType", "idNumber", "aliases"]);
    expect(model.groups.map(item => item.label))
      .toEqual(["Name", "Nationality", "Date of Birth", "ID Type", "ID Number (retired)", "Aliases"]);
    // And every listed group has at least one row with text.
    expect(model.groups.every(item => item.rows.length > 0 && item.rows.every(row => row.text !== ""))).toBe(true);
  });

  it("labels a retired property and keeps its rows", () => {
    // Given the deprecated ID Number property without a presentation.
    const model = fieldsModel(tan(), null);
    // Then its label says it is retired and its candidate stays.
    const idNumber = group(model, "idNumber");
    expect(idNumber.label).toBe("ID Number (retired)");
    expect(idNumber.rows.map(row => row.key)).toEqual(["a-idn"]);
    // And the name group still takes the definition label.
    expect(group(model, "name").label).toBe("Name");
  });

  it("fills source, source date and security, blank for a user value without a candidate", () => {
    // Given Tan Wei Ming.
    const model = fieldsModel(tan(), person);
    // Then a candidate row carries its source label, source date, security level and proof.
    expect(group(model, "nationality").rows[0]).toEqual({key: "a-nat-1", assertionId: "a-nat-1", text: "Singaporean",
      source: "ICA", sourceDate: "2024-05-01", security: "2", primary: true, conflict: false, evidenceId: "JD-TEXT-t1"});
    expect(group(model, "nationality").rows[3]).toMatchObject({key: "a-nat-4", sourceDate: "", security: "0"});
    // And the ID Type the user's Team recorded shows as a synthetic displayed row.
    expect(group(model, "idType").rows).toEqual([{key: "displayed:idType", assertionId: null, text: "NRIC",
      source: "Intel unit Singapore APAC (T0003)", sourceDate: "", security: "", primary: true, conflict: false,
      evidenceId: null}]);
  });

  it("shows three rows until the group is expanded", () => {
    // Given the four nationality candidates and the two dates of birth.
    const model = fieldsModel(tan(), person);
    const nationality = group(model, "nationality");
    // Then three rows show until the group is expanded.
    expect(visibleRows(nationality, false).map(row => row.key)).toEqual(["a-nat-1", "a-nat-2", "a-nat-3"]);
    expect(visibleRows(nationality, true)).toHaveLength(4);
    expect(hasMore(nationality)).toBe(true);
    expect(hasMore(group(model, "dateOfBirth"))).toBe(false);
    expect(visibleRows(group(model, "dateOfBirth"), false)).toHaveLength(2);
  });

  it("separates aliases, notes and the free-form properties grid", () => {
    // Given Tan Wei Ming.
    const model = fieldsModel(tan(), person);
    // Then aliases read as a list, notes come from the notes property and the grid from the properties object.
    expect(group(model, "aliases").rows[0]?.text).toBe("The Dragon, Ah Ming");
    expect(model.notes).toBe("Heads the cross-border syndicate.");
    expect(model.properties).toEqual([{key: "riskLevel", text: "critical"}, {key: "surveillanceActive", text: "true"}]);
    // When the entity has no notes property.
    // Then the description stands in for the notes.
    expect(fieldsModel(withoutProperty("notes"), person).notes).toBe("Primary kingpin of Operation Jade Dragon.");
    // When the properties value is a plain string.
    const text = fieldsModel(withObject(object => ({...object, properties: {...object.properties, properties: "watch list"}})),
      person);
    // Then it shows as one pair keyed properties.
    expect(text.properties).toEqual([{key: "properties", text: "watch list"}]);
    // When there is neither a properties value nor a description or notes.
    const empty = fieldsModel(withObject(object => {
      const properties = {...object.properties};
      delete properties["notes"];
      delete properties["properties"];
      return {...object, description: "", properties};
    }), person);
    // Then both are empty.
    expect(empty.notes).toBe("");
    expect(empty.properties).toEqual([]);
  });

  it("offers Use this value on candidate rows that are not displayed", () => {
    // Given Tan Wei Ming.
    const model = fieldsModel(tan(), person);
    const usable = (property: string) => group(model, property).rows.map(row => [row.key, canUse(row)]);
    // Then displayed rows and the synthetic row offer nothing, and every other candidate offers Use this value.
    expect(usable("nationality")).toEqual([["a-nat-1", false], ["a-nat-2", true], ["a-nat-3", true], ["a-nat-4", true]]);
    expect(usable("idType")).toEqual([["displayed:idType", false]]);
    expect(usable("name")).toEqual([["a-name", false]]);
    // And a group with no displayed value offers it on every candidate row.
    expect(usable("idNumber")).toEqual([["a-idn", true]]);
  });
});

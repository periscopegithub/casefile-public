import {describe, expect, it} from "vitest";
import {presentationSchema} from "../api/contracts";
import {presentation} from "../entities/entitiesTestSupport";
import {actionTypeListSchema, typeRegistrySchema} from "./proposalContracts";
import type {ActionParameter, ActionType, ActionTypeEntry} from "./proposalContracts";
import {
  changesGraph, linkEndpoints, linkTypeOptions, needsProof, objectTypeOptions, prefill, proposableTypes, swap, swappable,
} from "./proposalTypes";
import {builtinEntries, customEntries, registry} from "./proposalsTestSupport";

const entries: ActionTypeEntry[] = actionTypeListSchema.parse([...builtinEntries as unknown[], ...customEntries as unknown[]]);
const types = typeRegistrySchema.parse(registry);
const shown = presentationSchema.parse(presentation);
const ids = (list: readonly ActionTypeEntry[]) => list.map(entry => entry.definition.id);

function definitionOf(id: string): ActionType {
  const found = entries.find(entry => entry.definition.id === id);
  if (!found) throw new Error(`No action type ${id}`);
  return found.definition;
}

function parameterOf(id: string, name: string): ActionParameter {
  const found = definitionOf(id).parameters.find(item => item.name === name);
  if (!found) throw new Error(`No parameter ${name}`);
  return found;
}

const tan = {id: "p01", name: "Tan Wei Ming", type_id: "person"};
const phone = {id: "ph1", name: "+65 8777 8888", type_id: "phone"};
const otherPhone = {id: "ph2", name: "+65 9123 4567", type_id: "phone"};
const shipping = {id: "o1", name: "Dragon Shipping", type_id: "organization"};
const typeOf = (id: string) => ({p01: "person", ph1: "phone", o1: "organization", P1: "person", O1: "organization"} as
  Readonly<Record<string, string>>)[id];

describe("the proposable action types", () => {
  it("offers active types outside the property panel and the schema screen", () => {
    // Given the built-ins and the custom types.
    // When nothing is drafted.
    // Then every active type is offered except the property-panel and schema types and those needing two sources.
    expect(ids(proposableTypes(entries))).toEqual(["create_task", "complete_task", "merge_entities", "unmerge_entities",
      "create_object", "create_link", "retire_link", "cite_meeting", "record_employment"]);
    expect(ids(proposableTypes(entries, {}))).toEqual(ids(proposableTypes(entries)));
  });

  it("filters by entry point", () => {
    // Given the built-ins and the custom types.
    // Then each entry point offers only its own types, in server order.
    expect(ids(proposableTypes(entries, {entry: "graph_link"}))).toEqual(["retire_link"]);
    expect(ids(proposableTypes(entries, {entry: "graph_pair"}))).toEqual(["create_link", "record_employment"]);
    expect(ids(proposableTypes(entries, {entry: "evidence"}))).toEqual(["create_object"]);
  });

  it("filters by the drafted entities' types", () => {
    // Given one drafted person.
    // Then only types with an object slot for a person are offered.
    expect(ids(proposableTypes(entries, {objects: [tan]})))
      .toEqual(["merge_entities", "unmerge_entities", "create_link", "cite_meeting", "record_employment"]);
    // Given one drafted phone.
    // Then the employment type, whose slots take a person and an organization, is not offered.
    expect(ids(proposableTypes(entries, {objects: [phone]})))
      .toEqual(["merge_entities", "unmerge_entities", "create_link", "cite_meeting"]);
    // Given a person and an organization from a graph pair.
    expect(ids(proposableTypes(entries, {entry: "graph_pair", objects: [tan, shipping]})))
      .toEqual(["create_link", "record_employment"]);
    // Given two phones from a graph pair.
    expect(ids(proposableTypes(entries, {entry: "graph_pair", objects: [phone, otherPhone]}))).toEqual(["create_link"]);
    // Given two phones without an entry point.
    // Then types with one object slot cannot take both.
    expect(ids(proposableTypes(entries, {objects: [phone, otherPhone]}))).toEqual(["merge_entities", "create_link"]);
  });

  it("prefills object and link parameters in order and honours typed slots", () => {
    // Given a type with two object slots, a text parameter and a link parameter.
    const base = definitionOf("record_employment");
    const untyped: ActionType = {...base, parameters: [
      {name: "person", label: "Person", kind: "object", required: true, max_length: 500, object_types: [], link_types: []},
      {name: "note", label: "Note", kind: "text", required: false, max_length: 500, object_types: [], link_types: []},
      {name: "employer", label: "Employer", kind: "object", required: true, max_length: 500, object_types: [], link_types: []},
      {name: "link", label: "Link", kind: "link", required: true, max_length: 500, object_types: [], link_types: []},
    ]};
    // When a draft names two records, a link and a kept note.
    // Then the records fill the object slots in order, the link fills the link slot and the note is kept.
    expect(prefill(untyped, {objects: [{id: "P1"}, {id: "O1"}], links: [{id: "L1"}], parameters: {note: "kept"}}))
      .toEqual({person: "P1", employer: "O1", link: "L1", note: "kept"});
    // When the slots are typed and the records arrive in the other order.
    const typed: ActionType = {...untyped, parameters: untyped.parameters.map(item =>
      item.name === "person" ? {...item, object_types: ["person"]}
        : item.name === "employer" ? {...item, object_types: ["organization"]} : item)};
    // Then each record goes to the slot its type fits.
    expect(prefill(typed, {objects: [{id: "O1"}, {id: "P1"}]}, typeOf)).toEqual({person: "P1", employer: "O1"});
    // And a link draft fills From and To in order and keeps its relationship.
    expect(prefill(definitionOf("create_link"), {objects: [tan, phone], parameters: {link_type: "uses"}}))
      .toEqual({link_type: "uses", source: "p01", target: "ph1"});
  });

  it("knows which types change the graph and which need proof", () => {
    // Given the built-ins and the custom types.
    // Then creating objects and links and retiring links change the graph, tasks and merges do not.
    for (const id of ["create_object", "create_link", "retire_link", "record_employment"]) {
      expect(changesGraph(definitionOf(id)), id).toBe(true);
    }
    for (const id of ["merge_entities", "unmerge_entities", "create_task", "complete_task", "cite_meeting"]) {
      expect(changesGraph(definitionOf(id)), id).toBe(false);
    }
    // And only a type asking for a source or a quote needs proof.
    expect(needsProof(definitionOf("cite_meeting"))).toBe(true);
    expect(needsProof(definitionOf("wide_proof"))).toBe(true);
    expect(needsProof(definitionOf("create_link"))).toBe(false);
  });

  it("offers active link types allowed for the endpoints and active object types", () => {
    // Given the Relationship parameter of Create link.
    const relationship = parameterOf("create_link", "link_type");
    const option = (id: string, label: string) => ({id, label});
    // Then a person and a phone allow only USES, with the presentation label.
    expect(linkTypeOptions(types, shown, relationship, ["person", "phone"])).toEqual([option("uses", "USES")]);
    // And a person and an organization allow OWNS and Employed, never the deprecated Contracted.
    expect(linkTypeOptions(types, shown, relationship, ["person", "organization"]))
      .toEqual([option("owns", "OWNS"), option("employed", "Employed")]);
    expect(linkTypeOptions(types, shown, relationship, ["phone", "person"])).toEqual([]);
    // And without both endpoints every active link type is offered.
    expect(linkTypeOptions(types, shown, relationship, null))
      .toEqual([option("uses", "USES"), option("owns", "OWNS"), option("employed", "Employed")]);
    expect(linkTypeOptions(null, shown, relationship, null)).toEqual([]);
    // And the endpoints are the types of the chosen From and To records.
    const createLink = definitionOf("create_link");
    expect(linkEndpoints(createLink, "link_type", {source: "p01", target: "ph1"}, typeOf)).toEqual(["person", "phone"]);
    expect(linkEndpoints(createLink, "link_type", {source: "p01"}, typeOf)).toBeNull();
    // And the Object type parameter offers the active object types only, with presentation labels.
    expect(objectTypeOptions(types, shown, parameterOf("create_object", "object_type")))
      .toEqual([option("person", "Person"), option("organization", "Organization"), option("phone", "Phone")]);
    // And untyped endpoints can be swapped while typed ones cannot.
    expect(swappable(createLink)).toBe("From and To");
    expect(swappable(definitionOf("record_employment"))).toBe("");
    expect(swap(createLink, {link_type: "uses", source: "p01", target: "ph1"}))
      .toEqual({link_type: "uses", source: "ph1", target: "p01"});
  });
});

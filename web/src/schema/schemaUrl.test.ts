import {describe, expect, it} from "vitest";
import {normalizeView} from "../copilot/viewContextContract";
import {routeTabs} from "../router/routes";
import {SCHEMA_URL_OPTIONS, schemaHref, schemaParsers} from "./schemaUrl";
import {SCHEMA_TAB_LABELS, schemaView} from "./schemaView";

const rest = {query: "", sort: null, order: null, page: 1, object_ids: [], selection_ids: [], graph: null};

describe("the schema URL", () => {
  it("builds schema deep links in key order", () => {
    // Given no keys, keys out of order and empty keys.
    // Then the link names the non-empty keys in the order tab, kind, type, action.
    expect(schemaHref()).toBe("/schema");
    expect(schemaHref({type: "shipment", kind: "object", tab: "types"})).toBe("/schema?tab=types&kind=object&type=shipment");
    expect(schemaHref({action: "record_employment", tab: "actions"})).toBe("/schema?tab=actions&action=record_employment");
    expect(schemaHref({tab: "types", type: ""})).toBe("/schema?tab=types");
    expect(schemaHref({kind: "link", type: "a/b"})).toBe("/schema?kind=link&type=a%2Fb");
    // And the URL state reads the two tabs and four kinds with their defaults and pushes a history entry.
    expect(routeTabs.schema).toEqual(["types", "actions"]);
    expect(schemaParsers.tab.defaultValue).toBe("types");
    expect(schemaParsers.tab.parse("zzz")).toBeNull();
    expect(schemaParsers.kind.defaultValue).toBe("object");
    expect(["object", "link", "value", "interface", "zzz"].map(kind => schemaParsers.kind.parse(kind)))
      .toEqual(["object", "link", "value", "interface", null]);
    expect([schemaParsers.type.defaultValue, schemaParsers.action.defaultValue]).toEqual(["", ""]);
    expect(SCHEMA_URL_OPTIONS).toEqual({shallow: false, history: "push"});
  });

  it("sends the type id only for an object type", () => {
    // Given an object type, a link type, no type and an action type in the URL.
    const types = {tab: "types", kind: "object", type: "shipment", action: ""} as const;
    // Then the view names the tab, focuses the selected item and sends a type id for the object type only.
    expect(SCHEMA_TAB_LABELS).toEqual({types: "Types", actions: "Action types"});
    expect(schemaView(types)).toEqual({view: "schema", title: "Schema · Types", object_ids: [], type_id: "shipment",
      focus_id: "shipment"});
    expect(schemaView({...types, kind: "link", type: "ships"})).toEqual({view: "schema", title: "Schema · Types",
      object_ids: [], type_id: null, focus_id: "ships"});
    expect(schemaView({...types, type: ""})).toEqual({view: "schema", title: "Schema · Types", object_ids: [],
      type_id: null, focus_id: null});
    expect(schemaView({tab: "actions", kind: "object", type: "shipment", action: "record_employment"})).toEqual({
      view: "schema", title: "Schema · Action types", object_ids: [], type_id: null, focus_id: "record_employment"});
    // And the registered snapshot matches the co-pilot's view contract.
    expect(normalizeView(schemaView(types), "/schema?tab=types&kind=object&type=shipment")).toEqual({view: "schema",
      title: "Schema · Types", route: "/schema?tab=types&kind=object&type=shipment", type_id: "shipment", ...rest,
      focus_id: "shipment"});
  });
});

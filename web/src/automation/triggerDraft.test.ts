import {describe, expect, it} from "vitest";
import type {ActionParameter} from "../proposals/proposalContracts";
import {editorActions, editorEntry, editorRegistry} from "./automationFixtures";
import {bindingChoices, definitionFrom, draftFrom, effectActions, localProblems, toDraft, toFilter} from "./triggerDraft";

const registry = editorRegistry;
const actions = editorActions;
const entry = editorEntry;
const review = actions.find(item => item.definition.id === "review_shipment")?.definition;

describe("trigger editor", () => {
  it("mirrors the server's binding rules", () => {
    // Given the review_shipment parameters: a shipment object, a note and a route link.
    const [shipment, note, route] = review?.parameters ?? [];
    if (!shipment || !note || !route) throw new TypeError("fixture");
    // Then each binds only where the server allows it, and only active proposable actions are offered.
    expect(bindingChoices(shipment, "shipment", false)).toEqual(["object"]);
    expect(bindingChoices(shipment, "party", false)).toEqual([]);
    expect(bindingChoices(note, "shipment", false)).toEqual(["literal"]);
    expect(bindingChoices(route, "shipment", false)).toEqual([]);
    expect(bindingChoices(route, "shipment", true)).toEqual(["link"]);
    expect(effectActions(actions).map(item => item.definition.id)).toEqual(["create_task", "review_shipment"]);
  });

  it("round-trips a saved definition into the next version and reports what the form can check", () => {
    // Given a saved trigger.
    const value = entry();
    const draft = draftFrom(value);
    // Then its draft rebuilds the same definition as the next version.
    expect(definitionFrom(draft, value.definition.id, 2, registry)).toEqual({...value.definition, version: 2});
    // And a draft without a label, bindings, citation or rate reports the four problems the form can check.
    const problems = localProblems({...draft, label: "", bindings: {}, cite: false, perHour: "0"}, registry, actions, false);
    expect(Object.fromEntries(problems)).toEqual({
      label: "Give the trigger a label", "effect.parameters.shipment": "This parameter needs a value",
      "effect.cite_source": "This action needs evidence; cite the change's source", max_per_hour: "Choose 1 to 100 per hour",
    });
  });

  it("turns filter drafts into filters and back", () => {
    // Given a range, a list, a boolean equality and a missing filter.
    const range = toDraft({property: "declared_crates", op: "range", gte: 50});
    const list = toDraft({property: "incoterm", op: "in", values: ["FOB", "CIF"]});
    const flag = toDraft({property: "insured", op: "equals", value: true});
    const missing = toDraft({property: "name", op: "missing"});
    // Then each draft shows the operands as text.
    expect([range.first, range.second]).toEqual(["50", ""]);
    expect(list.first).toBe("FOB, CIF");
    expect(flag.first).toBe("true");
    expect(new Set([range.key, list.key, flag.key, missing.key]).size).toBe(4);
    // And each becomes the filter it came from, typed by the property's kind.
    expect(toFilter(range, "integer")).toEqual({property: "declared_crates", op: "range", gte: 50});
    expect(toFilter({...range, second: "90"}, "integer")).toEqual({property: "declared_crates", op: "range", gte: 50,
      lte: 90});
    expect(toFilter(list, "text")).toEqual({property: "incoterm", op: "in", values: ["FOB", "CIF"]});
    expect(toFilter(flag, "boolean")).toEqual({property: "insured", op: "equals", value: true});
    expect(toFilter(missing, "text")).toEqual({property: "name", op: "missing"});
    expect(toFilter({...range, first: "lots"}, "integer")).toEqual({property: "declared_crates", op: "range", gte: "lots"});
  });

  it("offers literal text only for text, object type and link type parameters", () => {
    // Given a parameter of each kind the action contract knows, and one kind it does not.
    const of = (kind: string) => ({name: "p", label: "P", kind, required: false, max_length: 200, object_types: [],
      link_types: []}) as unknown as ActionParameter;
    // Then literal text is offered for exactly the text, object type and link type kinds.
    expect(["text", "object_type", "link_type", "task", "object", "link", "label"]
      .map(kind => [kind, bindingChoices(of(kind), "shipment", false).includes("literal")]))
      .toEqual([["text", true], ["object_type", true], ["link_type", true], ["task", false], ["object", false],
        ["link", false], ["label", false]]);
  });
});

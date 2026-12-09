import {describe, expect, it, vi} from "vitest";
import {changeDraft, entityDraft, linkDraft, retireDraft, taskDraft} from "../proposals/proposalDraft";
import type {AnswerOrigin} from "../proposals/proposalDraft";
import {UI_ACTIONS, graphSeed, navigateHref, parseStep, proposeDraft} from "./uiActions";
import type {UiActionId, UiStep} from "./uiActions";

const {readFileSync} = await vi.importActual<{readonly readFileSync: (path: URL, encoding: "utf8") => string}>("node:fs");

type StepOf<K extends UiActionId> = Extract<UiStep, {readonly action: K}>;
const step = <K extends UiActionId>(action: K, params: StepOf<K>["params"]): StepOf<K> =>
  ({action, label: "Step", params}) as StepOf<K>;
const ids = (count: number) => Array.from({length: count}, (_, index) => `o${index}`);
const origin: AnswerOrigin = {kind: "assistant", conversation_id: "c1", turn_id: "t2", sequence: 2};

const VALID: {readonly [K in UiActionId]: Record<string, unknown>} = {
  open_entity: {object_id: "p1"},
  open_entities: {type_id: "person", q: "tan"},
  open_compare: {object_ids: ["a", "b"]},
  open_graph: {object_ids: ["a"]},
  open_review: {proposal_id: "p1"},
  open_source: {evidence_id: "E1"},
  graph_expand: {object_id: "a"},
  graph_find_path: {from_id: "a", to_id: "b"},
  graph_filter_types: {type_ids: ["person"]},
  graph_select: {object_ids: ["a", "b"]},
  propose_link: {source_id: "a", target_id: "b", link_type_id: "uses"},
  propose_entity: {type_id: "person"},
  propose_change: {object_id: "a"},
  propose_retire_link: {link_id: "l1"},
  propose_task: {title: "Check the manifest"},
  ask: {question: "What links these two?"},
};

describe("the co-pilot action registry", () => {
  it("mirrors the backend action catalog v1 exactly", () => {
    // Given the backend's catalog fixture.
    const fixture: unknown = JSON.parse(readFileSync(new URL("../../../tests/fixtures/ui-actions-v1.json", import.meta.url), "utf8"));
    // Then the client registry holds the same 16 actions in the same order with the same values.
    expect(UI_ACTIONS).toHaveLength(16);
    expect(UI_ACTIONS).toEqual(fixture);
  });

  it("accepts each action's parameters within the catalog bounds", () => {
    // Given one valid parameter object for every catalog action.
    expect(Object.keys(VALID)).toEqual(UI_ACTIONS.map(action => action.id));
    for (const [action, params] of Object.entries(VALID)) {
      // When the step is parsed.
      const parsed = parseStep({label: `Run ${action}`, action, params});
      // Then it is returned as given.
      expect(parsed, action).toEqual({action, label: `Run ${action}`, params});
    }
    // And optional parameters may be left out.
    expect(parseStep({label: "Open review", action: "open_review", params: {}})).toEqual(
      {action: "open_review", label: "Open review", params: {}});
    expect(parseStep({label: "New entity", action: "propose_entity", params: {}})).toEqual(
      {action: "propose_entity", label: "New entity", params: {}});
    // And the ends of the list bounds are accepted.
    expect(parseStep({label: "Compare", action: "open_compare", params: {object_ids: ids(10)}})).not.toBeNull();
    expect(parseStep({label: "Filter", action: "graph_filter_types", params: {type_ids: ids(20)}})).not.toBeNull();
    expect(parseStep({label: "Open", action: "open_entity", params: {object_id: "x".repeat(80)}})).not.toBeNull();
  });

  it("refuses missing, extra, oversized, repeated or equal-ended parameters", () => {
    // Given parameter objects that break the catalog's bounds.
    const refused: readonly (readonly [string, unknown])[] = [
      ["open_entity", {}],
      ["open_source", {evidence_id: "E1", extra: "x"}],
      ["open_entity", {object_id: "x".repeat(81)}],
      ["open_entity", {object_id: ""}],
      ["open_entities", {type_id: "person", q: ""}],
      ["open_entities", {type_id: "person", q: "x".repeat(201)}],
      ["open_compare", {object_ids: ["a"]}],
      ["open_compare", {object_ids: ids(11)}],
      ["open_compare", {object_ids: ["a", "a"]}],
      ["open_graph", {object_ids: []}],
      ["graph_select", {object_ids: ["a", "b", "a"]}],
      ["graph_filter_types", {type_ids: ids(21)}],
      ["graph_find_path", {from_id: "a", to_id: "a"}],
      ["propose_link", {source_id: "a", target_id: "a"}],
      ["propose_task", {title: "   "}],
      ["propose_task", {title: "x".repeat(121)}],
      ["ask", {question: "Hi"}],
      ["ask", {question: "x".repeat(301)}],
      ["ask", {question: 42}],
      ["ask", null],
    ];
    for (const [action, params] of refused) {
      // When each is parsed.
      // Then no step is returned.
      expect(parseStep({label: "Step", action, params}), `${action} ${JSON.stringify(params)}`).toBeNull();
    }
  });

  it("refuses an action outside the catalog", () => {
    // Given a step naming an action the catalog does not hold.
    // When it is parsed.
    // Then no step is returned.
    expect(parseStep({label: "Approve it", action: "approve_proposal", params: {}})).toBeNull();
    expect(parseStep({label: "Approve it", action: "approve_proposal", params: {proposal_id: "p1"}})).toBeNull();
  });

  it("builds the navigate address for each navigate action", () => {
    // Given one step per navigate action except open_entity, which reads the entity first.
    // When the address is built.
    // Then each points at its Ontograph screen.
    expect(navigateHref(step("open_entities", {type_id: "person", q: "tan"}))).toBe("/entities?type=person&q=tan");
    expect(navigateHref(step("open_entities", {type_id: "person"}))).toBe("/entities?type=person");
    expect(navigateHref(step("open_compare", {object_ids: ["a", "b"]}))).toBe("/entities/compare?ids=a,b");
    expect(navigateHref(step("open_graph", {object_ids: ["a"]}))).toBe("/graph?seed=a");
    expect(navigateHref(step("open_review", {}))).toBe("/review");
    expect(navigateHref(step("open_review", {proposal_id: "p1"}))).toBe("/review?tab=all&proposal=p1");
    expect(navigateHref(step("open_source", {evidence_id: "E1"}))).toBe("/sources/E1");
  });

  it("builds the prefilled draft for each propose action with the answer's origin", () => {
    // Given one step per propose action.
    const link = step("propose_link", {source_id: "a", target_id: "b", link_type_id: "uses"});
    const entity = step("propose_entity", {type_id: "person"});
    const change = step("propose_change", {object_id: "a"});
    const retire = step("propose_retire_link", {link_id: "l1"});
    const task = step("propose_task", {title: "Check the manifest"});
    // When each draft is built with the answer's origin.
    // Then it equals the proposal builders' draft plus that origin.
    expect(proposeDraft(link, origin)).toEqual({...linkDraft({id: "a"}, {id: "b"}, "uses"), origin});
    expect(proposeDraft(entity, origin)).toEqual({...entityDraft("person"), origin});
    expect(proposeDraft(change, origin)).toEqual({...changeDraft({id: "a"}), origin});
    expect(proposeDraft(retire, origin)).toEqual({...retireDraft({id: "l1"}), origin});
    expect(proposeDraft(task, origin)).toEqual({...taskDraft("Check the manifest"), origin});
    // And without an origin the draft carries none.
    expect(proposeDraft(link)).toEqual(linkDraft({id: "a"}, {id: "b"}, "uses"));
    expect(proposeDraft(step("propose_link", {source_id: "a", target_id: "b"}))).toEqual(linkDraft({id: "a"}, {id: "b"}));
    expect(proposeDraft(step("propose_entity", {}))).toEqual(entityDraft());
    expect(proposeDraft(change)).toEqual(changeDraft({id: "a"}));
    expect(proposeDraft(retire)).toEqual(retireDraft({id: "l1"}));
    expect(proposeDraft(task)).toEqual(taskDraft("Check the manifest"));
    expect(proposeDraft(task)).not.toHaveProperty("origin");
  });

  it("uses the trimmed title for a proposed task", () => {
    // Given a task step whose title has spaces around it.
    const parsed = parseStep({label: "Task", action: "propose_task", params: {title: "  Check the manifest  "}});
    // Then the parsed step and its draft carry the trimmed title.
    expect(parsed).toEqual({action: "propose_task", label: "Task", params: {title: "Check the manifest"}});
    if (parsed?.action !== "propose_task") throw new Error("No task step");
    expect(proposeDraft(parsed)).toEqual(taskDraft("Check the manifest"));
  });

  it("seeds the graph with the step's entities", () => {
    // Given one step per present action.
    // When the graph seed is built.
    // Then it holds the entities the command needs on the canvas.
    expect(graphSeed(step("graph_expand", {object_id: "tan"}))).toEqual(["tan"]);
    expect(graphSeed(step("graph_find_path", {from_id: "tan", to_id: "som"}))).toEqual(["tan", "som"]);
    expect(graphSeed(step("graph_select", {object_ids: ["tan", "som"]}))).toEqual(["tan", "som"]);
    expect(graphSeed(step("graph_filter_types", {type_ids: ["person"]}))).toEqual([]);
  });
});

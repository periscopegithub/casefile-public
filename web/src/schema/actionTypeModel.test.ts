import {describe, expect, it} from "vitest";
import {actionTypeListSchema} from "../proposals/proposalContracts";
import {ACTION_STARTER, editText, reviewText} from "./actionTypeModel";
import {actionEntry, actionTypesJson} from "./schemaFixtures";

describe("the action type model", () => {
  it("starts a new type from a template without proposer roles", () => {
    // Given the template a new action type starts from.
    // Then it is the old starter with an approver review and no proposer roles.
    expect(ACTION_STARTER).toEqual({
      id: "record_relationship",
      label: "Record relationship",
      description: "Link two objects, citing the source that records the relationship.",
      parameters: [
        {name: "source", label: "From", kind: "object", object_types: []},
        {name: "target", label: "To", kind: "object", object_types: []},
      ],
      edits: [{op: "create_link", type: "LINK_TYPE_ID", source: "$source", target: "$target"}],
      review: "approver",
      evidence: {min_sources: 1, quote_required: true},
      entry: "graph_pair",
    });
    expect(Object.keys(ACTION_STARTER)).not.toContain("proposers");
  });

  it("writes each review as review: approver or review: automatic", () => {
    // Given the two review modes.
    // Then each reads in small letters after "review:".
    expect(reviewText("approver")).toBe("review: approver");
    expect(reviewText("automatic")).toBe("review: automatic");
  });

  it("parses the action type list", () => {
    // Given the server's list with one entry still sending proposer roles.
    const raw = [...actionTypesJson, {...actionTypesJson[0], definition: {...actionTypesJson[0]?.definition,
      id: "older", proposers: ["any"]}}];
    const parsed = actionTypeListSchema.parse(raw);
    // Then every entry parses, drafts default to null and proposer roles are dropped.
    expect(parsed.map(item => item.definition.id)).toEqual(["create_task", "create_link", "record_employment", "older"]);
    expect(parsed.map(item => item.draft?.version ?? null)).toEqual([null, null, 2, null]);
    expect(parsed.some(item => "proposers" in item.definition)).toBe(false);
    expect(parsed.map(item => item.definition.review)).toEqual(["automatic", "approver", "approver", "automatic"]);
  });

  it("starts a new version from the saved draft without its version number", () => {
    // Given record_employment with draft v2 saved beside active v1.
    const text = editText(actionEntry("record_employment"));
    // Then the editor text is the draft, pretty-printed, without a version.
    const value = JSON.parse(text) as Record<string, unknown>;
    expect(value["label"]).toBe("Record employment (v2)");
    expect(Object.keys(value)).not.toContain("version");
    expect(text).toContain('\n  "label": "Record employment (v2)"');
    // And a type without a draft starts from its definition.
    expect(JSON.parse(editText(actionEntry("create_link"))) as unknown).toMatchObject({id: "create_link",
      label: "Create link"});
  });
});

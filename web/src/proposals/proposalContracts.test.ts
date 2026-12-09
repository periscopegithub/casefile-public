import {describe, expect, it} from "vitest";
import {
  actionTypeListSchema, proposalReceiptSchema, sourceDocumentSchema, sourcePageSchema, typeRegistrySchema,
  workspaceVersionSchema,
} from "./proposalContracts";
import {builtinEntries, customEntries, documents, registry, workspaceVersion} from "./proposalsTestSupport";

type Entry = {definition: Record<string, unknown> & {parameters: Record<string, unknown>[]}};

describe("the proposal contracts", () => {
  it("parses the built-in action types as the server lists them and refuses the old review values", () => {
    // Given the nine built-ins and the custom types as GET /api/action-types lists them.
    const builtins = actionTypeListSchema.parse(builtinEntries);
    const customs = actionTypeListSchema.parse(customEntries);
    // Then every built-in parses with approver review, in registry order.
    expect(builtins.map(entry => entry.definition.id)).toEqual(["create_task", "complete_task", "merge_entities",
      "unmerge_entities", "select_property_value", "create_object", "create_link", "retire_link", "change_type"]);
    expect(builtins.every(entry => entry.definition.review === "approver" && entry.builtin)).toBe(true);
    expect(customs.map(entry => [entry.definition.id, entry.active_version])).toEqual([["cite_meeting", 2],
      ["draft_only", null], ["record_employment", 2], ["wide_proof", 1]]);
    expect(customs[0]?.draft).toBeNull();
    // When a definition uses an old review value or a marking parameter.
    const [first] = builtinEntries as Entry[];
    if (!first) throw new Error("No built-in");
    const oldReview = {...first, definition: {...first.definition, review: "any_reviewer"}};
    const marking = {...first, definition: {...first.definition, parameters: [{name: "marking", label: "Marking",
      kind: "marking", required: true, max_length: 500, object_types: [], link_types: []}]}};
    // Then it is refused.
    expect(actionTypeListSchema.safeParse([oldReview]).success).toBe(false);
    expect(actionTypeListSchema.safeParse([marking]).success).toBe(false);
  });

  it("parses the workspace version, open tasks, the type registry, sources and the receipt", () => {
    // Given the projected workspace.
    const workspace = workspaceVersionSchema.parse(workspaceVersion);
    // Then the version and the tasks parse and the rest is stripped.
    expect(workspace).toEqual({meta: {version: 7}, tasks: [{id: "t1", title: "Check the Geylang lease", status: "open"},
      {id: "t2", title: "Close the old lead", status: "done"}]});
    expect(workspaceVersionSchema.parse({meta: {version: 1}}).tasks).toEqual([]);
    expect(workspaceVersionSchema.safeParse({meta: {version: 0}}).success).toBe(false);
    // Given the type registry.
    const types = typeRegistrySchema.parse(registry);
    // Then object types, link types, statuses and allowed pairs parse.
    expect(types.object_types.map(entry => [entry.id, entry.status])).toEqual([["person", "active"],
      ["organization", "active"], ["phone", "active"], ["vessel", "deprecated"]]);
    expect(types.link_types.map(entry => [entry.id, entry.definition.directional, entry.definition.allowed_pairs]))
      .toEqual([
        ["uses", false, [{source: "person", target: "phone"}]],
        ["owns", true, [{source: "person", target: "organization"}, {source: "organization", target: "person"}]],
        ["employed", true, [{source: "person", target: "organization"}]],
        ["contracted", true, [{source: "person", target: "organization"}]],
      ]);
    // Given a page of sources and one source document.
    const [surveillance] = documents as Record<string, unknown>[];
    const page = sourcePageSchema.parse({items: [{id: "JD-TEXT-t1", title: "Surveillance log 12", kind: "text",
      occurred_at: "2025-06-10T08:30:00Z", source_label: "CNB Surveillance"}], total: 1, page: 1, per_page: 10});
    const document = sourceDocumentSchema.parse(surveillance);
    // Then both parse with the text the quote is checked against.
    expect(page.items[0]?.title).toBe("Surveillance log 12");
    expect(document).toEqual({id: "JD-TEXT-t1", title: "Surveillance log 12", kind: "text",
      content: "Tan Wei Ming was seen using +65 8777 8888 at the Geylang stash house.",
      occurred_at: "2025-06-10T08:30:00Z", locator: "line 1", version: 1, source_label: "CNB Surveillance"});
    expect(sourcePageSchema.safeParse({items: [{id: "x", title: "x", kind: "video", occurred_at: "", source_label: ""}],
      total: 1, page: 1, per_page: 10}).success).toBe(false);
    // Given the server's receipt for a proposal.
    const receipt = {id: "prop-1", status: "pending", proposer_team_id: "T0003", title: "Tan Wei Ming uses a phone",
      expected_version: 7};
    // Then only its id, status and source date are kept.
    expect(proposalReceiptSchema.parse(receipt)).toEqual({id: "prop-1", status: "pending"});
    expect(proposalReceiptSchema.parse({...receipt, status: "approved", source_date: "2026-11-01"}))
      .toEqual({id: "prop-1", status: "approved", source_date: "2026-11-01"});
  });
});

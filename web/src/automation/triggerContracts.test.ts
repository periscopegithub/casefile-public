import {describe, expect, it} from "vitest";
import {workspaceProposalSchema} from "../review/reviewContracts";
import {OUTCOME_LABELS, PAUSE_TEXT, triggerEntrySchema, triggerFiringSchema, triggerStatusText} from "./triggerContracts";

const definition = {id: "flag_high_value", version: 1, label: "Flag high-value shipments",
  watch: {kind: "base", types: ["shipment"]}, condition: {kind: "enters_set"},
  effect: {action: "create_task", title: "Review shipment"}};
const entry = (value: object = {}) => triggerEntrySchema.parse({definition, active_version: 1, latest_version: 1,
  status: "active", activated_by: "ben", revision: 3, ...value});

describe("trigger contracts", () => {
  it("defaults every field the server omits", () => {
    // Given an entry whose definition leaves out every defaulted field.
    const parsed = entry();
    // Then each field takes its default.
    expect(parsed.definition).toEqual({...definition, description: "", max_per_hour: 100,
      watch: {kind: "base", types: ["shipment"], q: "", filters: [], linked_to: []},
      effect: {...definition.effect, parameters: {}, cite_source: false}});
    expect(parsed.draft).toBeNull();
    expect(parsed.paused_reason).toBeNull();
  });

  it("parses each condition and rejects unknown ones", () => {
    // Given the three known conditions and an unknown one.
    const parse = (condition: object) => triggerEntrySchema.safeParse({definition: {...definition, condition},
      active_version: null, latest_version: 1, status: "inactive", revision: 1}).success;
    // Then only the known ones parse.
    expect(parse({kind: "property_changed", properties: ["declared_crates"]})).toBe(true);
    expect(parse({kind: "link_created", link_type: "ships"})).toBe(true);
    expect(parse({kind: "schedule", every: "1h"})).toBe(false);
  });

  it("names every status in words", () => {
    // Given an active, an inactive and four paused entries.
    // Then each status reads in words.
    expect(triggerStatusText(entry())).toBe("Active");
    expect(triggerStatusText(entry({status: "inactive", active_version: null}))).toBe("Inactive");
    expect(["activator-lost", "flood", "definition-invalid", "effect-failed"]
      .map(reason => triggerStatusText(entry({status: "paused", paused_reason: reason})))).toEqual([
      "Paused: the approver who activated it lost access", "Paused: too many firings",
      "Paused: the definition no longer fits the schema", "Paused: the action refused three times in a row"]);
    expect(triggerStatusText(entry({status: "paused"}))).toBe("Paused");
  });

  it("parses firings with optional references", () => {
    // Given a firing with no record, link or proposal.
    const firing = triggerFiringSchema.parse({id: "f1", trigger_id: "flag_high_value", version: 1,
      at: "2026-11-21T09:00:00Z", outcome: "skipped"});
    // Then the references default to null and the outcome has a label.
    expect(firing).toMatchObject({object_id: null, link_id: null, proposal_id: null, detail: ""});
    expect(OUTCOME_LABELS[firing.outcome]).toBe("Skipped");
    expect(OUTCOME_LABELS).toEqual({proposed: "Proposed", approved: "Approved", skipped: "Skipped", refused: "Refused"});
  });

  it("keeps a proposal's trigger origin and leaves it out when absent", () => {
    // Given a workspace proposal without and with a trigger origin.
    const base = {id: "p1", title: "Review", action: "create_task", status: "pending", proposed_by: "ben"};
    // Then the origin is null when absent and kept whole when present.
    expect(workspaceProposalSchema.parse(base).origin).toBeNull();
    const origin = {kind: "trigger", trigger_id: "flag_high_value", trigger_version: 2, firing_id: "f1", on_behalf_of: "ben"};
    expect(workspaceProposalSchema.parse({...base, origin}).origin).toEqual(origin);
  });

  it("says the approver who activated it lost access", () => {
    // Given the four pause reasons.
    // Then the lost-access reason names the approver, and no reason speaks of a reviewer.
    expect(PAUSE_TEXT["activator-lost"]).toBe("Paused: the approver who activated it lost access");
    expect(Object.values(PAUSE_TEXT).filter(text => /reviewer/i.test(text))).toEqual([]);
  });
});

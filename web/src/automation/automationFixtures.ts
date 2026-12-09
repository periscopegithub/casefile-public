import {actionTypeListSchema} from "../proposals/proposalContracts";
import {typeRegistry} from "../schema/schemaFixtures";
import {triggerEntrySchema, triggerFiringSchema} from "./triggerContracts";

export {buttons, buttonsNamed, plainText, textOf, withSession} from "../schema/schemaFixtures";

// The old triggerFixtures, without proposer roles (contract D-36); the registry is the schema fixtures' one.
export const editorRegistry = typeRegistry;

const parameter = (name: string, label: string, kind: string, extra: object = {}) =>
  ({name, label, kind, required: false, max_length: 200, object_types: [], link_types: [], ...extra});
const action = (id: string, label: string, extra: object = {}) => ({
  id, version: 1, label, description: "", parameters: [], edits: [{op: "create_task"}], review: "approver",
  evidence: {min_sources: 0, quote_required: false}, entry: "dialog", ...extra});
const entry = (definition: ReturnType<typeof action>, extra: object = {}) =>
  ({definition, draft: null, builtin: false, active_version: 1, latest_version: 1, ...extra});

export const editorActionsJson = [
  entry(action("create_task", "Create task"), {builtin: true}),
  entry(action("change_type", "Change a type", {edits: [{op: "change_type"}], entry: "types"}), {builtin: true}),
  entry(action("review_shipment", "Review shipment", {
    parameters: [parameter("shipment", "Shipment", "object", {required: true, object_types: ["shipment"]}),
      parameter("note", "Note", "text"), parameter("route", "Route", "link", {link_types: ["ships"]})],
    evidence: {min_sources: 1, quote_required: false}})),
  entry(action("unreleased", "Unreleased"), {active_version: null}),
];
export const editorActions = actionTypeListSchema.parse(editorActionsJson);

export const flagHighValue = {
  id: "flag_high_value", version: 1, label: "Flag high-value shipments", description: "Large declared crate counts",
  watch: {kind: "base", types: ["shipment"], filters: [{property: "declared_crates", op: "range", gte: 50}]},
  condition: {kind: "property_changed", properties: ["declared_crates"]},
  effect: {action: "review_shipment", title: "Review high-value shipment",
    parameters: {shipment: "$object", note: "Check the manifest"}, cite_source: true},
  max_per_hour: 20,
};

export function editorEntry(definition: object = {}, extra: object = {}) {
  return triggerEntrySchema.parse({definition: {...flagHighValue, ...definition}, active_version: 1, latest_version: 1,
    status: "active", activated_by: "ben", revision: 2, ...extra});
}

export const firings = [
  triggerFiringSchema.parse({id: "f2", trigger_id: "flag_high_value", version: 1, at: "2026-11-21T10:00:00Z",
    object_id: "S001", outcome: "proposed", detail: "Proposal drafted for review", proposal_id: "p1"}),
  triggerFiringSchema.parse({id: "f1", trigger_id: "flag_high_value", version: 1, at: "2026-11-21T09:00:00Z",
    object_id: "S002", outcome: "skipped", detail: "Rate limit reached"}),
  triggerFiringSchema.parse({id: "f0", trigger_id: "flag_high_value", version: 1, at: "2026-11-21T08:00:00Z",
    link_id: "L9", outcome: "refused", detail: "The action refused the change"}),
];

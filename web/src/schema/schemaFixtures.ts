import {createElement} from "react";
import type {ReactNode} from "react";
import {NuqsTestingAdapter} from "nuqs/adapters/testing";
import {MemoryRouter} from "react-router";
import type {Config, Session} from "../api/contracts";
import {SessionContext} from "../api/session";
import type {SignedIn} from "../api/session";
import {actionTypeListSchema} from "../proposals/proposalContracts";
import {typeChangeSchema, typePreviewSchema, typeRegistrySchema} from "../typeContracts";
import {TooltipProvider} from "../ui/tooltip";

// Unit fixtures for the schema screens (contract §4.0): the old typeFixtures content, written again here.
const property = (name: string, label: string, kind: string, extra: object = {}) => ({name, label, kind, ...extra});

export const shipmentV1 = {id: "shipment", version: 1, label: "Shipment", properties: [
  property("name", "Name", "text"), property("description", "Description", "text"),
  property("declared_crates", "Declared crates", "integer"), property("received_crates", "Received crates", "integer")]};
export const partyV1 = {id: "party", version: 1, label: "Party", properties: [property("name", "Name", "text")]};
export const shipsV1 = {id: "ships", version: 1, label: "Ships", directional: true,
  allowed_pairs: [{source: "party", target: "shipment"}], source_label: "ships", target_label: "shipped by"};
export const crateCountV1 = {id: "crate_count", version: 1, label: "Crate count", base: "integer", minimum: 0, maximum: 100,
  unit: "crates"};
export const incotermV1 = {id: "incoterm", version: 1, label: "Incoterm", base: "text", enum_values: ["FOB", "CIF"]};
export const vesselV1 = {id: "vessel", version: 1, label: "Vessel", properties: [property("name", "Name", "text")]};
export const namedV1 = {id: "named", version: 1, label: "Named", properties: [property("name", "Name", "text")]};

const entry = (kind: string, definition: {readonly id: string; readonly label: string; readonly version: number},
  extra: object = {}) => ({kind, id: definition.id, label: definition.label, status: "active",
  latest_version: definition.version, versions: Array.from({length: definition.version}, (_, index) => index + 1),
  definition, ...extra});

export const typeRegistryJson = {
  object_types: [entry("object", partyV1), entry("object", shipmentV1), entry("object", vesselV1, {status: "deprecated"})],
  link_types: [entry("link", shipsV1)],
  value_types: [entry("value", crateCountV1), entry("value", incotermV1)],
  interfaces: [entry("interface", namedV1, {implementers: []})],
};

export const typeRegistry = typeRegistrySchema.parse(typeRegistryJson);

export function typeEntry(kind: "object" | "link" | "value" | "interface", id: string) {
  const group = {object: typeRegistry.object_types, link: typeRegistry.link_types, value: typeRegistry.value_types,
    interface: typeRegistry.interfaces}[kind];
  const found = group.find(item => item.id === id);
  if (!found) throw new TypeError(`No ${kind} type ${id} in the fixture`);
  return found;
}

export const shipment = typeEntry("object", "shipment");

export const shipmentV2 = {...shipmentV1, version: 2, properties: [
  ...shipmentV1.properties.map(item => item.name === "description" ? {...item, deprecated: true}
    : item.name === "received_crates" ? {...item, value_type: {id: "crate_count", version: 1}}
      : item.name === "declared_crates" ? {...item, label: "Crates declared", nullable: true} : item),
  {name: "incoterm", label: "Incoterm", kind: "text", nullable: true, value_type: {id: "incoterm", version: 1}}]};

export const shipmentReasons = [
  {path: "properties.4", rule: "added", message: "Adds incoterm", kind: "compatible"},
  {path: "properties.1.deprecated", rule: "deprecated", message: "Retires description", kind: "compatible"},
  {path: "properties.2.label", rule: "label", message: "Relabels declared_crates", kind: "compatible"},
  {path: "properties.3.value_type", rule: "value_type", message: "Limits received_crates to Crate count v1",
    kind: "constraining"},
];

export const shipmentChangeJson = {subject: "object_type", type_kind: "object", type_id: "shipment", base_version: 1,
  before: shipmentV1, after: shipmentV2, status_before: "active", status_after: "active",
  classification: {kind: "constraining", reasons: shipmentReasons}, reason: "Track incoterms"};
export const shipmentChange = typeChangeSchema.parse(shipmentChangeJson);

export const statusChange = typeChangeSchema.parse({subject: "status", type_kind: "object", type_id: "shipment",
  base_version: 1, before: null, after: null, status_before: "active", status_after: "deprecated",
  classification: {kind: "compatible"}, reason: "Replaced by consignment"});

export const previewJson = {classification: {kind: "constraining", reasons: [
  {path: "properties.3.value_type", rule: "value_type", message: "Limits received_crates to Crate count v1",
    kind: "constraining"},
  {path: "properties.4", rule: "added", message: "Adds incoterm", kind: "compatible"}]},
records_to_migrate: 3, records_flagged: 2,
violations: [{rule: "range", count: 2, records: [{id: "S2", name: "HL-2"}, {id: "S3", name: "HL-3"}]}],
stale_proposals: ["p4"], references: {action_types: [], datasets: ["manifests"], saved_sets: []}};
export const preview = typePreviewSchema.parse(previewJson);

const parameter = (name: string, label: string, kind: string, extra: object = {}) =>
  ({name, label, kind, required: true, max_length: 2000, object_types: [], link_types: [], ...extra});
const actionDefinition = (id: string, label: string, entryKind: string, parameters: object[], edits: object[],
  extra: object = {}) => ({id, version: 1, label, description: `${label} description.`, parameters, edits,
  review: "approver", evidence: {min_sources: 1, quote_required: true}, entry: entryKind, ...extra});
const employment = actionDefinition("record_employment", "Record employment", "graph_pair",
  [parameter("person", "Person", "object", {object_types: ["person"]}),
    parameter("employer", "Employer", "object", {object_types: ["organization"]})],
  [{op: "create_link", type: "employed", source: "$person", target: "$employer"}]);

// GET /api/action-types: built-ins and one custom type with a saved draft (v2) beside its active v1.
export const actionTypesJson = [
  {definition: actionDefinition("create_task", "Create task", "dialog", [parameter("title", "Title", "text")],
    [{op: "create_task", title: "$title"}], {review: "automatic", evidence: {min_sources: 0, quote_required: false}}),
  draft: null, builtin: true, active_version: 1, latest_version: 1},
  {definition: actionDefinition("create_link", "Create link", "graph_pair",
    [parameter("link_type", "Relationship", "link_type"), parameter("source", "From", "object"),
      parameter("target", "To", "object")], [{op: "create_link", type: "$link_type", source: "$source", target: "$target"}]),
  draft: null, builtin: true, active_version: 1, latest_version: 1},
  {definition: employment, draft: {...employment, version: 2, label: "Record employment (v2)"}, builtin: false,
    active_version: 1, latest_version: 2},
];
export const actionTypes = actionTypeListSchema.parse(actionTypesJson);

export function actionEntry(id: string) {
  const found = actionTypes.find(item => item.definition.id === id);
  if (!found) throw new TypeError(`No action type ${id} in the fixture`);
  return found;
}

const config: Config = {auth_mode: "development", supabase_url: "", supabase_publishable_key: "", ai_available: false,
  deployment_profile: "local", connection_console_url: null, release_id: null} as Config;

export const signedIn: SignedIn = {config, token: "synthetic-definitions-unit-token", signOut() {}, refresh() {},
  session: {user: {staff_id: "ana", display_name: "Ana", is_admin: false},
    team: {id: "T0003", label: "Intel unit Singapore APAC (T0003)", function: "read"}, ai_admin: false} as Session};

export function withSession(node: ReactNode): ReactNode {
  return createElement(SessionContext.Provider, {value: signedIn},
    createElement(MemoryRouter, null, createElement(NuqsTestingAdapter, null, createElement(TooltipProvider, null, node))));
}

const ENTITIES: Readonly<Record<string, string>> = {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": "\"", "&#x27;": "'",
  "&#39;": "'"};

export function textOf(html: string): string {
  return html.replace(/<[^>]*>/g, "").replace(/&(?:amp|lt|gt|quot|#x27|#39);/g, found => ENTITIES[found] ?? found);
}

export function plainText(html: string): string {
  return textOf(html.replace(/<[^>]+>/g, " ")).replace(/\s+/g, " ");
}

export type RenderedButton = {readonly attrs: string; readonly text: string};

export function buttons(html: string): RenderedButton[] {
  return [...html.matchAll(/<button\b([^>]*)>([\s\S]*?)<\/button>/g)]
    .map(match => ({attrs: match[1] ?? "", text: textOf(match[2] ?? "").trim()}));
}

export function buttonsNamed(html: string, label: string): RenderedButton[] {
  return buttons(html).filter(button => button.text === label);
}

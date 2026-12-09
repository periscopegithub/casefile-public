import {createElement} from "react";
import type {ReactNode} from "react";
import {MemoryRouter} from "react-router";
import type {Config, Session} from "../api/contracts";
import {SessionContext} from "../api/session";
import type {SignedIn} from "../api/session";
import {datasetSchema, revisionSchema} from "../data/datasetContracts";
import type {Eligibility} from "../data/useApproval";
import {TooltipProvider} from "../ui/tooltip";
import {summaryGroupSchema, summaryRunSchema, summarySchema, summarySourceRowSchema, summaryVersionSchema} from "./summaryContracts";

// Contract D-31: the summary parts only; no dashboard module is imported here.
export const summaryRequestId = "00000000-0000-4000-8000-000000000001";

export const summary = summarySchema.parse({id: "balances", name: "Balances", request_id: summaryRequestId,
  created_by: "ana", created_at: "2026-09-26"});

export const summaryDataset = datasetSchema.parse({id: "accounts", name: "Accounts", kind: "object", type_id: "account",
  type_version: 1, request_id: summaryRequestId, created_by: "ana", created_at: "2026-09-26"});

export const summaryVersion = summaryVersionSchema.parse({summary_id: "balances", version: 2, dataset_id: "accounts",
  group_by: ["currency"], engine_version: "1", request_id: summaryRequestId, created_by: "ana", created_at: "2026-09-26",
  measures: [{op: "count", name: "Rows"}, {op: "sum", name: "Balance", property: "balance_minor", currency_property: "currency"}]});

export const summarySource = summarySourceRowSchema.parse({source_id: "A-1", record_id: "account-a", row_number: 1,
  locator: "CSV row 2", values: {balance_minor: "9007199254740993.001", currency: "USD"},
  raw_values: {amount_raw: "9007199254740993.001", currency_code: "USD"},
  source: {dataset_id: "accounts", revision_id: "input-1", upload_id: "raw/upload", source_sha256: "a".repeat(64),
    row_number: 1, locator: "CSV row 2", quote: 'A-1,"9007199254740993.001",USD'},
  property_fields: {balance_minor: "amount_raw", currency: "currency_code"}, pipeline: null, reference_source: null,
  reference_values: null, reference_pipeline: null});

export const summaryGroup = summaryGroupSchema.parse({keys: [{property: "currency", kind: "string", value: "USD"}],
  input_rows: 3, source_ids: ["A-1", "A-2", "A-3"], measures: [
    {op: "count", name: "Rows", value: 3, source_ids: ["A-1", "A-2", "A-3"]},
    {op: "sum", name: "Balance", value: "9007199254740993.001", source_ids: ["A-1"], missing_count: 1, null_count: 1}]});

export const summaryManifestJson = {dataset_id: "accounts", revision_id: "input-1", source_sha256: "a".repeat(64),
  mapping_version: 2, pipeline: null, engine_version: null, output_sha256: null, preview_digest: "c".repeat(64),
  reference_manifest: null, snapshot_sha256: "d".repeat(64), quality_report_digest: null};

const runJson = {id: "run-1", summary_id: "balances", dataset_id: "accounts", job_id: "job-1", definition_version: 2,
  input_revision_id: "input-1", expected_version: 7, request_id: summaryRequestId, definition_sha256: "b".repeat(64),
  engine_version: "1", created_by: "ana", created_at: "2026-09-26", source_rows: [summarySource],
  input_manifest: summaryManifestJson, manifest_sha256: "e".repeat(64), source_lineage_sha256: "f".repeat(64),
  result_sha256: "1".repeat(64), lineage_sha256: "2".repeat(64),
  result: {engine_version: "1", input_rows: 3, groups: [summaryGroup], result_sha256: "1".repeat(64),
    lineage_sha256: "2".repeat(64)}};

export const summaryRun = summaryRunSchema.parse({...runJson, status: "published", reviewed_by: "ben",
  reviewed_at: "2026-09-30T01:00:00Z", decision_request_id: "00000000-0000-4000-8000-000000000002",
  decision_sha256: "3".repeat(64), publication_id: "publication-1", applied_version: 8});

export const readyRun = summaryRunSchema.parse({...runJson, status: "ready"});

export const summaryInput = revisionSchema.parse({id: "input-1", dataset_id: "accounts", job_id: "ingestion-1", number: 1,
  upload_id: "raw/upload", mapping_version: 2, expected_version: 3, request_id: summaryRequestId, status: "approved",
  source_sha256: "a".repeat(64), preview_digest: "c".repeat(64), counts: {}, changes: [], errors: [], created_by: "ana",
  created_at: "2026-09-25", reviewed_by: "ben", reviewed_at: "2026-09-25", decision_request_id: summaryRequestId,
  applied_version: 4});

export const eligible: Eligibility = {status: "ready", can_approve: true, reason: null, error: "", reload() {}};

export function ineligible(reason: string): Eligibility {
  return {status: "ready", can_approve: false, reason, error: "", reload() {}};
}

const signedIn: SignedIn = {config: {auth_mode: "development", supabase_url: "", supabase_publishable_key: "",
  ai_available: false, deployment_profile: "local", connection_console_url: null, release_id: null, qa: false} as Config,
session: {user: {staff_id: "ana", display_name: "Ana", is_admin: false},
  team: {id: "T0003", label: "Intel unit Singapore APAC (T0003)", function: "read"}, ai_admin: false} as Session,
token: "synthetic-insights-unit-token", signOut() {}, refresh() {}};

export function withSession(node: ReactNode): ReactNode {
  return createElement(SessionContext.Provider, {value: signedIn},
    createElement(MemoryRouter, null, createElement(TooltipProvider, null, node)));
}

const ENTITIES: Readonly<Record<string, string>> = {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": "\"", "&#x27;": "'",
  "&#39;": "'"};

export function textOf(html: string): string {
  return html.replace(/<[^>]*>/g, "").replace(/&(?:amp|lt|gt|quot|#x27|#39);/g, entity => ENTITIES[entity] ?? entity);
}

export type RenderedButton = {readonly attrs: string; readonly text: string};

export function buttons(html: string): RenderedButton[] {
  return [...html.matchAll(/<button\b([^>]*)>([\s\S]*?)<\/button>/g)]
    .map(match => ({attrs: match[1] ?? "", text: textOf(match[2] ?? "").trim()}));
}

export function buttonsNamed(html: string, label: string): RenderedButton[] {
  return buttons(html).filter(button => button.text === label);
}

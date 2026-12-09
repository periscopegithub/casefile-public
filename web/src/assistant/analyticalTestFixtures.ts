import { createElement, type ReactNode } from "react";
import type { SignedIn } from "../api/session";
import { SessionContext } from "../api/session";
import { analyticalResultSchema } from "./analyticalContracts";
import { analyticalTraceSchema } from "./analyticalTrace";
import { chatTurnSchema, type ChatTurn } from "./chatContracts";
import type { NextSteps } from "./failureReasons";
import type { Run } from "./runContracts";

export const analyticalTrace = analyticalTraceSchema.parse({
  run_id: "private-1", user_id: "fixture-owner", model: "model-b", context: { runs: [] },
  prompt_version: "personal-analyst-v1", connection_generation: "fixture-model", dispatches: 2, outcome: "completed",
  tools: [{ sequence: 1, call: { tool: "search_evidence", query: "<b>balance</b>", object_id: "", summary_id: "", run_id: "", other_run_id: "",
    group_index: 0, measure: "", offset: 0 }, output_sha256: "b".repeat(64), reference_ids: ["evidence-hash"], tool_version: "analytical-tools-v1", outcome: "completed" }],
  usage: [{ request: 1, input_tokens: 123, output_tokens: 45, total_tokens: 168 }, { request: 2, input_tokens: 200, output_tokens: 30, total_tokens: 230 }],
});

const summarySource = { dataset_id: "accounts", revision_id: "input-1", upload_id: "raw/upload", source_sha256: "a".repeat(64), row_number: 1,
  locator: "CSV row 2", quote: 'A-1,"9007199254740993.001",USD' };

export const analyticalResult = analyticalResultSchema.parse({
  label: "AI interpretation · not a reviewed finding", interpretation: "Read the calculation [[summary-hash]] and source [[evidence-hash]]. <b>Unreviewed</b>",
  claims: [{ interpretation: "This is an interpretation [[evidence-hash]].", reference_ids: ["evidence-hash", "source-hash"] }],
  limitations: ["Only the pinned published runs are in scope."], abstained: false,
  references: [
    { kind: "evidence", id: "evidence-hash", evidence_id: "E1", locator: "Document page 2", quote: 'Exact quote: "an assertion", not a finding.' },
    { kind: "source", id: "source-hash", ...summarySource },
    { kind: "summary", id: "summary-hash", summary_id: "balances", run_id: "run-1", input_revision_id: "input-1", result_sha256: "a".repeat(64),
      group_index: 0, group_key: '[{"property":"currency","kind":"string","value":"USD"}]', measure: "Balance", value: "9007199254740993.0100",
      contributing_count: 2, missing_count: 1, null_count: 3, unit: "minor_units", currency: "USD" },
    { kind: "comparison", id: "comparison-hash", summary_id: "balances", earlier_run_id: "run-1", later_run_id: "run-2", group_key: "[]",
      measure: "Balance", earlier: "9007199254740993.0100", later: "9007199254740993.0101", difference: "0.0001", change: "changed", unit: "minor_units", currency: "USD" },
  ],
});

export const answerSession: SignedIn = {
  config: { auth_mode: "development", supabase_url: "", supabase_publishable_key: "", ai_available: true, deployment_profile: "local",
    connection_console_url: null, release_id: null, qa: false },
  token: "fixture",
  session: { user: { staff_id: "S0001", display_name: "Fixture Member", is_admin: false }, team: { id: "T0001", label: "Investigations",
    function: "read" }, ai_admin: false },
  signOut: () => {},
  refresh: () => {},
};

export function withSession(node: ReactNode): ReactNode {
  return createElement(SessionContext.Provider, { value: answerSession }, node);
}

export function chatTurn(run: Run, fields: Readonly<Record<string, unknown>> = {}): ChatTurn {
  return chatTurnSchema.parse({ id: "t1", sequence: 1, selected_objects: [], related_objects: [], run, ...fields });
}

export const failureSteps: NextSteps = { locked: false, mode: "personal", aiReady: true, attached: 0, onSwitchToEvidence: () => {},
  onOpenStatus: () => {}, onChangeContext: () => {}, onRemoveObjects: () => {}, onTryAskAI: () => {} };

export function chatRunProps(turn: ChatTurn) {
  return { run: turn.run, turn, conversationId: "c1", busy: false, visible: true, aiReady: true,
    rerun: { blocked: false, onEdit: () => {}, onRerun: async () => {} }, feed: { position: 1, size: 1, tabStop: true },
    nextSteps: failureSteps, onRunStep: () => {}, onPropose: () => {}, onReference: () => {}, onObject: () => {},
    onInspect: () => {}, onInspectEvidence: () => {}, onCancel: async () => {}, onSource: () => {} };
}

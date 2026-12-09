import { createElement } from "react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";
import { configSchema, sessionSchema } from "../api/contracts";
import { SessionContext } from "../api/session";
import type { SignedIn } from "../api/session";
import type { AdminEvent, PersonalStatus } from "../personalAI";
import { TooltipProvider } from "../ui/tooltip";

export const SCOPE = "a".repeat(64);

export const status: PersonalStatus = { enabled: true, connected: true, ready: true, model: "test-model", generation: "g1",
  error: null, effort: "high", supported_efforts: ["model_default", "high"], tested_effort: "high",
  time_budget_seconds: 300, capability_registry_version: "personal-reasoning-20261001-v1",
  provider: "ChatGPT (Sign in with ChatGPT)", allowance_used: 7, allowance_limit: 20, can_manage: true,
  queued: 1, running: 1, paused_reason: null };

export const offStatus: PersonalStatus = { enabled: false, connected: false, ready: false, model: null, generation: "",
  error: null, effort: "model_default", supported_efforts: ["model_default"], tested_effort: null,
  time_budget_seconds: 120, capability_registry_version: "personal-reasoning-20261001-v1" };

export const readyStatus: PersonalStatus = { ...offStatus, enabled: true, connected: true, ready: true, model: "test-model",
  effort: "high", supported_efforts: ["model_default", "high"], time_budget_seconds: 300,
  provider: "ChatGPT (Sign in with ChatGPT)", allowance_used: 3, allowance_limit: 20, can_manage: false, paused_reason: null };

export const models = [{ slug: "test-model", display_name: "Test model", supported_efforts: ["model_default", "high"] }];

export const emptyDetail: AdminEvent["detail"] = { model: null, previous_model: null, effort: null, previous_effort: null,
  reason: null, count: null, tokens: null, triggered_by: null };

export function adminEvent(action: string, detail: Partial<AdminEvent["detail"]> = {}): AdminEvent {
  return { id: "e1", created_at: "2026-10-05T10:00:00+00:00", actor: "ai-admin", outcome: "success", action,
    detail: { ...emptyDetail, ...detail } };
}

export const pluginTree = {
  profile: "default", description: "Read-only analytical assistant", prompt_version: "personal-analyst-v13",
  modes: ["evidence_search", "personal"], tools: ["query_objects"], disabled: ["tool-analyze-path"],
  plugins: [
    { id: "policy-answer-validation", plugin: "harbor/policy-answer-validation", role: "policy", mandatory: true,
      version: "1", description: "Server-validated citations", services: ["answer_validator"], requires: ["prompt"] },
    { id: "policy-next-steps", plugin: "harbor/policy-next-steps", role: "policy", mandatory: true, version: "1",
      description: "Suggested next steps", services: [], requires: [] },
    { id: "tool-query-objects", plugin: "harbor/tool-query-objects", role: "tool", mandatory: false, version: "1",
      description: "Queries objects you can read", services: [], requires: [] },
    { id: "context-current-view", plugin: "harbor/context-current-view", role: "context", mandatory: false,
      version: "1", description: "The screen you are on", services: [], requires: [] },
  ],
  controls: { scope: SCOPE, revision: 2, queued: 0, running: 0,
    choices: [{ id: "tool-query-objects", enabled: true }, { id: "context-current-view", enabled: true }] },
};

const signedIn: SignedIn = {
  config: configSchema.parse({ auth_mode: "development", supabase_url: "", supabase_publishable_key: "",
    ai_available: false, deployment_profile: "local", connection_console_url: null, release_id: null }),
  token: "synthetic-settings-token",
  session: sessionSchema.parse({ user: { staff_id: "local-developer", display_name: "Local Developer", is_admin: true },
    team: { id: "T0001", label: "Head office Global Global (T0001)", function: "global_approver" }, ai_admin: true }),
  signOut: () => undefined,
  refresh: () => undefined,
};

export function withSession(node: ReactNode): ReactNode {
  return createElement(SessionContext.Provider, { value: signedIn },
    createElement(MemoryRouter, null, createElement(TooltipProvider, null, node)));
}

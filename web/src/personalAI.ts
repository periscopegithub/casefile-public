import { z } from "zod";
import { api, errorMessage } from "./api/client";
import { effortSchema } from "./personalReasoning";
import type { Effort } from "./personalReasoning";
import { connectionTestSchema, testInProgress } from "./connectionTest";
import type { ConnectionTest } from "./connectionTest";
import { clearConnectionTests, loadConnectionTest, saveConnectionTest, saveConnectionTestAttempt } from "./connectionTestStorage";

export const personalStatusSchema = z.object({ enabled: z.boolean(), connected: z.boolean(), ready: z.boolean(),
  model: z.string().nullable(), generation: z.string(), error: z.string().nullable(),
  effort: effortSchema, supported_efforts: z.array(effortSchema), tested_effort: effortSchema.nullable(),
  time_budget_seconds: z.union([z.literal(120), z.literal(300)]), capability_registry_version: z.string(),
  disabled_by_profile: z.boolean().optional(), provider: z.string().optional(),
  connection_mode: z.enum(["local", "mac_console"]).optional(),
  connection_console_url: z.string().nullable().optional(), asynchronous_tests: z.boolean().optional(),
  paused_reason: z.string().nullable().optional(), paused_at: z.number().nullable().optional(),
  allowance_used: z.number().int().nonnegative().optional(), allowance_limit: z.number().int().nonnegative().nullable().optional(),
  can_manage: z.boolean().optional(), queued: z.number().int().nonnegative().nullable().optional(),
  running: z.number().int().nonnegative().nullable().optional() });
export const personalModelsSchema = z.array(z.object({ slug: z.string().min(1), display_name: z.string().min(1),
  supported_efforts: z.array(effortSchema) }));
export const authorizeURLSchema = z.string().url().refine(value => {
  const url = new URL(value);
  return url.origin === "https://auth.openai.com" && !url.username && !url.password;
}, "The authorization URL must use https://auth.openai.com.");
const connectSchema = z.object({ authorize_url: authorizeURLSchema });
async function connectionError(cause: unknown): Promise<string> {
  return cause instanceof z.ZodError ? cause.issues[0]?.message ?? "Invalid Organisation AI response." : errorMessage(cause);
}
export type PersonalStatus = z.infer<typeof personalStatusSchema>;
type Snapshot = {
  readonly status: PersonalStatus | null; readonly models: z.infer<typeof personalModelsSchema>;
  readonly busy: boolean; readonly error: string; readonly authorizeURL: string | null; readonly notice: string;
  readonly test: ConnectionTest | null; readonly testError: string; readonly testUncertain: boolean;
};
export function personalLocationAllowed(location: Pick<Location, "protocol" | "hostname">): boolean {
  return location.protocol === "http:" && location.hostname === "127.0.0.1";
}

const pauseReasons: Record<string, string> = {
  subscription_sharing_usage_limit_exceeded: "provider usage limit reached",
  subscription_sharing_usage_unavailable: "provider usage could not be checked",
  rate_limited: "provider rate limit reached",
  reauth_required: "the ChatGPT sign-in needs renewing",
  model_unavailable: "the selected model is unavailable",
};
export function pauseReason(code: string): string { return pauseReasons[code] ?? code.replaceAll("_", " "); }
export type OrganisationState = "Ready" | "Not set up" | "Waiting for test" | "Paused" | "Reconnect required"
  | "Off in this profile" | "Unavailable";
export function organisationState(status: PersonalStatus | null): OrganisationState {
  if (!status) return "Unavailable";
  if (!status.enabled) return status.disabled_by_profile ? "Off in this profile" : "Unavailable";
  if (status.error === "reconnect_required") return "Reconnect required";
  if (status.paused_reason) return "Paused";
  if (!status.connected) return "Not set up";
  return status.ready ? "Ready" : "Waiting for test";
}

export class PersonalAISession {
  private state: Snapshot = { status: null, models: [], busy: false, error: "", authorizeURL: null, notice: "",
    test: null, testError: "", testUncertain: false };
  private testAttempt: { readonly expected_generation: string; readonly idempotency_key: string } | null = null;
  private testGeneration: string | null = null;
  private readonly accountId: string | undefined;
  private readonly listeners = new Set<() => void>();
  private readonly client;
  private readonly manage: boolean;
  private controller = new AbortController();
  private active = false;
  private pending: AbortSignal | null = null;
  private timer: ReturnType<typeof setInterval> | undefined;
  constructor(token: string, { manage = false, accountId }: { readonly manage?: boolean; readonly accountId?: string | undefined } = {}) {
    this.client = api(token);
    this.manage = manage;
    this.accountId = accountId;
  }
  readonly snapshot = () => this.state;
  readonly subscribe = (listener: () => void) => { this.listeners.add(listener); return () => { this.listeners.delete(listener); }; };
  private update(change: Partial<Snapshot>) { this.state = { ...this.state, ...change }; this.listeners.forEach(listener => listener()); }
  private current(signal: AbortSignal) { return this.active && !signal.aborted; }
  async start() {
    this.active = true; this.controller = new AbortController();
    clearInterval(this.timer);
    this.timer = setInterval(() => { void this.refresh(); }, this.manage ? 3000 : 10000);
    await this.refresh();
  }
  pause() {
    this.active = false; this.controller.abort(); clearInterval(this.timer);
  }
  stop() {
    this.pause(); this.testAttempt = null;
    this.testGeneration = null;
    this.update({ status: null, models: [], busy: false, authorizeURL: null, test: null, testError: "", testUncertain: false, notice: "", error: "" });
  }
  private async readStatus(signal: AbortSignal) {
    const status = personalStatusSchema.parse(await this.client.get("personal-ai/status", { signal }).json());
    if (!this.current(signal)) return;
    const changed = status.generation !== this.state.status?.generation;
    if (this.testGeneration && (status.generation !== this.testGeneration || status.can_manage === false)) {
      if (this.accountId) saveConnectionTest({ accountId: this.accountId, generation: this.testGeneration }, null);
      this.testGeneration = null;
      this.testAttempt = null;
      this.update({ test: null, testError: "", testUncertain: false, notice: "Connection or access changed. Previous test no longer applies." });
    }
    this.update({ status, error: "", authorizeURL: status.connected || !status.enabled ? null : this.state.authorizeURL });
    if (this.manage && this.accountId) {
      if (status.can_manage === false) clearConnectionTests();
      else if (status.asynchronous_tests) {
        const saved = loadConnectionTest(this.accountId, status.generation);
        if (saved?.id && !this.state.test) {
          this.testGeneration = status.generation;
          this.update({ test: { id: saved.id, status: "queued", error: null }, notice: "Resuming the existing connection test." });
        } else if (saved?.pending && !this.state.test && !this.testAttempt) {
          this.testGeneration = status.generation;
          this.testAttempt = { expected_generation: status.generation, idempotency_key: saved.pending };
          this.update({ testUncertain: true, testError: "A previous submission has an unknown outcome. Recover this test using the same request; no inference is submitted automatically." });
        }
      }
    }
    if (this.manage && status.can_manage !== false && status.enabled && status.connected && (changed || !this.state.models.length)) {
      try {
        const models = personalModelsSchema.parse(await this.client.get("personal-ai/models", { signal }).json());
        if (this.current(signal)) this.update({ models });
      } catch (cause: unknown) {
        const error = await connectionError(cause);
        if (this.current(signal)) this.update({ error, models: [], status: { ...status, ready: false } });
      }
    }
    if (!status.enabled || !status.connected) this.update({ models: [] });
  }
  async refresh() {
    const signal = this.controller.signal;
    if (!this.active || this.pending === signal || this.state.busy) return;
    this.pending = signal;
    try {
      await this.readStatus(signal);
      if (!this.current(signal)) return;
      if (this.state.test && testInProgress(this.state.test)) {
        try {
          const test = connectionTestSchema.parse(await this.client.get(`personal-ai/tests/${encodeURIComponent(this.state.test.id)}`, { signal }).json());
          if (!this.current(signal)) return;
          this.acceptTest(test);
          if (!testInProgress(test)) await this.readStatus(signal);
        } catch (cause: unknown) {
          const error = await connectionError(cause);
          if (this.current(signal)) this.update({ testError: `Test outcome is uncertain. Status polling will resume; no new test was submitted. ${error}` });
        }
      }
    }
    catch (cause: unknown) {
      const error = await connectionError(cause);
      if (this.current(signal)) this.update({ error, status: null });
    } finally { if (this.pending === signal) this.pending = null; }
  }
  async setEffort(effort: Effort) {
    const status = this.state.status;
    if (!status?.model || !status.supported_efforts.includes(effort)) return;
    await this.action("effort", undefined, { model: status.model, effort, expected_generation: status.generation });
  }
  private acceptTest(test: ConnectionTest) {
    if (this.state.test && test.id !== this.state.test.id) throw new TypeError("Connection test response does not match this operation.");
    this.update({ test, testError: "", testUncertain: false,
      notice: testInProgress(test) ? "" : `Connection test ${test.status}.${test.error ? ` ${test.error}` : ""}` });
    if (this.accountId && this.testGeneration) saveConnectionTest({ accountId: this.accountId, generation: this.testGeneration }, testInProgress(test) ? test.id : null);
  }
  private async backgroundTest(cancel = false) {
    const status = this.state.status;
    if (!this.active || this.state.busy || !status || status.can_manage === false) return;
    if (cancel ? !testInProgress(this.state.test) : testInProgress(this.state.test)) return;
    if (!cancel && (!status.connected || !status.model)) return;
    if (!cancel && !this.state.testUncertain) {
      this.testAttempt = { expected_generation: status.generation, idempotency_key: crypto.randomUUID() };
      this.testGeneration = status.generation;
      this.update({ test: null });
    }
    this.controller.abort(); this.controller = new AbortController();
    const signal = this.controller.signal;
    this.update({ busy: true, testError: "", notice: "" });
    try {
      if (!cancel && this.accountId && this.testAttempt) saveConnectionTestAttempt(this.accountId, this.testAttempt.expected_generation, this.testAttempt.idempotency_key);
      const path = cancel && this.state.test ? `personal-ai/tests/${encodeURIComponent(this.state.test.id)}/cancel` : "personal-ai/tests";
      const raw = await this.client.post(path, { signal, json: cancel ? {} : this.testAttempt }).json();
      if (!this.current(signal)) return;
      this.acceptTest(connectionTestSchema.parse(raw));
      await this.readStatus(signal);
    } catch (cause: unknown) {
      const error = await connectionError(cause);
      if (this.current(signal)) this.update({ testUncertain: this.state.test === null,
        testError: `Test outcome is uncertain. ${cancel ? "Refresh its status before trying cancellation again." : "Recover this test using the same request; do not start another inference."} ${error}` });
    } finally { if (this.current(signal)) this.update({ busy: false }); }
  }
  async cancelTest() { await this.backgroundTest(true); }
  async action(action: "connect" | "model" | "test" | "disconnect" | "effort", model?: string,
    selection?: { readonly model: string; readonly effort: Effort; readonly expected_generation: string }) {
    if (!this.active || this.state.busy) return;
    if (action === "connect" && this.state.status?.connection_mode === "mac_console") return;
    if (action === "test" && this.state.status?.asynchronous_tests) { await this.backgroundTest(); return; }
    this.controller.abort(); this.controller = new AbortController();
    const signal = this.controller.signal;
    this.update({ busy: true, error: "", notice: "", authorizeURL: null });
    try {
      const response = await this.client.post(`personal-ai/${action}`, { signal,
        timeout: action === "test" ? ((this.state.status?.time_budget_seconds ?? 120) + 10) * 1000 : 20000,
        json: action === "effort" ? selection : action === "model" ? { model } : {} });
      if (!this.current(signal)) return;
      if (action === "connect") {
        const connection = connectSchema.parse(await response.json());
        if (this.current(signal)) this.update({ authorizeURL: connection.authorize_url });
      } else {
        if (action === "disconnect") this.update({ status: personalStatusSchema.parse(await response.json()) });
        await this.readStatus(signal);
        if (this.current(signal)) this.update({ notice: action === "test" ? "Connection test completed." : "" });
      }
    } catch (cause: unknown) {
      const error = await connectionError(cause);
      if (this.current(signal)) this.update({ error, status: null, authorizeURL: null });
    } finally { if (this.current(signal)) this.update({ busy: false }); }
  }
}

const eventDetailSchema = z.object({ model: z.string().nullable(), previous_model: z.string().nullable(),
  effort: z.string().nullable(), previous_effort: z.string().nullable(), reason: z.string().nullable(),
  count: z.number().int().nullable(), tokens: z.number().int().nullable(), triggered_by: z.string().nullable(),
  plugin_id: z.string().nullable().optional(), enabled: z.boolean().nullable().optional() });
export const adminEventSchema = z.object({ id: z.string(), created_at: z.string(), actor: z.string(),
  action: z.string(), outcome: z.enum(["success", "failure"]), detail: eventDetailSchema });
const personUsageSchema = z.object({ user_id: z.string(), questions: z.record(z.string(), z.number().int()),
  model_requests: z.number().int(), tokens: z.number().int(), tests: z.number().int() });
export const usageReportSchema = z.object({ today: z.array(personUsageSchema), last_7_days: z.array(personUsageSchema) });
export type AdminEvent = z.infer<typeof adminEventSchema>;
export type UsageReport = z.infer<typeof usageReportSchema>;
export type AdminActivity = { readonly events: readonly AdminEvent[]; readonly usage: UsageReport };

export async function loadAdminActivity(token: string, signal: AbortSignal | null = null): Promise<AdminActivity> {
  const client = api(token);
  const [events, usage] = await Promise.all([
    client.get("personal-ai/admin/events", { signal }).json(),
    client.get("personal-ai/admin/usage", { signal }).json(),
  ]);
  return { events: z.array(adminEventSchema).parse(events), usage: usageReportSchema.parse(usage) };
}

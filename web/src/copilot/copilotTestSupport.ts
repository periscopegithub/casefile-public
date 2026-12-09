import {expect as browserExpect, type Locator, type Page, type Request} from "@playwright/test";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import {build} from "vite";
import type {ChatTurn, Conversation, ConversationDetail, HiddenTurn} from "../assistant/chatContracts";
import {proposalApi} from "../proposals/proposalsTestSupport";
import type {ProposalsLog} from "../proposals/proposalsTestSupport";
import {appEntry, shellApi, signIn, tokens} from "../shell/shellTestSupport";
import type {ApiLog} from "../shell/shellTestSupport";
import {openPage} from "../test/browserBuild";
import type {Bundle, Opened, Reply} from "../test/browserBuild";
import type {ViewContext} from "./viewContextContract";

export const copilotEntry = appEntry;
export type CopilotWho = "cara" | "ana";

const webRoot = decodeURIComponent(new URL("../../", import.meta.url).pathname);
const entryId = "copilot-test-entry.tsx";

// The whole app built in Vite's "test" mode, so graphHookEnabled installs window.__ontographGraph on /graph.
// Every font is inlined, so the stylesheet is the only asset the build emits.
export async function copilotBundle(entry: string = copilotEntry): Promise<Bundle> {
  const result = await build({configFile: false, envDir: false, logLevel: "error", root: webRoot, mode: "test",
    plugins: [react(), tailwindcss(), {name: "copilot-test-entry", resolveId: id => id === entryId ? id : null,
      load: id => id === entryId ? entry : null}],
    build: {write: false, minify: false, assetsInlineLimit: () => true,
      rollupOptions: {input: entryId, output: {inlineDynamicImports: true}}}});
  if (!("output" in result)) throw new Error("Missing bundle");
  const script = result.output.flatMap(item => item.type === "chunk" ? [item.code] : []).join("\n");
  const css = result.output.flatMap(item => item.type === "asset" ? [String(item.source)] : []).join("\n");
  return {script, css};
}

export const HIDDEN_NOTICE = "This turn is no longer available.";
export const STALE_STEP = "That step is no longer available.";

type Run = ChatTurn["run"];
type Investigation = NonNullable<Run["result"]>;
type Analytical = NonNullable<Run["analytical_result"]>;
type Turn = ChatTurn | HiddenTurn;
type StepParams = Readonly<Record<string, string | readonly string[]>>;

export type StepSpec = {readonly label: string; readonly action: string; readonly params: StepParams};
export type EvidenceRef = {readonly kind: "evidence"; readonly id: string; readonly evidence_id: string;
  readonly quote: string; readonly locator: string};

export function conversation(id: string, title: string, updatedAt: string): Conversation {
  return {id, title, created_at: updatedAt, updated_at: updatedAt};
}

export function step(label: string, action: string, params: StepParams = {}): StepSpec {
  return {label, action, params};
}

export function evidenceRef(id: string, evidenceId: string, quote: string, locator: string): EvidenceRef {
  return {kind: "evidence", id, evidence_id: evidenceId, quote, locator};
}

export function objectDetail(id: string, typeId: string, name: string, label?: string): unknown {
  return {object: {id, type_id: typeId, name, version: 1, properties: {}},
    definition: {id: typeId, label: label ?? typeId, properties: []}, assertions: [], source_labels: {},
    links: [], link_types: []};
}

export const searchAnswer: Investigation = {
  summary: "Tan Wei Ming used the phone that Somchai Rattanakorn also used.",
  findings: [{statement: "Both people used +65 8777 8888.", kind: "source_assertion",
    citations: [{evidence_id: "E1", locator: "line 4", quote: "Tan Wei Ming was seen using +65 8777 8888."}]}],
  alternatives: [], gaps: [], next_steps: [], abstained: false,
};

export function analyticalAnswer(references: readonly EvidenceRef[] = [evidenceRef("ref-1", "E1",
  "Tan Wei Ming was seen using +65 8777 8888.", "line 4")], nextSteps: readonly StepSpec[] = []): Analytical {
  const markers = references.map(reference => `[[${reference.id}]]`).join(" ");
  return {label: "AI interpretation · not a reviewed finding", abstained: false, limitations: [],
    interpretation: `The sources link the two people ${markers}.`,
    claims: references.length ? [{interpretation: "They used the same phone.", reference_ids: references.map(item => item.id)}] : [],
    references: [...references], next_steps: nextSteps.map(item => ({...item, params: {...item.params}}))} as Analytical;
}

type TurnFields = {
  readonly id: string; readonly sequence: number; readonly question: string;
  readonly mode?: "evidence_search" | "personal"; readonly status?: Run["status"];
  readonly result?: Investigation | null; readonly analytical?: Analytical | null;
  readonly nextSteps?: readonly StepSpec[]; readonly askedFrom?: ChatTurn["asked_from"];
  readonly related?: ChatTurn["related_objects"]; readonly selected?: ChatTurn["selected_objects"];
};

export function completedTurn(fields: TurnFields): ChatTurn {
  const personal = (fields.mode ?? (fields.analytical || fields.nextSteps ? "personal" : "evidence_search")) === "personal";
  const status = fields.status ?? "completed";
  const done = status === "completed";
  const run = {id: `r-${fields.id}`, question: fields.question, status, mode: personal ? "personal" : "evidence_search",
    created_at: "2026-11-25T09:00:00Z", result: done && !personal ? fields.result ?? searchAnswer : null,
    analytical_context: null,
    analytical_result: done && personal ? fields.analytical ?? analyticalAnswer(undefined, fields.nextSteps) : null,
    steps: [], error: null, model: personal ? "model-a" : "", attempts: 1, prompt_version: personal ? "ontograph-copilot-v1" : ""};
  return {id: fields.id, sequence: fields.sequence, selected_objects: [...fields.selected ?? []],
    related_objects: [...fields.related ?? []], run, failure_code: null, source: null,
    asked_from: fields.askedFrom ?? null} as ChatTurn;
}

export function activeTurn(fields: TurnFields & {readonly status: "queued" | "running"}): ChatTurn {
  return completedTurn(fields);
}

export function hiddenTurn(id: string, sequence: number): HiddenTurn {
  return {id, sequence, hidden: true, notice: HIDDEN_NOTICE};
}

const isHidden = (turn: Turn): turn is HiddenTurn => "hidden" in turn;

function statusBody(ready: boolean): unknown {
  return {enabled: true, connected: true, ready, model: "model-a", generation: "g1", error: null, effort: "high",
    supported_efforts: ["model_default", "high"], tested_effort: ready ? "high" : null, time_budget_seconds: 300,
    capability_registry_version: "v1", can_manage: false, connection_mode: "local", connection_console_url: null,
    asynchronous_tests: true, queued: 0, running: 0};
}

function sourceBody(id: string, label: string): unknown {
  return {id, title: `${label} report ${id}`, kind: "text", content: `${label} recorded the passage for ${id}.`,
    occurred_at: "2026-11-01T08:00:00Z", locator: "line 1", version: 1, sha256: "a".repeat(64), file_sha256: "b".repeat(64),
    entity_ids: [], data_source_id: `seed-${label.toLowerCase()}`, source_label: label};
}

function defaultTrace(turn: ChatTurn): unknown {
  const outcome = turn.run.status;
  return {run_id: turn.run.id, user_id: "cara", model: "model-a", context: {runs: []}, prompt_version: "ontograph-copilot-v1",
    connection_generation: "g1", dispatches: 1, outcome, tools: [], usage: []};
}

export type SearchRow = {readonly conversation: Conversation; readonly snippet: string;
  readonly matched_field: "title" | "question" | "answer"; readonly turn_id: string | null; readonly status: Run["status"] | null};

export type CopilotBackend = {
  readonly conversations: Conversation[];
  readonly details: Map<string, ConversationDetail>;
  readonly created: unknown[];
  readonly turnBodies: unknown[];
  readonly turnPosts: {readonly id: string; readonly at: number}[];
  readonly detailReads: {readonly id: string; readonly at: number}[];
  readonly suggestionBodies: {readonly at: number; readonly body: {readonly view: ViewContext}}[];
  readonly searches: string[];
  readonly searchReads: {readonly q: string; readonly at: number}[];
  readonly sourceReads: string[];
  readonly traceReads: string[];
  readonly cancels: string[];
};

export type CopilotOptions = {
  readonly conversations?: readonly ConversationDetail[];
  readonly suggestions?: (view: ViewContext) => readonly StepSpec[];
  readonly status?: "ready" | "not_ready";
  readonly sourceLabels?: Readonly<Record<string, string | null>>;
  readonly objects?: Readonly<Record<string, {readonly type_id: string; readonly name: string; readonly label?: string}>>;
  readonly completeAfterReads?: number;
  readonly answer?: (body: any, queued: ChatTurn) => Turn;
  readonly search?: (q: string, conversations: readonly Conversation[]) => readonly SearchRow[];
  readonly trace?: (turn: ChatTurn) => unknown;
  readonly overrides?: (path: string, request: Request) => Reply | Promise<Reply> | undefined;
};

export type CopilotApi = {
  readonly reply: (path: string, request: Request) => Reply | Promise<Reply>;
  readonly log: ApiLog;
  readonly backend: CopilotBackend;
  readonly proposalLog: ProposalsLog;
};

type Pending = {readonly conversationId: string; readonly turnId: string; reads: number; readonly final: Turn};

export function copilotApi(options: CopilotOptions = {}): CopilotApi {
  const backend: CopilotBackend = {conversations: [], details: new Map(), created: [], turnBodies: [], turnPosts: [],
    detailReads: [], suggestionBodies: [], searches: [], searchReads: [], sourceReads: [], traceReads: [], cancels: []};
  for (const detail of options.conversations ?? []) {
    backend.conversations.push(detail.conversation);
    backend.details.set(detail.conversation.id, structuredClone(detail));
  }
  const log: ApiLog = {searches: [], sessions: [], paths: []};
  const shell = shellApi();
  const proposals = proposalApi({objects: id => {
    const known = options.objects?.[id];
    return known ? {json: objectDetail(id, known.type_id, known.name, known.label)} : undefined;
  }});
  const pending: Pending[] = [];
  const completeAfter = options.completeAfterReads ?? 1;
  let created = 0;

  const notFound: Reply = {status: 404, json: {detail: "Conversation not found"}};
  const turnNotFound: Reply = {status: 404, json: {detail: "Conversation turn not found"}};
  const replace = (detail: ConversationDetail, turn: Turn) => {
    const index = detail.turns.findIndex(item => item.id === turn.id);
    if (index >= 0) detail.turns[index] = turn;
  };
  const touch = (id: string) => {
    const updated = new Date().toISOString();
    const index = backend.conversations.findIndex(item => item.id === id);
    const found = backend.conversations[index];
    if (!found) return;
    const next = {...found, updated_at: updated};
    backend.conversations.splice(index, 1);
    backend.conversations.unshift(next);
    const detail = backend.details.get(id);
    if (detail) detail.conversation = next;
  };

  function readDetail(id: string): Reply {
    backend.detailReads.push({id, at: Date.now()});
    const detail = backend.details.get(id);
    if (!detail) return notFound;
    for (const item of pending.filter(entry => entry.conversationId === id)) {
      item.reads += 1;
      if (item.reads >= completeAfter) {
        replace(detail, item.final);
        pending.splice(pending.indexOf(item), 1);
      }
    }
    return {json: structuredClone(detail)};
  }

  function postTurn(id: string, body: any): Reply {
    backend.turnBodies.push(body);
    backend.turnPosts.push({id, at: Date.now()});
    const detail = backend.details.get(id);
    if (!detail) return notFound;
    const sequence = Math.max(detail.last_sequence, detail.turns.length) + 1;
    const queued = completedTurn({id: `t${sequence}`, sequence, question: String(body?.question ?? ""),
      mode: body?.mode === "personal" ? "personal" : "evidence_search", status: "queued"});
    const final = options.answer?.(body, queued) ?? completedTurn({id: queued.id, sequence, question: queued.run.question,
      mode: queued.run.mode === "personal" ? "personal" : "evidence_search"});
    detail.turns.push(queued);
    detail.last_sequence = sequence;
    pending.push({conversationId: id, turnId: queued.id, reads: 0, final});
    touch(id);
    return {status: 202, json: queued};
  }

  function search(q: string): Reply {
    backend.searches.push(q);
    backend.searchReads.push({q, at: Date.now()});
    const rows = options.search?.(q, backend.conversations) ?? backend.conversations
      .filter(item => item.title.toLowerCase().includes(q.trim().toLowerCase()))
      .map(item => ({conversation: item, snippet: item.title, matched_field: "title" as const, turn_id: null, status: null}));
    return {json: rows};
  }

  function copilot(path: string, request: Request): Reply | undefined {
    const method = request.method(), url = new URL(request.url());
    if (path === "/api/conversations" && method === "GET") return {json: structuredClone(backend.conversations)};
    if (path === "/api/conversations" && method === "POST") {
      const body = request.postDataJSON() as {readonly title: string};
      backend.created.push(body);
      created += 1;
      const now = new Date().toISOString();
      const made = conversation(`c-new-${created}`, body.title, now);
      backend.conversations.unshift(made);
      backend.details.set(made.id, {conversation: made, turns: [], last_sequence: 0});
      return {status: 201, json: made};
    }
    if (path === "/api/conversations/search" && method === "GET") return search(url.searchParams.get("q") ?? "");
    if (path === "/api/assistant/suggestions" && method === "POST") {
      const body = request.postDataJSON() as {readonly view: ViewContext};
      backend.suggestionBodies.push({at: Date.now(), body});
      return {json: {items: options.suggestions?.(body.view) ?? []}};
    }
    if (path === "/api/personal-ai/status" && method === "GET") return {json: statusBody(options.status === "ready")};
    const source = /^\/api\/sources\/([^/]+)$/.exec(path);
    if (source?.[1] && method === "GET") {
      const id = decodeURIComponent(source[1]);
      const labels = options.sourceLabels ?? {};
      if (!(id in labels)) return undefined;
      backend.sourceReads.push(id);
      const label = labels[id];
      return label ? {json: sourceBody(id, label)} : {status: 404, json: {detail: "Evidence not found"}};
    }
    const parts = /^\/api\/conversations\/([^/]+)(?:\/turns(?:\/([^/]+)(?:\/(cancel|trace))?)?)?$/.exec(path);
    if (!parts?.[1]) return undefined;
    const id = decodeURIComponent(parts[1]), turnId = parts[2] ? decodeURIComponent(parts[2]) : null, verb = parts[3];
    const isTurns = path.includes("/turns");
    if (!isTurns && method === "GET") return readDetail(id);
    if (isTurns && turnId === null && method === "POST") return postTurn(id, request.postDataJSON());
    const detail = backend.details.get(id);
    if (!detail) return notFound;
    const turn = detail.turns.find(item => item.id === turnId);
    if (!turn || isHidden(turn)) return turnNotFound;
    if (verb === "cancel" && method === "POST") {
      backend.cancels.push(turn.id);
      const cancelled = {...turn, run: {...turn.run, status: "cancelled" as const}};
      replace(detail, cancelled);
      const index = pending.findIndex(item => item.turnId === turn.id);
      if (index >= 0) pending.splice(index, 1);
      return {json: cancelled};
    }
    if (verb === "trace" && method === "GET") {
      backend.traceReads.push(turn.id);
      return {json: options.trace?.(turn) ?? defaultTrace(turn)};
    }
    return undefined;
  }

  const reply = (path: string, request: Request): Reply | Promise<Reply> => {
    const url = new URL(request.url());
    if (path.startsWith("/api")) log.paths.push(path + url.search);
    const bearer = (request.headers()["authorization"] ?? "").replace(/^Bearer /, "");
    if (path === "/api/session") log.sessions.push(bearer);
    if (path === "/api/entities/search") log.searches.push(url.searchParams.get("q") ?? "");
    const override = options.overrides?.(path, request);
    if (override !== undefined) return override;
    return copilot(path, request) ?? proposals.reply(path, request) ?? shell.reply(path, request);
  };
  return {reply, log, backend, proposalLog: proposals.log};
}

export type OpenedCopilot = Opened & Omit<CopilotApi, "reply"> & {readonly pane: Locator};

export async function openCoPilot(code: Bundle, who: CopilotWho, path = "/", options: CopilotOptions = {}):
  Promise<OpenedCopilot> {
  const api = copilotApi(options);
  const opened = await openPage(code, api.reply, {path, width: 1280, height: 800, colorScheme: "dark"});
  await signIn(opened.page, tokens[who]);
  const panel = pane(opened.page);
  await browserExpect(panel).toBeVisible();
  return {...opened, log: api.log, backend: api.backend, proposalLog: api.proposalLog, pane: panel};
}

export function pane(page: Page): Locator {
  return page.locator("#copilot-pane");
}

export function composer(page: Page): Locator {
  return pane(page).getByRole("textbox", {name: "Ask the co-pilot"});
}

export async function askInPane(page: Page, text: string): Promise<void> {
  const input = composer(page);
  await input.fill(text);
  await input.press("Enter");
}

export function toolbar(page: Page, name: string): Locator {
  return pane(page).getByRole("toolbar", {name, exact: true});
}

export function stepChip(page: Page, toolbarName: string, label: string): Locator {
  return toolbar(page, toolbarName).getByRole("button", {name: label, exact: true});
}

export function toastText(page: Page, text: string): Locator {
  return page.locator("[data-sonner-toast]").filter({hasText: text});
}

export function feedArticles(page: Page): Locator {
  return pane(page).getByRole("feed").getByRole("article");
}

export function currentPath(page: Page): string {
  const url = new URL(page.url());
  return url.pathname + url.search;
}

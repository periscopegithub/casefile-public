import {expect as browserExpect, type Page, type Request} from "@playwright/test";
import {feedEntry, HIGHER, SELF, screenSessions} from "../dashboard/screensTestSupport";
import {presentation} from "../entities/entitiesTestSupport";
import {openPage, origin, sourcePath} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";

// Contract §4.0: this harness imports no insights or hypotheses production module; its fixtures are plain JSON.
export type InsightsWho = "ana" | "ben" | "vic";

export const insightsTokens: Readonly<Record<InsightsWho, string>> = {
  ana: "synthetic-insights-token-ana-0000000001",
  ben: "synthetic-insights-token-ben-0000000002",
  vic: "synthetic-insights-token-vic-0000000003",
};

export {feedEntry, HIGHER, SELF};

const CONFIG = {auth_mode: "development", supabase_url: "", supabase_publishable_key: "", ai_available: false,
  deployment_profile: "local", connection_console_url: null, release_id: null};
const SESSIONS = {ana: screenSessions.ana, ben: screenSessions.ben, vic: screenSessions.vic};

export const insightsEntry = `
  import {StrictMode} from "react";
  import {createRoot} from "react-dom/client";
  import {BrowserRouter, Route, Routes, useLocation} from "react-router";
  import {NuqsAdapter} from "nuqs/adapters/react-router/v7";
  import {Toaster} from "sonner";
  import {SessionContext} from "${sourcePath("api/session.ts")}";
  import {ChangesProvider} from "${sourcePath("api/useChanges.ts")}";
  import {PresentationProvider} from "${sourcePath("api/usePresentation.ts")}";
  import {ViewContextProvider, useCurrentView} from "${sourcePath("copilot/viewContext.tsx")}";
  import {TooltipProvider} from "${sourcePath("ui/tooltip.tsx")}";
  import {InsightsPage} from "${sourcePath("insights/InsightsPage.tsx")}";
  import {HypothesesPage} from "${sourcePath("hypotheses/HypothesesPage.tsx")}";
  import "${sourcePath("styles/app.css")}";
  const CONFIG = ${JSON.stringify(CONFIG)};
  const TOKENS = ${JSON.stringify(insightsTokens)};
  const SESSIONS = ${JSON.stringify(SESSIONS)};
  const query = window.location.search.replace(/^\\?/, "").split("&").filter(part => part !== "");
  const asked = query.find(part => part.startsWith("as="))?.slice(3) ?? "ana";
  const who = Object.hasOwn(TOKENS, asked) ? asked : "ana";
  const rest = query.filter(part => !part.startsWith("as=")).join("&");
  window.history.replaceState(null, "", window.location.pathname + (rest ? "?" + rest : "") + window.location.hash);
  const signedIn = {config: CONFIG, token: TOKENS[who], session: SESSIONS[who], signOut() {}, refresh() {}};
  function Probe() {
    const view = useCurrentView();
    const location = useLocation();
    return <>
      <output id="location-probe">{location.pathname + location.search}</output>
      <pre id="view-probe">{JSON.stringify(view)}</pre>
    </>;
  }
  function Harness() {
    return <SessionContext.Provider value={signedIn}>
      <BrowserRouter><NuqsAdapter><ChangesProvider><ViewContextProvider><PresentationProvider><TooltipProvider>
        <Routes>
          <Route path="/insights" element={<InsightsPage />} />
          <Route path="/hypotheses" element={<HypothesesPage />} />
          <Route path="/graph" element={<h1>Graph stub</h1>} />
          <Route path="/sources/:evidenceId" element={<h1>Source stub</h1>} />
          <Route path="/review" element={<h1>Review stub</h1>} />
          <Route path="/data" element={<h1>Data stub</h1>} />
        </Routes>
        <Probe />
        <Toaster theme="dark" />
      </TooltipProvider></PresentationProvider></ViewContextProvider></ChangesProvider></NuqsAdapter></BrowserRouter>
    </SessionContext.Provider>;
  }
  createRoot(document.getElementById("root")).render(<StrictMode><Harness /></StrictMode>);`;

export const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const AT = "2026-11-24T08:00:00+00:00";
const SHA = (c: string) => c.repeat(64);
export const requestId = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;

type Json = Record<string, unknown>;

export function datasetJson(overrides: object = {}): Json {
  return {id: "accounts", name: "Accounts", kind: "object", type_id: "account", type_version: 1, request_id: requestId(1),
    created_by: "ana", created_at: AT, ...overrides};
}

export function revisionJson(overrides: object = {}): Json {
  return {reference_manifest: null, pipeline: null, engine_version: null, output_sha256: null, pipeline_run: null,
    transformed_sample_rows: [], id: "input-1", dataset_id: "accounts", job_id: "j-1", number: 1, upload_id: "u-1",
    mapping_version: 1, expected_version: 3, request_id: requestId(2), status: "approved", source_sha256: SHA("a"),
    preview_digest: SHA("c"), counts: {new: 3}, changes: [], errors: [], created_by: "ana", created_at: AT,
    reviewed_by: "ben", reviewed_at: AT, decision_request_id: requestId(3), applied_version: 4,
    quality_policy_version: null, quality_report: null, acknowledged_warning_ids: [], ...overrides};
}

export function mappingJson(overrides: object = {}): Json {
  return {source_id_field: "source_id", display_name_field: null,
    properties: {currency_code: "currency", amount_raw: "balance_minor"}, ignored_fields: [], source: null, target: null,
    dataset_id: "accounts", version: 1, request_id: requestId(4), created_by: "ana", created_at: AT, ...overrides};
}

export function summaryJson(overrides: object = {}): Json {
  return {id: "balances", name: "Balances", request_id: requestId(5), created_by: "ana", created_at: AT, ...overrides};
}

export const MEASURES = [{op: "count", name: "Rows"},
  {op: "sum", name: "Balance", property: "balance_minor", currency_property: null}];

export function summaryVersionJson(overrides: object = {}): Json {
  return {summary_id: "balances", version: 1, dataset_id: "accounts", group_by: ["currency"], measures: MEASURES,
    engine_version: "1", request_id: requestId(6), created_by: "ana", created_at: AT, ...overrides};
}

export const SOURCE_QUOTE = 'A-1,"9007199254740993.001",USD';

const sourceRow = {source_id: "A-1", record_id: "account-a", row_number: 1, locator: "CSV row 2",
  values: {balance_minor: "9007199254740993.001", currency: "USD"},
  raw_values: {amount_raw: "9007199254740993.001", currency_code: "USD"},
  source: {dataset_id: "accounts", revision_id: "input-1", upload_id: "u-1", source_sha256: SHA("a"), row_number: 1,
    locator: "CSV row 2", quote: SOURCE_QUOTE},
  property_fields: {balance_minor: "amount_raw", currency: "currency_code"}, pipeline: null, reference_source: null,
  reference_values: null, reference_property_fields: {}, reference_pipeline: null};

const groupJson = {keys: [{property: "currency", kind: "string", value: "USD"}], input_rows: 3,
  source_ids: ["A-1", "A-2", "A-3"], measures: [
    {op: "count", name: "Rows", value: 3, source_ids: ["A-1", "A-2", "A-3"], missing_count: 0, null_count: 0},
    {op: "sum", name: "Balance", value: "9007199254740993.001", source_ids: ["A-1"], missing_count: 1, null_count: 1}]};

export const DECISION = {definition_sha256: SHA("b"), manifest_sha256: SHA("e"), source_lineage_sha256: SHA("f"),
  result_sha256: SHA("1"), lineage_sha256: SHA("2")};

const computed = {input_manifest: {dataset_id: "accounts", revision_id: "input-1", source_sha256: SHA("a"),
  mapping_version: 1, pipeline: null, engine_version: null, output_sha256: null, preview_digest: SHA("c"),
  reference_manifest: null, snapshot_sha256: SHA("d"), quality_report_digest: null, acknowledged_warning_ids: []},
manifest_sha256: SHA("e"), source_rows: [sourceRow], source_lineage_sha256: SHA("f"),
result: {engine_version: "1", input_rows: 3, groups: [groupJson], result_sha256: SHA("1"), lineage_sha256: SHA("2")},
result_sha256: SHA("1"), lineage_sha256: SHA("2")};

const pending = {input_manifest: null, manifest_sha256: null, source_rows: [], source_lineage_sha256: null, result: null,
  result_sha256: null, lineage_sha256: null};

export function runJson(status: string, overrides: object = {}): Json {
  const done = !["queued", "running", "failed", "cancelled"].includes(status);
  const decided = status === "published" || status === "rejected";
  return {id: "run-1", summary_id: "balances", dataset_id: "accounts", job_id: "job-1", definition_version: 1,
    input_revision_id: "input-1", expected_version: 7, request_id: requestId(7), status, definition_sha256: SHA("b"),
    engine_version: "1", created_by: "ana", created_at: AT, input_quality_report: null,
    input_acknowledged_warning_ids: [], errors: [], ...(done ? computed : pending),
    reviewed_by: decided ? "ben" : null, reviewed_at: decided ? AT : null,
    decision_request_id: decided ? requestId(8) : null, decision_sha256: decided ? SHA("3") : null,
    publication_id: status === "published" ? "publication-1" : null, applied_version: status === "published" ? 8 : null,
    ...overrides};
}

export const VIEW_NODES = Array.from({length: 12}, (_, index) =>
  ({id: `n${index + 1}`, x: index * 10, y: index * 5, pinned: false}));
export const VIEW_STATE = {nodes: VIEW_NODES, viewport: {x: 0, y: 0, zoom: 1}, hidden_types: [], hidden_link_types: [],
  hidden_ids: []};

export function graphViewJson(overrides: object = {}): Json {
  return {id: "view-1", name: "Harbour view", version: 3, state: VIEW_STATE, ...overrides};
}

export const TABLE_PANEL = {id: requestId(11), title: "Balances by currency", kind: "summary_table",
  summary_id: "balances", run_id: "run-1"};
export const GRAPH_PANEL = {id: requestId(12), title: "Harbour network", kind: "graph_link", state: VIEW_STATE};

export function dashboardVersionJson(overrides: object = {}): Json {
  return {dashboard_id: "dashboard-1", title: "Published balances", version: 1, request_id: requestId(9),
    expected_version: null, created_by: "ana", created_at: AT, panels: [TABLE_PANEL, GRAPH_PANEL], ...overrides};
}

export function hypothesisJson(overrides: object = {}): Json {
  return {id: "H1", title: "Tan Wei Ming runs the Jurong route", statement: "The Jurong shipments follow his calls.",
    supporting: ["JD-TEXT-t1"], contradicting: [], status: "under_review", ...overrides};
}

export const EVIDENCE = [{id: "JD-TEXT-t1", title: "Surveillance log 12", kind: "text"},
  {id: "JD-TEXT-t2", title: "Harbour manifest 3", kind: "text"}];

export type InsightsState = {
  summaries: Json[]; versions: Record<string, Json[]>; runs: Record<string, Json[]>; datasets: Json[];
  revisions: Record<string, Json[]>; mappings: Record<string, Json[]>; dashboards: Json[];
  dashboardVersions: Record<string, Json[]>; hiddenPanels: string[]; graphViews: Json[]; version: number;
  hypotheses: Json[]; evidence: Json[];
};

export type InsightsLog = {
  readonly gets: string[];
  readonly sent: {readonly method: string; readonly path: string; readonly body: unknown}[];
};

export type InsightsOptions = {
  readonly state?: Partial<InsightsState>;
  readonly approval?: (path: string, who: InsightsWho) => Reply | undefined;
  readonly decide?: (path: string, who: InsightsWho, body: unknown) => Reply | undefined;
  readonly stream?: () => Reply | Promise<Reply>;
  readonly workspace?: (state: InsightsState) => Reply | undefined;
  readonly readyAfterMs?: number;
  readonly intercept?: (path: string, call: number) => Reply | Promise<Reply> | undefined;
};

const never = () => new Promise<Reply>(() => undefined);
const notFound = (detail: string): Reply => ({status: 404, json: {detail}});
const eligibility = (canApprove: boolean, reason: string | null): Reply => ({json: {can_approve: canApprove, reason}});

function whoOf(request: Request): InsightsWho {
  const bearer = (request.headers().authorization ?? "").replace(/^Bearer\s+/i, "");
  return (Object.keys(insightsTokens) as InsightsWho[]).find(who => insightsTokens[who] === bearer) ?? "ana";
}

function bodyOf(request: Request): unknown {
  const text = request.postData();
  if (text === null || text === "") return null;
  try { return JSON.parse(text) as unknown; } catch (cause) { if (cause instanceof SyntaxError) return text; throw cause; }
}

export function insightsApi(options: InsightsOptions = {}): {
  readonly reply: (path: string, request: Request) => Reply | Promise<Reply>; readonly log: InsightsLog;
  readonly state: InsightsState;
} {
  const state: InsightsState = {summaries: [], versions: {}, runs: {}, datasets: [], revisions: {}, mappings: {},
    dashboards: [], dashboardVersions: {}, hiddenPanels: [], graphViews: [], version: 7, hypotheses: [], evidence: [],
    ...options.state};
  const log: InsightsLog = {gets: [], sent: []};
  const seen = new Map<string, number>();
  let serial = 0;
  const getCalls = new Map<string, number>();
  const next = () => { serial += 1; return serial; };
  const list = <T>(map: Record<string, T[]>, key: string): T[] => { map[key] ??= []; return map[key]; };

  function itemEligibility(creator: unknown, who: InsightsWho): Reply {
    if (creator === who) return eligibility(false, SELF);
    if (who === "ana" || who === "vic") return eligibility(false, HIGHER);
    return eligibility(true, null);
  }

  function readRuns(summaryId: string): Json[] {
    const runs = list(state.runs, summaryId);
    for (const run of runs) {
      if (run.status !== "queued") continue;
      const first = seen.get(String(run.id));
      if (first === undefined) seen.set(String(run.id), Date.now());
      else if (Date.now() - first >= (options.readyAfterMs ?? 0)) Object.assign(run, computed, {status: "ready"});
    }
    return runs;
  }

  function summaryRoute(method: string, parts: readonly string[], who: InsightsWho, body: unknown,
    path: string): Reply | undefined {
    const [, id, family, runId, action] = parts;
    if (id === undefined) {
      if (method === "GET") return {json: state.summaries};
      if (method === "POST") {
        const input = body as Json;
        const created = summaryJson({id: `s-${next()}`, name: input.name, request_id: input.request_id,
          created_by: who});
        state.summaries.push(created);
        return {status: 201, json: created};
      }
      return undefined;
    }
    if (!state.summaries.some(item => item.id === id)) return notFound("Summary not found");
    if (family === "versions") {
      const versions = list(state.versions, id);
      if (method === "GET") return {json: versions};
      if (method === "POST") {
        const saved = {...(body as Json), summary_id: id, version: versions.length + 1, engine_version: "1",
          created_by: who, created_at: AT};
        versions.push(saved);
        return {status: 201, json: saved};
      }
    }
    if (family !== "runs") return undefined;
    if (runId === undefined) {
      if (method === "GET") return {json: readRuns(id)};
      if (method === "POST") {
        const input = body as Json;
        const version = list(state.versions, id).find(item => item.version === input.definition_version);
        const run = runJson("queued", {id: `r-${next()}`, summary_id: id, dataset_id: version?.dataset_id ?? "",
          job_id: `job-${serial}`, definition_version: input.definition_version,
          input_revision_id: input.input_revision_id, expected_version: input.expected_version,
          request_id: input.request_id, created_by: who});
        list(state.runs, id).push(run);
        return {status: 202, json: run};
      }
      return undefined;
    }
    const run = list(state.runs, id).find(item => item.id === runId);
    if (!run) return notFound("Summary run not found");
    if (method === "GET" && action === "approval") {
      return options.approval?.(path, who) ?? itemEligibility(run.created_by, who);
    }
    if (method === "POST" && (action === "approve" || action === "reject")) {
      const answer = options.decide?.(path, who, body);
      if (answer) return answer;
      if (action === "approve") state.version += 1;
      Object.assign(run, {status: action === "approve" ? "published" : "rejected", reviewed_by: who, reviewed_at: AT,
        decision_request_id: (body as Json | null)?.request_id ?? null, decision_sha256: SHA("3"),
        publication_id: action === "approve" ? "publication-1" : null,
        applied_version: action === "approve" ? state.version : null});
      return {json: run};
    }
    if (method === "POST" && action === "cancel") {
      Object.assign(run, {status: "cancelled"});
      return {json: run};
    }
    return undefined;
  }

  function datasetRoute(method: string, parts: readonly string[]): Reply | undefined {
    const [, id, family, item, action] = parts;
    if (method !== "GET") return undefined;
    if (id === undefined) return {json: state.datasets};
    if (!state.datasets.some(entry => entry.id === id)) return notFound("Dataset not found");
    if (family === "revisions" && item === undefined) return {json: list(state.revisions, id)};
    if (family === "mappings" && item === undefined) return {json: list(state.mappings, id)};
    if (family === "uploads" && action === "source") {
      return list(state.revisions, id).some(entry => entry.upload_id === item)
        ? {body: "source_id,amount_raw,currency_code\nA-1,9007199254740993.001,USD\n", contentType: "text/csv"}
        : notFound("Upload not found");
    }
    return undefined;
  }

  function resolution(panel: Json): Reply {
    if (state.hiddenPanels.includes(String(panel.id))) return notFound("Dashboard panel not found");
    const base = {panel_id: panel.id, status: "available", message: null, newer_run_id: null};
    if (panel.kind === "graph_link") return {json: {...base, run: null, definition: null, graph: panel.state}};
    const run = list(state.runs, String(panel.summary_id)).find(item => item.id === panel.run_id);
    const definition = list(state.versions, String(panel.summary_id))
      .find(item => item.version === run?.definition_version);
    if (!run || run.status !== "published" || !definition) return notFound("Dashboard panel not found");
    return {json: {...base, run, definition, graph: null}};
  }

  function dashboardRoute(method: string, parts: readonly string[], who: InsightsWho, body: unknown): Reply | undefined {
    const [, id, family, number, sub, panelId] = parts;
    if (id === undefined) {
      if (method === "GET") return {json: state.dashboards};
      if (method === "POST") {
        const input = body as Json, dashboardId = `dashboard-${state.dashboards.length + 1}`;
        const version = {...input, dashboard_id: dashboardId, version: 1, expected_version: null, created_by: who,
          created_at: AT};
        state.dashboardVersions[dashboardId] = [version];
        state.dashboards.push({id: dashboardId, title: input.title, version: 1, created_by: who, created_at: AT,
          updated_at: AT, data_source_id: "T0003"});
        return {status: 201, json: version};
      }
      return undefined;
    }
    const entry = state.dashboards.find(item => item.id === id);
    if (!entry) return notFound("Dashboard not found");
    const versions = list(state.dashboardVersions, id);
    const latest = versions.reduce<Json | undefined>((best, item) =>
      !best || Number(item.version) > Number(best.version) ? item : best, undefined);
    if (family === undefined && method === "GET") return latest ? {json: latest} : notFound("Dashboard not found");
    if (family !== "versions") return undefined;
    if (number === undefined) {
      if (method === "GET") return {json: versions};
      if (method === "POST") {
        const input = body as Json;
        if (input.expected_version !== latest?.version) {
          return {status: 409, json: {detail: "Dashboard changed; reload before saving"}};
        }
        const saved = {...input, dashboard_id: id, version: Number(latest?.version ?? 0) + 1, created_by: who,
          created_at: AT};
        versions.push(saved);
        Object.assign(entry, {title: input.title, version: saved.version, updated_at: AT});
        return {status: 201, json: saved};
      }
      return undefined;
    }
    const version = versions.find(item => String(item.version) === number);
    if (!version) return notFound("Dashboard version not found");
    if (sub === undefined && method === "GET") return {json: version};
    if (sub === "panels" && panelId !== undefined && method === "GET") {
      const panel = (version.panels as Json[]).find(item => item.id === panelId);
      return panel ? resolution(panel) : notFound("Dashboard panel not found");
    }
    return undefined;
  }

  const reply = (path: string, request: Request): Reply | Promise<Reply> => {
    const method = request.method(), url = new URL(request.url()), who = whoOf(request);
    if (method === "GET") {
      if (path.startsWith("/api/")) log.gets.push(path + url.search);
    } else {
      log.sent.push({method, path, body: bodyOf(request)});
    }
    if (!path.startsWith("/api/")) return undefined;
    const body = method === "GET" ? null : bodyOf(request);
    const parts = path.slice(5).split("/").map(decodeURIComponent);
    if (method === "GET" && options.intercept) {
      const call = (getCalls.get(path) ?? 0) + 1;
      getCalls.set(path, call);
      const answer = options.intercept(path, call);
      if (answer !== undefined) return answer;
    }
    if (method === "GET" && path === "/api/presentation") return {json: presentation};
    if (method === "GET" && path === "/api/changes") {
      return {json: {entries: [], cursor: url.searchParams.get("after") ?? "c:9", more: false}};
    }
    if (method === "GET" && path === "/api/changes/stream") return options.stream?.() ?? never();
    if (method === "GET" && path === "/api/workspace") {
      return options.workspace?.(state) ?? {json: {meta: {title: "Ontograph", description: "", synthetic: true,
        version: state.version}, tasks: [], hypotheses: state.hypotheses, evidence: state.evidence}};
    }
    if (method === "GET" && path === "/api/graph/views") return {json: state.graphViews};
    if (parts[0] === "summaries") return summaryRoute(method, parts, who, body, path) ?? undefined;
    if (parts[0] === "datasets") return datasetRoute(method, parts) ?? undefined;
    if (parts[0] === "dashboards") return dashboardRoute(method, parts, who, body) ?? undefined;
    return undefined;
  };
  return {reply, log, state};
}

export function publishedState(): Partial<InsightsState> {
  return {datasets: [datasetJson()], revisions: {accounts: [revisionJson()]}, mappings: {accounts: [mappingJson()]},
    summaries: [summaryJson()], versions: {balances: [summaryVersionJson()]}, runs: {balances: [runJson("published")]},
    graphViews: [graphViewJson()]};
}

export function readyState(createdBy: InsightsWho = "ana"): Partial<InsightsState> {
  return {...publishedState(), runs: {balances: [runJson("ready", {created_by: createdBy})]}};
}

export function dashboardState(versions: readonly Json[] = [dashboardVersionJson()]): Partial<InsightsState> {
  const last = versions.at(-1) ?? dashboardVersionJson();
  return {...publishedState(), dashboards: [{id: "dashboard-1", title: last.title, version: last.version,
    created_by: "ana", created_at: AT, updated_at: AT, data_source_id: "T0003"}],
  dashboardVersions: {"dashboard-1": [...versions]}};
}

const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

// Waits for the first changes head read, one second more (the restart reload after it) and a quiet second.
export async function settleInsights(log: InsightsLog): Promise<void> {
  const started = Date.now();
  let headAt = 0, gets = log.gets.length, sent = log.sent.length, quietSince = Date.now();
  for (;;) {
    const now = Date.now();
    if (headAt === 0 && log.gets.includes("/api/changes")) headAt = now;
    if (log.gets.length !== gets || log.sent.length !== sent) {
      gets = log.gets.length;
      sent = log.sent.length;
      quietSince = now;
    }
    if (headAt > 0 && now - headAt >= 1000 && now - quietSince >= 1000) return;
    if (now - started > 8000) throw new Error("The screen did not settle within 8 s");
    await sleep(100);
  }
}

export function insightsPath(path: string, who: InsightsWho = "ana"): string {
  return `${path}${path.includes("?") ? "&" : "?"}as=${who}`;
}

export async function openInsights(code: Bundle, path: string, who: InsightsWho = "ana", options: InsightsOptions = {}) {
  const api = insightsApi(options);
  const opened = await openPage(code, api.reply, {path: insightsPath(path, who), width: 1280, height: 800,
    colorScheme: "dark"});
  try {
    await browserExpect(opened.page.getByRole("heading", {level: 1})).toBeVisible({timeout: 5000});
    await settleInsights(api.log);
  } catch (cause) {
    await opened.browser.close();
    throw cause;
  }
  return {...opened, log: api.log, state: api.state};
}

export async function reopenInsights(page: Page, path: string, who: InsightsWho, log: InsightsLog): Promise<void> {
  const before = log.gets.filter(item => item === "/api/changes").length;
  await page.goto(`${origin}${insightsPath(path, who)}`);
  await browserExpect(page.getByRole("heading", {level: 1})).toBeVisible({timeout: 5000});
  await browserExpect.poll(() => log.gets.filter(item => item === "/api/changes").length).toBeGreaterThan(before);
  await settleInsights(log);
}

export async function insightsLocation(page: Page): Promise<string> {
  return await page.locator("#location-probe").textContent() ?? "";
}

export async function viewProbe(page: Page): Promise<unknown> {
  const started = Date.now();
  for (;;) {
    const view = JSON.parse(await page.locator("#view-probe").textContent() ?? "null") as unknown;
    if (view !== null) return view;
    if (Date.now() - started > 5000) return null;
    await sleep(100);
  }
}

export function insightsView(route: string, title: string, focus: string | null): unknown {
  return {view: "insights", title, route, type_id: null, query: "", sort: null, order: null, page: 1, object_ids: [],
    focus_id: focus, selection_ids: [], graph: null};
}

export function hypothesesProbe(route: string, query: string): unknown {
  return {view: "hypotheses", title: "Hypotheses", route, type_id: null, query, sort: null, order: null, page: 1,
    object_ids: [], focus_id: null, selection_ids: [], graph: null};
}

export function changeEvents(topics: readonly string[]): Reply {
  return {contentType: "text/event-stream", body: `event: change\ndata: ${JSON.stringify(feedEntry("ben",
    {cause: {kind: "workspace", id: null}, topics}))}\n\nevent: reconnect\ndata: {}\n\n`};
}

export const params = (location: string) => new URLSearchParams(location.split("?")[1] ?? "");
export const posts = (log: InsightsLog, path: string) =>
  log.sent.filter(item => item.method === "POST" && item.path === path);

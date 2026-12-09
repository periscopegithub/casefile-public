import {expect as browserExpect, type Locator, type Page, type Request} from "@playwright/test";
import {HIGHER, SELF, screenSessions} from "../dashboard/screensTestSupport";
import {presentation} from "../entities/entitiesTestSupport";
import {openPage, sourcePath} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";

// Contract §4.0: this harness imports no web/src/automation production module; its fixtures are plain JSON.
export type DefinitionsWho = "ana" | "ben" | "vic";

export const definitionsTokens: Readonly<Record<DefinitionsWho, string>> = {
  ana: "synthetic-definitions-token-ana-0000001",
  ben: "synthetic-definitions-token-ben-0000002",
  vic: "synthetic-definitions-token-vic-0000003",
};
export {HIGHER, SELF};
export const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const CONFIG = {auth_mode: "development", supabase_url: "", supabase_publishable_key: "", ai_available: false,
  deployment_profile: "local", connection_console_url: null, release_id: null};
const SESSIONS = {ana: screenSessions.ana, ben: screenSessions.ben, vic: screenSessions.vic};

export function definitionsEntry(route: string, page: {readonly file: string; readonly name: string}): string {
  return `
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
  import {${page.name}} from "${sourcePath(page.file)}";
  import "${sourcePath("styles/app.css")}";
  const CONFIG = ${JSON.stringify(CONFIG)};
  const TOKENS = ${JSON.stringify(definitionsTokens)};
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
          <Route path="${route}" element={<${page.name} />} />
          <Route path="/graph" element={<h1>Graph stub</h1>} />
          <Route path="/review" element={<h1>Review stub</h1>} />
        </Routes>
        <Probe />
        <Toaster theme="dark" />
      </TooltipProvider></PresentationProvider></ViewContextProvider></ChangesProvider></NuqsAdapter></BrowserRouter>
    </SessionContext.Provider>;
  }
  createRoot(document.getElementById("root")).render(<StrictMode><Harness /></StrictMode>);`;
}

export const automationEntry = definitionsEntry("/automation", {file: "automation/AutomationPage.tsx",
  name: "AutomationPage"});

const AT = "2026-11-24T08:00:00+00:00";
type Json = Record<string, unknown>;

const typeEntry = (kind: string, definition: Json, extra: object = {}) => ({kind, id: definition.id,
  label: definition.label, status: "active", latest_version: 1, versions: [1], definition, ...extra});

export const AUTOMATION_TYPES_JSON: unknown = {
  object_types: [typeEntry("object", {id: "person", version: 1, label: "Person",
    properties: [{name: "name", label: "Name", kind: "text", nullable: false}]})],
  link_types: [typeEntry("link", {id: "knows", version: 1, label: "Knows", directional: false,
    allowed_pairs: [{source: "person", target: "person"}]})],
  value_types: [],
  interfaces: [],
};

const parameter = (name: string, label: string, kind: string, extra: object = {}) =>
  ({name, label, kind, required: true, max_length: 200, object_types: [], link_types: [], ...extra});
const actionDefinition = (id: string, label: string, parameters: object[], edits: object[], extra: object = {}) =>
  ({id, version: 1, label, description: `${label}.`, parameters, edits, review: "approver",
    evidence: {min_sources: 0, quote_required: false}, entry: "dialog", ...extra});

export const AUTOMATION_ACTION_TYPES_JSON: unknown = [
  {definition: actionDefinition("create_task", "Create task", [], [{op: "create_task"}]), draft: null, builtin: true,
    active_version: 1, latest_version: 1},
  {definition: actionDefinition("create_object", "Create object", [parameter("object_type", "Object type", "object_type"),
    parameter("name", "Name", "text")], [{op: "create_object", type: "$object_type", name: "$name"}],
  {evidence: {min_sources: 1, quote_required: false}, entry: "evidence"}), draft: null, builtin: true,
  active_version: 1, latest_version: 1},
  {definition: actionDefinition("create_link", "Create link", [parameter("link_type", "Relationship", "link_type"),
    parameter("source", "From", "object"), parameter("target", "To", "object")],
  [{op: "create_link", type: "$link_type", source: "$source", target: "$target"}], {entry: "graph_pair"}), draft: null,
  builtin: true, active_version: 1, latest_version: 1},
  {definition: actionDefinition("record_employment", "Record employment",
    [parameter("person", "Person", "object", {object_types: ["person"]})],
    [{op: "create_link", type: "knows", source: "$person", target: "$person"}]), draft: null, builtin: false,
  active_version: 1, latest_version: 1},
];

export const WATCH_NEW_PEOPLE: Json = {id: "watch_new_people", version: 1, label: "Watch new people", description: "",
  watch: {kind: "base", types: ["person"], q: "", filters: [], linked_to: []}, condition: {kind: "enters_set"},
  effect: {action: "create_task", title: "Review the new person", parameters: {}, cite_source: false},
  max_per_hour: 100};

export type TriggerVersion = {readonly definition: Json; readonly created_by: DefinitionsWho | "gil"};

export function triggerEntryJson(definition: Json, extra: object = {}): Json {
  return {definition, draft: null, active_version: null, latest_version: Number(definition.version), status: "inactive",
    paused_reason: null, activated_by: null, revision: 1, last_fired_at: null, ...extra};
}

export function firingJson(id: string, extra: object = {}): Json {
  return {id, trigger_id: "watch_new_people", version: 1, at: AT, object_id: null, link_id: null, outcome: "proposed",
    detail: "", proposal_id: null, ...extra};
}

export type AutomationState = {
  triggers: Json[];
  versions: Record<string, TriggerVersion[]>;
  firings: Record<string, Json[]>;
};

export type DefinitionsLog = {
  readonly gets: string[];
  readonly sent: {readonly method: string; readonly path: string; readonly body: unknown}[];
};

type AutomationOptions = {
  readonly state?: Partial<AutomationState>;
  readonly save?: (id: string, who: DefinitionsWho, body: Json, attempt: number) => Reply | undefined;
  readonly activate?: (id: string, who: DefinitionsWho, body: Json) => Reply | undefined;
  readonly stream?: () => Reply | Promise<Reply>;
};

const never = () => new Promise<Reply>(() => undefined);
const notFound = (detail: string): Reply => ({status: 404, json: {detail}});
const eligibility = (canApprove: boolean, reason: string | null): Reply => ({json: {can_approve: canApprove, reason}});

export function whoOf(request: Request): DefinitionsWho {
  const bearer = (request.headers().authorization ?? "").replace(/^Bearer\s+/i, "");
  const found = (Object.keys(definitionsTokens) as DefinitionsWho[]).find(who => definitionsTokens[who] === bearer);
  return found ?? "ana";
}

export function bodyOf(request: Request): unknown {
  const text = request.postData();
  if (text === null || text === "") return null;
  try { return JSON.parse(text) as unknown; } catch (cause) { if (cause instanceof SyntaxError) return text; throw cause; }
}

// Task 25 D-29 order: the author gets SELF; ana and vic (read-only Teams) get HIGHER; ben may approve.
export function authorEligibility(author: string, who: DefinitionsWho): Reply {
  if (author === who) return eligibility(false, SELF);
  if (who === "ana" || who === "vic") return eligibility(false, HIGHER);
  return eligibility(true, null);
}

export function commonReply(path: string, method: string, stream: () => Reply | Promise<Reply>):
  Reply | Promise<Reply> | undefined {
  if (method !== "GET") return undefined;
  if (path === "/api/presentation") return {json: presentation};
  if (path === "/api/changes") return {json: {entries: [], cursor: "c:9", more: false}};
  if (path === "/api/changes/stream") return stream();
  return undefined;
}

export function automationApi(options: AutomationOptions = {}): {
  readonly reply: (path: string, request: Request) => Reply | Promise<Reply>; readonly log: DefinitionsLog;
  readonly state: AutomationState;
} {
  const state: AutomationState = {triggers: [], versions: {}, firings: {}, ...options.state};
  const log: DefinitionsLog = {gets: [], sent: []};
  const stream = options.stream ?? never;
  let attempts = 0;
  const entryOf = (id: string) => state.triggers.find(item => (item.definition as Json).id === id);

  function save(id: string, who: DefinitionsWho, body: Json): Reply {
    attempts += 1;
    const refused = options.save?.(id, who, body, attempts);
    if (refused) return refused;
    const versions = state.versions[id] ??= [];
    const definition = {...(body.definition as Json), version: versions.length + 1};
    versions.push({definition, created_by: who});
    const found = entryOf(id);
    if (!found) state.triggers.push(triggerEntryJson(definition));
    else Object.assign(found, {latest_version: definition.version, revision: Number(found.revision) + 1,
      ...(found.active_version === null ? {definition} : {draft: definition})});
    return {status: 201, json: definition};
  }

  function activate(id: string, who: DefinitionsWho, body: Json): Reply {
    const answer = options.activate?.(id, who, body);
    if (answer) return answer;
    const found = entryOf(id);
    if (!found) return notFound("Trigger not found");
    const version = body.version === null ? Number(found.active_version) : Number(body.version);
    const author = state.versions[id]?.find(item => item.definition.version === version)?.created_by ?? "";
    if (author === who) return {status: 403, json: {detail: SELF}};
    if (who !== "ben") return {status: 403, json: {detail: HIGHER}};
    if (body.version === null) {
      Object.assign(found, {active_version: null, status: "inactive", activated_by: null});
    } else {
      const definition = state.versions[id]?.find(item => item.definition.version === version)?.definition;
      Object.assign(found, {active_version: version, status: "active", paused_reason: null, activated_by: who,
        ...(version === found.latest_version ? {draft: null, definition: definition ?? found.definition} : {})});
    }
    found.revision = Number(found.revision) + 1;
    return {json: found};
  }

  const reply = (path: string, request: Request): Reply | Promise<Reply> => {
    const method = request.method(), url = new URL(request.url()), who = whoOf(request);
    if (method === "GET") {
      if (path.startsWith("/api/")) log.gets.push(path + url.search);
    } else {
      log.sent.push({method, path, body: bodyOf(request)});
    }
    const common = commonReply(path, method, stream);
    if (common) return common;
    if (method === "GET" && path === "/api/workspace") {
      return {json: {meta: {title: "Ontograph", description: "", synthetic: true, version: 7}, tasks: []}};
    }
    if (method === "GET" && path === "/api/types") return {json: AUTOMATION_TYPES_JSON};
    if (method === "GET" && path === "/api/action-types") return {json: AUTOMATION_ACTION_TYPES_JSON};
    if (method === "GET" && path === "/api/triggers") return {json: state.triggers};
    const parts = path.split("/").slice(3).map(decodeURIComponent);
    if (!path.startsWith("/api/triggers/")) return undefined;
    const [id = "", family, version, action] = parts;
    if (method === "POST" && family === "versions" && version === undefined) return save(id, who, bodyOf(request) as Json);
    if (method === "POST" && family === "activation") return activate(id, who, bodyOf(request) as Json);
    if (method === "GET" && family === "versions" && action === "approval") {
      const author = state.versions[id]?.find(item => String(item.definition.version) === version)?.created_by;
      if (author === undefined) return who === "ben" ? notFound("Trigger version not found") : eligibility(false, HIGHER);
      return authorEligibility(author, who);
    }
    if (method === "GET" && family === "firings") {
      const limit = Number(url.searchParams.get("limit") ?? "50");
      return {json: (state.firings[id] ?? []).slice(0, limit)};
    }
    return undefined;
  };
  return {reply, log, state};
}

const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

// Waits for the change feed's head read, one second more (its restart reload) and a quiet second.
export async function settleDefinitions(log: DefinitionsLog): Promise<void> {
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

// One live change: the first stream read waits until emit() and then sends the entries; later reads never answer.
export function liveChanges(): {readonly stream: () => Promise<Reply>; readonly emit: (entries: readonly unknown[]) => void} {
  let release: (entries: readonly unknown[]) => void = () => undefined;
  const gate = new Promise<readonly unknown[]>(resolve => { release = resolve; });
  let streams = 0;
  return {
    stream: async () => {
      if (streams++ > 0) return never();
      const entries = await gate;
      const events = entries.map(entry => `event: change\ndata: ${JSON.stringify(entry)}\n\n`).join("");
      return {body: `${events}event: reconnect\ndata: {}\n\n`, contentType: "text/event-stream"};
    },
    emit: entries => release(entries),
  };
}

export function definitionsPath(path: string, who: DefinitionsWho = "ana"): string {
  return `${path}${path.includes("?") ? "&" : "?"}as=${who}`;
}

export async function definitionsLocation(page: Page): Promise<string> {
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

export function snapshot(view: string, title: string, route: string, focus: string | null,
  typeId: string | null = null): unknown {
  return {view, title, route, type_id: typeId, query: "", sort: null, order: null, page: 1, object_ids: [],
    focus_id: focus, selection_ids: [], graph: null};
}

export async function openAutomation(code: Bundle, path: string, who: DefinitionsWho = "ana",
  options: AutomationOptions = {}) {
  const api = automationApi(options);
  const opened = await openPage(code, api.reply, {path: definitionsPath(path, who), width: 1280, height: 800,
    colorScheme: "dark"});
  try {
    await browserExpect(opened.page.getByRole("heading", {level: 1, name: "Automation", exact: true}))
      .toBeVisible({timeout: 5000});
    await settleDefinitions(api.log);
  } catch (cause) {
    await opened.browser.close();
    throw cause;
  }
  return {...opened, log: api.log, state: api.state};
}

export function posts(log: DefinitionsLog, suffix: string): DefinitionsLog["sent"] {
  return log.sent.filter(item => item.method === "POST" && item.path.endsWith(suffix));
}

export async function expectGated(page: Page, scope: Locator, name: string, reason: string): Promise<void> {
  const button = scope.getByRole("button", {name, exact: true});
  await browserExpect(button).toHaveAttribute("aria-disabled", "true");
  await button.hover();
  await browserExpect(page.locator('[data-slot="tooltip-content"]')).toHaveText(reason);
  await button.click({force: true});
  await page.mouse.move(0, 0);
  await browserExpect(page.locator('[data-slot="tooltip-content"]')).toHaveCount(0);
}

import type {Page, Request} from "@playwright/test";
import {presentation} from "../entities/entitiesTestSupport";
import {proposalApi} from "../proposals/proposalsTestSupport";
import {localConfig, sessions} from "../shell/shellTestSupport";
import {sourcePath} from "../test/browserBuild";
import type {Reply} from "../test/browserBuild";

export type ScreenWho = "ana" | "ben" | "vic" | "cara";

export const screenTokens: Readonly<Record<ScreenWho, string>> = {
  ana: "synthetic-screens-token-ana-00000000001",
  ben: "synthetic-screens-token-ben-00000000002",
  vic: "synthetic-screens-token-vic-00000000003",
  cara: "synthetic-screens-token-cara-0000000004",
};

export const ANA_LABEL = "Intel unit Singapore APAC (T0003)";
export const HIGHER = "Only a higher Team or a global approver can approve this change";
export const SELF = "You proposed this change";

export const screenSessions: Readonly<Record<ScreenWho, unknown>> = {
  ana: sessions.ana,
  cara: sessions.cara,
  ben: {user: {staff_id: "ben", display_name: "Ben", is_admin: false},
    team: {id: "T0002", label: "Narcotics Singapore APAC (T0002)", function: "read_approve"}, ai_admin: false},
  vic: {user: {staff_id: "vic", display_name: "Vic", is_admin: false},
    team: {id: "T0004", label: "Financial crime Singapore APAC (T0004)", function: "read"}, ai_admin: false},
};

// One bundle for the three screens; the Node-side fixtures are inlined as JSON (contract §4.0).
export const screensEntry = `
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
  import {DashboardPage} from "${sourcePath("dashboard/DashboardPage.tsx")}";
  import {ReviewPage} from "${sourcePath("review/ReviewPage.tsx")}";
  import {SourcesPage} from "${sourcePath("sources/SourcesPage.tsx")}";
  import {SourceDetailPage} from "${sourcePath("sources/SourceDetailPage.tsx")}";
  import "${sourcePath("styles/app.css")}";
  const CONFIG = ${JSON.stringify(localConfig)};
  const TOKENS = ${JSON.stringify(screenTokens)};
  const SESSIONS = ${JSON.stringify(screenSessions)};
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
          <Route path="/" element={<DashboardPage />} />
          <Route path="/review" element={<ReviewPage />} />
          <Route path="/sources" element={<SourcesPage />} />
          <Route path="/sources/:evidenceId" element={<SourceDetailPage />} />
          <Route path="/entities" element={<h1>Entities stub</h1>} />
          <Route path="/graph" element={<h1>Graph stub</h1>} />
          <Route path="/schema" element={<h1>Schema stub</h1>} />
        </Routes>
        <Probe />
        <Toaster theme="dark" />
      </TooltipProvider></PresentationProvider></ViewContextProvider></ChangesProvider></NuqsAdapter></BrowserRouter>
    </SessionContext.Provider>;
  }
  createRoot(document.getElementById("root")).render(<StrictMode><Harness /></StrictMode>);`;

const count = (type_id: string, label: string, n: number) => ({type_id, label, count: n});

// Vessel is not in the entities presentation: its card falls back to the plain circle.
export const kpis: unknown = {
  types: [count("person", "Person", 12), count("organization", "Organization", 5), count("meeting", "Meeting", 0),
    count("phone", "Phone", 7), count("text", "Text", 3), count("vessel", "Vessel", 1)],
  links: 42,
  awaiting_my_approval: 2,
};

export function feedEntry(actor: string, value: object = {}): unknown {
  return {at: "2026-11-20T09:00:00Z", actor, cause: {kind: "dataset_revision", id: "R1"}, topics: ["records"], ...value};
}

type Item = {readonly kind: "proposal" | "type_change"; readonly id: string; readonly title: string;
  readonly proposer: {readonly staff_id: string; readonly team_label: string}; readonly created_at: string;
  readonly can_approve: boolean; readonly reason: string | null};
const item = (id: string, title: string, created: string, kind: Item["kind"] = "proposal",
  proposer: Item["proposer"] = {staff_id: "ana", team_label: ANA_LABEL}, canApprove = true,
  reason: string | null = null): Item =>
  ({kind, id, title, proposer, created_at: created, can_approve: canApprove, reason});

export const queueItems: Readonly<Record<"q1" | "q2" | "q3" | "q4" | "q5" | "qx", unknown>> = {
  q1: item("q1", "Tan Wei Ming uses +65 8777 8888", "2026-11-20T08:00:00+00:00"),
  q2: item("q2", "Use “Malaysian” for Nationality", "2026-11-19T08:00:00+00:00"),
  q3: item("q3", "Check the cited manifest", "2026-11-18T08:00:00+00:00"),
  q4: item("q4", "Change Shipment", "2026-11-17T08:00:00+00:00", "type_change",
    {staff_id: "gil", team_label: "Compliance Global Global (T0005)"}),
  q5: item("q5", "Follow up the call", "2026-11-16T08:00:00+00:00"),
  qx: item("qx", "Not yours to approve", "2026-11-15T08:00:00+00:00", "proposal",
    {staff_id: "ana", team_label: ANA_LABEL}, false, HIGHER),
};

const proposal = (id: string, title: string, action: string, value: object = {}) => ({id, title, action,
  status: "pending", proposed_by: "ana", proposed_at: "2026-11-20T08:00:00+00:00", target_id: "", other_id: "",
  evidence_ids: [], ...value});

export const reviewWorkspace: unknown = {
  meta: {title: "Ontograph", description: "", synthetic: true, version: 7},
  proposals: [
    proposal("q1", "Tan Wei Ming uses +65 8777 8888", "create_link", {target_id: "p01", other_id: "ph1",
      changes: {objects: [], links: [{id: "l-new", type_id: "uses", source_id: "p01", target_id: "ph1"}], retire: [],
        tasks: [], type_change: null},
      citation: {evidence_id: "JD-TEXT-t1", version: 1, sha256: "a".repeat(64), locator: "lines 1-1",
        quote: "seen using +65 8777 8888"},
      evidence_ids: ["JD-TEXT-t1"], source_date: "2026-11-01", proposer_team_id: "T0003"}),
    proposal("q2", "Use “Malaysian” for Nationality", "select_property_value", {target_id: "p01",
      property_change: {object_name: "Tan Wei Ming", previous: {present: true, value: "Singaporean"},
        assertion: {object_id: "p01", property_name: "nationality", value: "Malaysian", source_date: "2022-01-01",
          data_source_id: "seed-cnb-surveillance"}},
      property_selection: {reason: "CNB record is newer", assertion_id: "a-nat-3", expected_object_version: 3}}),
    proposal("q3", "Check the cited manifest", "create_task", {
      changes: {objects: [], links: [], retire: [], tasks: ["Check the cited manifest"], type_change: null},
      origin: {kind: "trigger", trigger_id: "flag_high_value", trigger_version: 2, firing_id: "f1",
        on_behalf_of: "reviewer-a"}}),
    proposal("q4", "Change Shipment", "change_type", {proposed_by: "gil",
      changes: {objects: [], links: [], retire: [], tasks: [], type_change: {subject: "object_type", type_kind: "object",
        type_id: "shipment", reason: "Track incoterms", from_version: 1, to_version: 2}}}),
    proposal("q5", "Follow up the call", "create_task", {
      changes: {objects: [], links: [], retire: [], tasks: ["Follow up the call"], type_change: null},
      origin: {kind: "assistant", conversation_id: "conversation-7", turn_id: "turn-9"}}),
    proposal("old-1", "Close the old lead", "create_task", {status: "approved"}),
  ],
  tasks: [
    {id: "t1", title: "Interview the harbour master", assigned_to: "ana", status: "open"},
    {id: "t2", title: "Pull the phone records", assigned_to: "ben", status: "done"},
  ],
  notes: [
    {id: "n1", body: "First sighting at Jurong.", author: "ana", created_at: "2026-11-19T10:00:00Z"},
    {id: "n2", body: "Second sighting.", author: "ben", created_at: "2026-11-20T10:00:00Z"},
  ],
  audit: [
    {id: "a1", actor: "ana", operation: "proposal.created", target_id: "q1", created_at: "2026-11-20T08:00:00Z"},
    {id: "a2", actor: "ben", operation: "note.created", target_id: "n2", created_at: "2026-11-20T10:00:00Z"},
    {id: "a3", actor: "ben", operation: "proposal.approved", target_id: "old-1", created_at: "2026-11-20T11:00:00Z"},
  ],
  evidence: [{id: "JD-TEXT-t1", title: "Surveillance log 12", kind: "text", occurred_at: "2025-06-10T08:30:00Z",
    locator: "lines 1-1", version: 1}],
  ontology: {
    objects: [{id: "p01", type_id: "person", name: "Tan Wei Ming"}, {id: "ph1", type_id: "phone", name: "+65 8777 8888"},
      {id: "p02", type_id: "person", name: "Lim Ah Kow"}],
    links: [], assertions: [], object_types: [], link_types: [],
  },
  runs: [], hypotheses: [], merges: [],
};

const two = (n: number) => String(n).padStart(2, "0");

export function sourceItems(n: number): unknown[] {
  return Array.from({length: n}, (_, index) => ({id: `S${two(index + 1)}`, title: `S${two(index + 1)} field report`,
    kind: "text", occurred_at: `2026-10-${two(Math.max(1, 30 - index))}T08:00:00.000Z`, source_label: "SPF"}));
}

export const SURVEILLANCE = "Tan Wei Ming was seen using +65 8777 8888 at the Geylang stash house.";

export const sourceDocument: unknown = {id: "JD-TEXT-t1", title: "Surveillance log 12", kind: "text",
  content: SURVEILLANCE, occurred_at: "2025-06-10T08:30:00Z", locator: "lines 1-1", version: 1,
  sha256: "a".repeat(64), file_sha256: "b".repeat(64), entity_ids: ["p01", "ph1"],
  data_source_id: "seed-cnb-surveillance", source_label: "CNB Surveillance"};

export const seedExportDocument: unknown = {id: "JD-SNAPSHOT", title: "Synthetic seed export: seed-cloud.sql",
  kind: "text", content: "-- the synthetic seed export", occurred_at: "", locator: "lines 1-end", version: 1,
  sha256: "c".repeat(64), file_sha256: "d".repeat(64), entity_ids: [], data_source_id: "seed-ontograph-seed",
  source_label: "Ontograph seed"};

export type ScreensLog = {readonly paths: string[]; readonly queues: string[];
  readonly reviews: {id: string; body: unknown}[]; readonly notes: unknown[]; readonly sources: string[];
  readonly befores: string[]; readonly heads: string[]; readonly streams: string[]};

type ScreensOptions = {
  readonly kpis?: () => Reply;
  readonly history?: (before: string) => Reply;
  readonly head?: () => Reply | Promise<Reply>;
  readonly stream?: () => Reply | Promise<Reply>;
  readonly queue?: (tab: string, offset: number, limit: number) => Reply;
  readonly workspace?: () => Reply;
  readonly review?: (id: string, body: unknown) => Reply;
  readonly note?: (body: unknown) => Reply;
  readonly sources?: (params: URLSearchParams) => Reply;
  readonly source?: (id: string) => Reply;
  readonly download?: (id: string) => Reply;
  readonly brief?: () => Reply;
};

const queued = (ids: readonly (keyof typeof queueItems)[]) => ids.map(id => queueItems[id]);

function defaultQueue(tab: string): Reply {
  const items = tab === "all" ? queued(["q1", "q2", "q3", "q4", "q5"]) : tab === "mine" ? queued(["q1", "q2"])
    : queued(["q1"]);
  return {json: {tab, items, next_offset: null}};
}

function defaultSources(params: URLSearchParams): Reply {
  const page = Number(params.get("page") ?? "1"), perPage = Number(params.get("per_page") ?? "25");
  const items = sourceItems(30).slice((page - 1) * perPage, page * perPage);
  return {json: {items, total: 30, page, per_page: perPage}};
}

function defaultSource(id: string): Reply {
  if (id === "JD-TEXT-t1") return {json: sourceDocument};
  if (id === "JD-SNAPSHOT") return {json: seedExportDocument};
  return {status: 404, json: {detail: "Evidence not found"}};
}

const workspaceProposals = () => (reviewWorkspace as {proposals: {id: string}[]}).proposals;
const never = () => new Promise<Reply>(() => undefined);

export function screensApi(options: ScreensOptions = {}): {
  readonly reply: (path: string, request: Request) => Reply | Promise<Reply> | undefined; readonly log: ScreensLog;
} {
  const log: ScreensLog = {paths: [], queues: [], reviews: [], notes: [], sources: [], befores: [], heads: [],
    streams: []};
  const proposals = proposalApi();
  const reply = (path: string, request: Request): Reply | Promise<Reply> | undefined => {
    const method = request.method(), url = new URL(request.url()), search = url.search.replace(/^\?/, "");
    if (path.startsWith("/api/")) log.paths.push(path + url.search);
    if (method === "GET" && path === "/api/presentation") return {json: presentation};
    if (method === "GET" && path === "/api/dashboard/kpis") return options.kpis?.() ?? {json: kpis};
    if (method === "GET" && path === "/api/brief") {
      return options.brief?.() ?? {body: "# Ontograph brief\n\nSynthetic data only.\n", contentType: "text/markdown"};
    }
    if (method === "GET" && path === "/api/changes") {
      const before = url.searchParams.get("before");
      if (before !== null) {
        log.befores.push(`${before}:${url.searchParams.get("limit") ?? ""}`);
        return options.history?.(before) ?? {json: {entries: [], older: null}};
      }
      log.heads.push(search);
      return options.head?.() ?? {json: {entries: [], cursor: "c:9", more: false}};
    }
    if (method === "GET" && path === "/api/changes/stream") {
      log.streams.push(search);
      return options.stream?.() ?? never();
    }
    if (method === "GET" && path === "/api/review/queue") {
      log.queues.push(search);
      const tab = url.searchParams.get("tab") ?? "";
      const offset = Number(url.searchParams.get("offset") ?? "0"), limit = Number(url.searchParams.get("limit") ?? "50");
      return options.queue?.(tab, offset, limit) ?? defaultQueue(tab);
    }
    if (method === "GET" && path === "/api/workspace") return options.workspace?.() ?? {json: reviewWorkspace};
    const decision = /^\/api\/proposals\/([^/]+)\/review$/.exec(path);
    if (method === "POST" && decision?.[1]) {
      const id = decodeURIComponent(decision[1]), body = request.postDataJSON() as {decision?: string};
      log.reviews.push({id, body});
      if (options.review) return options.review(id, body);
      const found = workspaceProposals().find(item => item.id === id);
      return found ? {json: {...found, status: body.decision}} : {status: 404, json: {detail: "Proposal not found"}};
    }
    if (method === "POST" && path === "/api/notes") {
      const body = request.postDataJSON() as {body?: string};
      log.notes.push(body);
      return options.note?.(body) ?? {json: {id: "n3", body: body.body, author: "ana", created_at: "2026-11-21T10:00:00Z"}};
    }
    if (method === "GET" && path === "/api/sources") {
      log.sources.push(search);
      return options.sources?.(url.searchParams) ?? defaultSources(url.searchParams);
    }
    const source = /^\/api\/sources\/([^/]+)$/.exec(path);
    if (method === "GET" && source?.[1]) {
      const id = decodeURIComponent(source[1]);
      return options.source?.(id) ?? defaultSource(id);
    }
    const download = /^\/api\/evidence\/([^/]+)\/download$/.exec(path);
    if (method === "GET" && download?.[1]) {
      return options.download?.(decodeURIComponent(download[1]))
        ?? {body: SURVEILLANCE, contentType: "application/octet-stream"};
    }
    return proposals.reply(path, request);
  };
  return {reply, log};
}

const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

// D-30: every Review mount reloads once ~500 ms after the first head read, so tests wait for that before acting.
export async function settleReview(log: ScreensLog): Promise<number> {
  const started = Date.now();
  let headAt = 0, lastQueues = log.queues.length, lastPaths = log.paths.length, quietSince = Date.now();
  for (;;) {
    const now = Date.now();
    if (log.heads.length > 0 && headAt === 0) headAt = now;
    if (log.queues.length !== lastQueues || log.paths.length !== lastPaths) {
      lastQueues = log.queues.length;
      lastPaths = log.paths.length;
      quietSince = now;
    }
    if (headAt > 0 && now - headAt >= 1000 && now - quietSince >= 1000) return log.queues.length;
    if (now - started > 8000) throw new Error("The review screen did not settle within 8 s");
    await sleep(100);
  }
}

export async function screenLocation(page: Page): Promise<string> {
  return await page.locator("#location-probe").textContent() ?? "";
}

export async function screenView(page: Page): Promise<unknown> {
  const started = Date.now();
  for (;;) {
    const view = JSON.parse(await page.locator("#view-probe").textContent() ?? "null") as unknown;
    if (view !== null) return view;
    if (Date.now() - started > 5000) return null;
    await sleep(100);
  }
}

export function screenPath(path: string, who: ScreenWho = "ana"): string {
  return `${path}${path.includes("?") ? "&" : "?"}as=${who}`;
}

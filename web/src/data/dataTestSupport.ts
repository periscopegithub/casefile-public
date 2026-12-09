import {expect as browserExpect, type Page, type Request} from "@playwright/test";
import {HIGHER, SELF, screenSessions} from "../dashboard/screensTestSupport";
import {presentation} from "../entities/entitiesTestSupport";
import {openPage, origin, sourcePath} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";

// Contract D-30: this harness imports no web/src/data production module; its fixtures are plain JSON.
export type DataWho = "ana" | "ben" | "vic";

export const dataTokens: Readonly<Record<DataWho, string>> = {
  ana: "synthetic-data-token-ana-000000000000001",
  ben: "synthetic-data-token-ben-000000000000002",
  vic: "synthetic-data-token-vic-000000000000003",
};

export const TEAM_OF: Readonly<Record<DataWho, string>> = {ana: "T0003", ben: "T0002", vic: "T0004"};
export const TEAM_CANNOT_APPROVE = "Your Team can't approve changes";
export {HIGHER, SELF};

const CONFIG = {auth_mode: "development", supabase_url: "", supabase_publishable_key: "", ai_available: false,
  deployment_profile: "local", connection_console_url: null, release_id: null};
const SESSIONS = {ana: screenSessions.ana, ben: screenSessions.ben, vic: screenSessions.vic};

export const dataEntry = `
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
  import {DataPage} from "${sourcePath("data/DataPage.tsx")}";
  import "${sourcePath("styles/app.css")}";
  const CONFIG = ${JSON.stringify(CONFIG)};
  const TOKENS = ${JSON.stringify(dataTokens)};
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
          <Route path="/data" element={<DataPage />} />
          <Route path="/graph" element={<h1>Graph stub</h1>} />
          <Route path="/insights" element={<h1>Insights stub</h1>} />
        </Routes>
        <Probe />
        <Toaster theme="dark" />
      </TooltipProvider></PresentationProvider></ViewContextProvider></ChangesProvider></NuqsAdapter></BrowserRouter>
    </SessionContext.Provider>;
  }
  createRoot(document.getElementById("root")).render(<StrictMode><Harness /></StrictMode>);`;

const AT = "2026-11-24T08:00:00+00:00";
const SHA_A = "a".repeat(64);
const SHA_B = "b".repeat(64);
export const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const requestId = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;

const property = (name: string, label: string, nullable: boolean, deprecated = false) =>
  ({name, label, kind: "text", nullable, deprecated});

// The same content as the unit fixture pipelineTypesFixture (contract §4.0), as GET /api/types sends it.
export const TYPES_JSON: unknown = {
  object_types: [
    {id: "person", label: "Person", status: "active", kind: "object", definition: {id: "person", version: 1,
      label: "Person", properties: [property("name", "Name", false), property("nationality", "Nationality", true),
        property("legacy_code", "Legacy code", true, true)]}},
    {id: "old_person", label: "Old person", status: "deprecated", kind: "object", definition: {id: "old_person",
      version: 1, label: "Old person", properties: [property("name", "Name", false)]}},
  ],
  link_types: [
    {id: "employed_by", label: "Employed by", status: "active", kind: "link", definition: {id: "employed_by",
      version: 1, label: "Employed by", directional: true, allowed_pairs: [{source: "person", target: "organization"}],
      properties: [{name: "since", label: "Since", kind: "date", nullable: true, deprecated: false},
        property("legacy_ref", "Legacy reference", true, true)]}},
  ],
  value_types: [],
  interfaces: [],
};

export const JOIN_REFERENCE_JSON: unknown = {
  manifest: {dataset_id: "banks", revision_id: "banks-r1", source_sha256: "d".repeat(64), mapping_version: 1,
    pipeline_id: null, pipeline_version: null, engine_version: null, output_sha256: null,
    snapshot_sha256: "f".repeat(64)},
  dataset_name: "Institutions", revision_number: 1, row_count: 2, fields: ["$display_name", "country"],
  newer_revision_id: null,
};

export const SEED_COUNTS: Readonly<Record<string, number>> = {objects: 165, links: 200, assertions: 1244, values: 407,
  link_types: 17, text_artifacts: 25, source_rows: 789, evidence_artifacts: 815, accounted_fields: 3120, sources: 15};

// Task 17 §2.6.2 warnings 1, 2, 3, 4 and 6 (the fifth names a record type this file does not repeat, D-23).
export const SEED_WARNINGS: readonly string[] = [
  "Synthetic seed export of old Ontograph. Allegations and risk labels are not reviewed findings.",
  "Original reports and PDFs are absent. Text artifacts contain only the 25 exported Text contents.",
  "Every value keeps its data source: one of 7 agencies, one of 7 text categories, or Ontograph seed for the export's own columns.",
  "Teams read seeded values only through the data sources an admin grants them.",
  "Realistic names and locations may collide with real people. Review before any public demonstration.",
];

type Json = Record<string, unknown>;

export function datasetJson(overrides: object = {}): Json {
  return {id: "d-1", name: "People v1", kind: "object", type_id: "person", type_version: 1, request_id: requestId(1),
    created_by: "ana", created_at: AT, ...overrides};
}

const PEOPLE = [
  {source_id: "001", display_name: "Mira Tan", nationality: "SG", metadata: null},
  {source_id: "002", display_name: "Jonas Lee", nationality: "TW", metadata: null},
  {source_id: "003", display_name: "Asha Raman", nationality: "MY", metadata: null},
];

type NodeBuffer = {readonly from: (text: string) => unknown; readonly alloc: (size: number, fill: number) => unknown};
const nodeBuffer = (globalThis as unknown as {readonly Buffer: NodeBuffer}).Buffer;

export function peopleJson(): unknown {
  return nodeBuffer.from(JSON.stringify(PEOPLE));
}

export function bytes(text: string): unknown {
  return nodeBuffer.from(text);
}

export function filler(size: number): unknown {
  return nodeBuffer.alloc(size, 0x20);
}

const sampleRows = (rows: readonly Json[]) =>
  rows.slice(0, 5).map((values, index) => ({number: index + 1, locator: `row ${index + 1}`, values}));

export function uploadJson(overrides: object = {}): Json {
  return {id: "u-1", dataset_id: "d-1", filename: "people-v1.json", format: "json", source_sha256: SHA_A,
    size_bytes: 200, row_count: PEOPLE.length, fields: ["source_id", "display_name", "nationality", "metadata"],
    sample_rows: sampleRows(PEOPLE), created_by: "ana", created_at: AT, data_source_id: "T0003", ...overrides};
}

export function mappingJson(overrides: object = {}): Json {
  return {source_id_field: "source_id", display_name_field: "display_name", properties: {nationality: "nationality"},
    ignored_fields: ["metadata"], source: null, target: null, dataset_id: "d-1", version: 1, request_id: requestId(2),
    created_by: "ana", created_at: AT, ...overrides};
}

export function revisionJson(overrides: object = {}): Json {
  return {reference_manifest: null, pipeline: null, engine_version: null, output_sha256: null, pipeline_run: null,
    transformed_sample_rows: [], id: "r-1", dataset_id: "d-1", job_id: "j-1", number: 1, upload_id: "u-1",
    mapping_version: 1, expected_version: 7, request_id: requestId(3), status: "ready", source_sha256: SHA_A,
    preview_digest: SHA_B, counts: {new: 1},
    changes: [{source_id: "001", record_id: null, status: "new", fields: [{field: "nationality", before_present: false,
      before: null, after_present: true, after: "SG"}]}],
    errors: [], created_by: "ana", created_at: AT, reviewed_by: null, reviewed_at: null, decision_request_id: null,
    applied_version: null, quality_policy_version: null, quality_report: null, acknowledged_warning_ids: [],
    type_version: 1, ...overrides};
}

export function readyRevision(overrides: object = {}): Json {
  return revisionJson(overrides);
}

export function pipelineJson(overrides: object = {}): Json {
  return {id: "p-1", name: "People cleanup", request_id: requestId(4), created_by: "ana", created_at: AT, ...overrides};
}

export function pipelineVersionJson(overrides: object = {}): Json {
  return {pipeline_id: "p-1", version: 1, engine_version: "1", request_id: requestId(5), created_by: "ana",
    created_at: AT, steps: [{op: "trim", field: "first_name", output: "first_clean"}], ...overrides};
}

export function policyJson(overrides: object = {}): Json {
  return {dataset_id: "d-1", version: 1, name: "Required names", request_id: requestId(6), created_by: "ana",
    created_at: AT, checks: [{id: "c-1", name: "Name required", kind: "required", severity: "blocking",
      property_name: "name"}], ...overrides};
}

export function batchJson(overrides: object = {}): Json {
  return {id: "b-1", status: "ready", source_sha256: SHA_A, mapping_version: "ontograph-seed-v1", expected_version: 7,
    counts: {...SEED_COUNTS},
    mappings: [{table: "Person", object_type: "person", columns: ["id", "name", "nationality"]},
      {table: "Edge", object_type: null, columns: ["source", "target", "type"]}],
    warnings: [...SEED_WARNINGS], errors: [], changes: [], created_at: AT, reviewed_by: null, reviewed_at: null,
    created_by: "ben", ...overrides};
}

export function seedBatch(createdBy: string, overrides: object = {}): Json {
  return batchJson({created_by: createdBy, ...overrides});
}

export type DataState = {
  datasets: unknown[]; uploads: Record<string, unknown[]>; mappings: Record<string, unknown[]>;
  revisions: Record<string, unknown[]>; pipelines: unknown[]; versions: Record<string, unknown[]>;
  policies: Record<string, unknown[]>; active: Record<string, number | null>; batches: unknown[]; graphEmpty: boolean;
  version: number;
};

export type DataLog = {
  readonly gets: string[];
  readonly sent: {readonly method: string; readonly path: string; readonly search: string; readonly contentType: string;
    readonly body: unknown}[];
};

type DataOptions = {
  readonly state?: Partial<DataState>;
  readonly approval?: (path: string, who: DataWho) => Reply | undefined;
  readonly decide?: (path: string, who: DataWho, body: unknown) => Reply | undefined;
  readonly upload?: (path: string, who: DataWho) => Reply | undefined;
  readonly listed?: (batchId: string) => boolean;
};

const never = () => new Promise<Reply>(() => undefined);
const notFound = (detail: string): Reply => ({status: 404, json: {detail}});
const eligibility = (canApprove: boolean, reason: string | null): Reply =>
  ({json: {can_approve: canApprove, reason}});

function whoOf(request: Request): DataWho {
  const bearer = (request.headers().authorization ?? "").replace(/^Bearer\s+/i, "");
  const found = (Object.keys(dataTokens) as DataWho[]).find(who => dataTokens[who] === bearer);
  return found ?? "ana";
}

function bodyOf(request: Request): unknown {
  const text = request.postData();
  if (text === null || text === "") return null;
  try { return JSON.parse(text) as unknown; } catch (cause) { if (cause instanceof SyntaxError) return text; throw cause; }
}

const withoutRequestId = (body: Json): Json => Object.fromEntries(Object.entries(body).filter(([key]) => key !== "request_id"));
const byNumberDesc = (items: Json[], key: string) => [...items].sort((a, b) => Number(b[key]) - Number(a[key]));

export function dataApi(options: DataOptions = {}): {
  readonly reply: (path: string, request: Request) => Reply | Promise<Reply>; readonly log: DataLog;
  readonly state: DataState;
} {
  const state: DataState = {datasets: [], uploads: {}, mappings: {}, revisions: {}, pipelines: [], versions: {},
    policies: {}, active: {}, batches: [], graphEmpty: false, version: 7, ...options.state};
  const log: DataLog = {gets: [], sent: []};
  const pending = new Set<string>();
  let serial = 0;
  const next = () => { serial += 1; return serial; };
  const listed = options.listed ?? (() => true);
  const list = <T>(map: Record<string, T[]>, key: string): T[] => { map[key] ??= []; return map[key]; };
  const datasets = () => state.datasets as Json[];
  const revisionsOf = (id: string) => list(state.revisions, id) as Json[];

  function itemEligibility(creator: unknown, who: DataWho): Reply {
    if (creator === who) return eligibility(false, SELF);
    if (who === "ana" || who === "vic") return eligibility(false, HIGHER);
    return eligibility(true, null);
  }

  function batchEligibility(creator: unknown, who: DataWho): Reply {
    if (who === "ana" || who === "vic") return eligibility(false, HIGHER);
    if (creator === who) return eligibility(false, SELF);
    return eligibility(true, null);
  }

  function readyNow(datasetId: string): void {
    for (const revision of revisionsOf(datasetId)) {
      if (!pending.has(String(revision.id))) continue;
      pending.delete(String(revision.id));
      const upload = (list(state.uploads, datasetId) as Json[]).find(item => item.id === revision.upload_id);
      const mapping = (list(state.mappings, datasetId) as Json[]).find(item => item.version === revision.mapping_version);
      const rows = (upload?.sample_rows as {values: Json}[] | undefined) ?? [];
      const sourceField = String(mapping?.source_id_field ?? "source_id");
      const properties = (mapping?.properties as Record<string, string> | undefined) ?? {};
      Object.assign(revision, {status: "ready", preview_digest: SHA_B, counts: {new: rows.length},
        changes: rows.map(row => ({source_id: String(row.values[sourceField] ?? ""), record_id: null, status: "new",
          fields: Object.entries(properties).map(([field, target]) => ({field: target, before_present: false,
            before: null, after_present: true, after: row.values[field] ?? null}))}))});
    }
  }

  function operations(): unknown[] {
    return datasets().map(dataset => {
      const id = String(dataset.id), revisions = byNumberDesc(revisionsOf(id), "number");
      return {dataset, latest_published: revisions.find(item => item.status === "approved") ?? null,
        latest_run: revisions[0] ?? null, active_quality_version: state.active[id] ?? null, upstream: null,
        downstream: [], summary_consumers: []};
    });
  }

  function datasetRoute(method: string, parts: readonly string[], who: DataWho, request: Request, body: unknown,
    path: string): Reply | undefined {
    const [, id = "", family, item, action] = parts;
    const dataset = datasets().find(entry => entry.id === id);
    if (!dataset) return notFound("Dataset not found");
    if (family === "uploads") {
      if (method === "GET" && item === undefined) return {json: [...list(state.uploads, id)].reverse()};
      if (method === "GET" && action === "source") {
        return (list(state.uploads, id) as Json[]).some(entry => entry.id === item)
          ? {body: "source_id,name\n001,Mira Tan\n", contentType: "text/csv"} : notFound("Upload not found");
      }
      if (method === "POST" && item === undefined) {
        const refused = options.upload?.(path, who);
        if (refused) return refused;
        const rows = Array.isArray(body) ? body as Json[] : [];
        const filename = new URL(request.url()).searchParams.get("filename") ?? "";
        const upload = uploadJson({id: `u-${next()}`, dataset_id: id, filename,
          format: filename.toLowerCase().endsWith(".csv") ? "csv" : "json", size_bytes: request.postData()?.length ?? 0,
          row_count: rows.length, fields: Object.keys(rows[0] ?? {}), sample_rows: sampleRows(rows), created_by: who,
          data_source_id: TEAM_OF[who]});
        list(state.uploads, id).push(upload);
        return {status: 201, json: upload};
      }
    }
    if (family === "mappings") {
      const mappings = list(state.mappings, id) as Json[];
      if (method === "GET") return {json: mappings};
      if (method === "POST") {
        const saved = {...(body as Json), dataset_id: id, version: mappings.length + 1, created_by: who, created_at: AT};
        mappings.push(saved);
        return {status: 201, json: saved};
      }
    }
    if (family === "previews" && method === "POST") {
      const input = body as Json, revisions = revisionsOf(id), number = revisions.length + 1;
      const revision = revisionJson({id: `r-${next()}`, dataset_id: id, number, upload_id: input.upload_id,
        mapping_version: input.mapping_version, expected_version: input.expected_version, request_id: input.request_id,
        pipeline: input.pipeline ?? null, status: "queued", counts: {}, changes: [], errors: [], preview_digest: "",
        created_by: who});
      revisions.push(revision);
      pending.add(String(revision.id));
      return {status: 202, json: revision};
    }
    if (family === "revisions") {
      if (method === "GET" && item === undefined) { readyNow(id); return {json: byNumberDesc(revisionsOf(id), "number")}; }
      const revision = revisionsOf(id).find(entry => entry.id === item);
      if (!revision) return notFound("Revision not found");
      if (method === "GET" && action === undefined) return {json: revision};
      if (method === "GET" && action === "approval") {
        return options.approval?.(path, who) ?? itemEligibility(revision.created_by, who);
      }
      if (method === "POST" && (action === "approve" || action === "reject")) {
        const answer = options.decide?.(path, who, body);
        if (answer) return answer;
        if (action === "approve") state.version += 1;
        Object.assign(revision, {status: action === "approve" ? "approved" : "rejected", reviewed_by: who,
          reviewed_at: AT, decision_request_id: (body as Json | null)?.request_id ?? null,
          applied_version: action === "approve" ? state.version : null});
        return {json: revision};
      }
      if (method === "POST" && action === "cancel") {
        Object.assign(revision, {status: "cancelled"});
        return {json: revision};
      }
    }
    if (family === "quality-policies") {
      const policies = list(state.policies, id) as Json[];
      if (method === "GET" && item === undefined) return {json: byNumberDesc(policies, "version")};
      if (method === "POST" && item === undefined) {
        const saved = {...(body as Json), dataset_id: id, version: policies.length + 1, created_by: who, created_at: AT};
        policies.push(saved);
        return {status: 201, json: saved};
      }
      const policy = policies.find(entry => String(entry.version) === item);
      if (!policy) return notFound("Quality policy version not found");
      if (method === "GET" && action === "approval") {
        return options.approval?.(path, who) ?? itemEligibility(policy.created_by, who);
      }
      if (method === "POST" && action === "activate") {
        const answer = options.decide?.(path, who, body);
        if (answer) return answer;
        state.active[id] = Number(policy.version);
        return {json: {active_version: state.active[id]}};
      }
    }
    if (family === "quality-policy" && method === "GET") return {json: {active_version: state.active[id] ?? null}};
    return undefined;
  }

  function pipelineRoute(method: string, parts: readonly string[], who: DataWho, body: unknown): Reply | undefined {
    const [, id, family] = parts;
    const pipelines = state.pipelines as Json[];
    if (id === undefined) {
      if (method === "GET") return {json: pipelines};
      if (method === "POST") {
        const created = {...(body as Json), id: `p-${pipelines.length + 1}`, created_by: who, created_at: AT};
        pipelines.push(created);
        return {status: 201, json: created};
      }
      return undefined;
    }
    if (family !== "versions") return undefined;
    if (!pipelines.some(entry => entry.id === id)) return notFound("Pipeline not found");
    const versions = list(state.versions, id) as Json[];
    if (method === "GET") return {json: byNumberDesc(versions, "version")};
    if (method === "POST") {
      const input = body as Json, steps = (input.steps as Json[] | undefined) ?? [];
      const saved = {...input, pipeline_id: id, version: versions.length + 1,
        engine_version: steps.some(step => step.op === "join") ? "2" : "1", created_by: who, created_at: AT};
      versions.push(saved);
      return {status: 201, json: saved};
    }
    return undefined;
  }

  function importRoute(method: string, parts: readonly string[], who: DataWho, body: unknown, path: string)
    : Reply | undefined {
    const [, id, action] = parts;
    const batches = state.batches as Json[];
    if (method === "GET" && id === undefined) return {json: batches.filter(batch => listed(String(batch.id)))};
    if (method === "GET" && id === "state") {
      return {json: {graph_empty: state.graphEmpty, can_preview: who === "ben",
        reason: who === "ben" ? null : TEAM_CANNOT_APPROVE}};
    }
    if (method === "POST" && id === "preview") {
      if (who !== "ben") return {status: 403, json: {detail: TEAM_CANNOT_APPROVE}};
      if (!state.graphEmpty) return {status: 409, json: {detail: "Import needs an empty graph"}};
      const batch = seedBatch("ben", {id: `b-${batches.length + 1}`, expected_version: state.version});
      batches.push(batch);
      return {json: batch};
    }
    const batch = batches.find(entry => entry.id === id);
    if (!batch) return notFound("Import batch not found");
    if (method === "GET" && action === "approval") {
      return options.approval?.(path, who) ?? batchEligibility(batch.created_by, who);
    }
    if (method === "GET" && action === "source") return {body: "-- seed\n", contentType: "application/sql"};
    if (method === "GET" && action === "canonical") return {body: "[]", contentType: "application/json"};
    if (method === "POST" && (action === "approve" || action === "rollback")) {
      const answer = options.decide?.(path, who, body);
      if (answer) return answer;
      state.version += 1;
      state.graphEmpty = action === "rollback";
      Object.assign(batch, {status: action === "approve" ? "approved" : "rolled_back", reviewed_by: who,
        reviewed_at: AT});
      return {json: batch};
    }
    return undefined;
  }

  const reply = (path: string, request: Request): Reply | Promise<Reply> => {
    const method = request.method(), url = new URL(request.url()), who = whoOf(request);
    if (method === "GET") {
      if (path.startsWith("/api/")) log.gets.push(path + url.search);
    } else {
      log.sent.push({method, path, search: url.search, contentType: request.headers()["content-type"] ?? "",
        body: bodyOf(request)});
    }
    if (!path.startsWith("/api/")) return undefined;
    const body = method === "GET" ? null : bodyOf(request);
    const parts = path.slice(5).split("/").map(decodeURIComponent);
    if (method === "GET" && path === "/api/presentation") return {json: presentation};
    if (method === "GET" && path === "/api/changes") return {json: {entries: [], cursor: "c:9", more: false}};
    if (method === "GET" && path === "/api/changes/stream") return never();
    if (method === "GET" && path === "/api/workspace") {
      return {json: {meta: {title: "Ontograph", description: "", synthetic: true, version: state.version}, tasks: []}};
    }
    if (method === "GET" && path === "/api/types") return {json: TYPES_JSON};
    if (method === "GET" && path === "/api/operations") return {json: operations()};
    if (method === "GET" && path === "/api/join-references") return {json: [JOIN_REFERENCE_JSON]};
    if (method === "GET" && parts[0] === "join-references" && parts.length === 3) {
      const manifest = (JOIN_REFERENCE_JSON as {manifest: Json}).manifest;
      return parts[1] === manifest.dataset_id && parts[2] === manifest.revision_id ? {json: JOIN_REFERENCE_JSON}
        : notFound("Reference not found");
    }
    if (parts[0] === "datasets") {
      if (parts.length === 1) {
        if (method === "GET") return {json: datasets()};
        if (method === "POST") {
          const created = {...withoutRequestId(body as Json), request_id: (body as Json).request_id,
            id: `d-${datasets().length + 1}`, created_by: who, created_at: AT};
          state.datasets.push(created);
          return {status: 201, json: created};
        }
      }
      return datasetRoute(method, parts, who, request, body, path);
    }
    if (parts[0] === "pipelines") return pipelineRoute(method, parts, who, body);
    if (parts[0] === "imports") return importRoute(method, parts, who, body, path);
    return undefined;
  };
  return {reply, log, state};
}

const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

// Waits for the first workspace read, one second more (useCurrentVersion's restart reload) and a quiet second.
export async function settleData(log: DataLog): Promise<void> {
  const started = Date.now();
  let versionAt = 0, gets = log.gets.length, sent = log.sent.length, quietSince = Date.now();
  for (;;) {
    const now = Date.now();
    if (versionAt === 0 && log.gets.some(path => path.startsWith("/api/workspace"))) versionAt = now;
    if (log.gets.length !== gets || log.sent.length !== sent) {
      gets = log.gets.length;
      sent = log.sent.length;
      quietSince = now;
    }
    if (versionAt > 0 && now - versionAt >= 1000 && now - quietSince >= 1000) return;
    if (now - started > 8000) throw new Error("The data screen did not settle within 8 s");
    await sleep(100);
  }
}

export async function dataLocation(page: Page): Promise<string> {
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

export function dataPath(path: string, who: DataWho = "ana"): string {
  return `${path}${path.includes("?") ? "&" : "?"}as=${who}`;
}

export async function openData(code: Bundle, path: string, who: DataWho = "ana", options: DataOptions = {}) {
  const api = dataApi(options);
  const opened = await openPage(code, api.reply, {path: dataPath(path, who), width: 1280, height: 800,
    colorScheme: "dark"});
  try {
    await browserExpect(opened.page.getByRole("tab", {name: "Datasets", exact: true})).toBeVisible({timeout: 5000});
    await settleData(api.log);
  } catch (cause) {
    await opened.browser.close();
    throw cause;
  }
  return {...opened, log: api.log, state: api.state};
}

export async function reopen(page: Page, path: string, who: DataWho, log: DataLog): Promise<void> {
  const before = log.gets.filter(item => item.startsWith("/api/workspace")).length;
  await page.goto(`${origin}${dataPath(path, who)}`);
  await browserExpect(page.getByRole("tab", {name: "Datasets", exact: true})).toBeVisible({timeout: 5000});
  await browserExpect.poll(() => log.gets.filter(item => item.startsWith("/api/workspace")).length).toBeGreaterThan(before);
  await settleData(log);
}

export function dataView(route: string, title: string, focus: string | null): unknown {
  return {view: "data", title, route, type_id: null, query: "", sort: null, order: null, page: 1, object_ids: [],
    focus_id: focus, selection_ids: [], graph: null};
}

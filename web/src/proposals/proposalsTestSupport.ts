import type {Page, Request} from "@playwright/test";
import {presentation} from "../entities/entitiesTestSupport";
import {localConfig, sessions, tokens} from "../shell/shellTestSupport";
import {sourcePath} from "../test/browserBuild";
import type {Reply, Sent} from "../test/browserBuild";

// The harness entry imports browser modules only; the Node-side fixtures are inlined as JSON (contract §4.0).
export const proposalsEntry = `
  import {StrictMode, useMemo, useState} from "react";
  import {createRoot} from "react-dom/client";
  import {BrowserRouter, Route, Routes, useLocation, useSearchParams} from "react-router";
  import {NuqsAdapter} from "nuqs/adapters/react-router/v7";
  import {Toaster} from "sonner";
  import {SessionContext} from "${sourcePath("api/session.ts")}";
  import {PresentationProvider} from "${sourcePath("api/usePresentation.ts")}";
  import {ViewContextProvider} from "${sourcePath("copilot/viewContext.tsx")}";
  import {TooltipProvider} from "${sourcePath("ui/tooltip.tsx")}";
  import {ProposalDialog} from "${sourcePath("proposals/ProposalDialog.tsx")}";
  import {AddRelationshipWizard} from "${sourcePath("proposals/AddRelationshipWizard.tsx")}";
  import "${sourcePath("styles/app.css")}";
  const CONFIG = ${JSON.stringify(localConfig)};
  const SESSION = ${JSON.stringify(sessions.ana)};
  const signedIn = {config: CONFIG, token: ${JSON.stringify(tokens.ana)}, session: SESSION, signOut() {}, refresh() {}};
  function useHarness(name) {
    const [params] = useSearchParams();
    const value = useMemo(() => JSON.parse(params.get(name) ?? "{}"), []);
    const [open, setOpen] = useState(true);
    const [closed, setClosed] = useState(0);
    const [submitted, setSubmitted] = useState("");
    const close = () => { setOpen(false); setClosed(count => count + 1); };
    const outputs = <>
      <output id="closed">{closed}</output>
      <output id="submitted">{submitted}</output>
    </>;
    return {value, open, close, outputs, onSubmitted: receipt => setSubmitted(receipt.id)};
  }
  function DialogHarness() {
    const harness = useHarness("draft");
    return <>
      {harness.open && <ProposalDialog draft={harness.value} onClose={harness.close} onSubmitted={harness.onSubmitted} />}
      {harness.outputs}
    </>;
  }
  function WizardHarness() {
    const harness = useHarness("from");
    return <>
      {harness.open && <AddRelationshipWizard from={harness.value} onClose={harness.close}
        onSubmitted={harness.onSubmitted} />}
      {harness.outputs}
    </>;
  }
  function Probe() {
    const location = useLocation();
    return <output id="location-probe">{location.pathname + location.search}</output>;
  }
  function Harness() {
    return <SessionContext.Provider value={signedIn}>
      <BrowserRouter><NuqsAdapter><ViewContextProvider><PresentationProvider><TooltipProvider>
        <Routes>
          <Route path="/dialog" element={<DialogHarness />} />
          <Route path="/wizard" element={<WizardHarness />} />
          <Route path="/review" element={<h1>Review stub</h1>} />
        </Routes>
        <Probe />
        <Toaster theme="dark" />
      </TooltipProvider></PresentationProvider></ViewContextProvider></NuqsAdapter></BrowserRouter>
    </SessionContext.Provider>;
  }
  createRoot(document.getElementById("root")).render(<StrictMode><Harness /></StrictMode>);`;

type Parameter = {readonly name: string; readonly label: string; readonly kind: string; readonly required: boolean;
  readonly max_length: number; readonly object_types: readonly string[]; readonly link_types: readonly string[]};
const parameter = (name: string, label: string, kind: string, objectTypes: readonly string[] = [],
  maxLength = 500): Parameter => ({name, label, kind, required: true, max_length: maxLength, object_types: objectTypes,
  link_types: []});

type Definition = {readonly id: string; readonly version: number; readonly label: string; readonly description: string;
  readonly parameters: readonly Parameter[]; readonly edits: readonly Readonly<Record<string, unknown>>[];
  readonly review: "approver" | "automatic"; readonly evidence: {readonly min_sources: number;
    readonly quote_required: boolean}; readonly entry: string};
const definition = (id: string, label: string, entry: string, parameters: readonly Parameter[],
  edits: readonly Readonly<Record<string, unknown>>[], description = "",
  evidence = {min_sources: 0, quote_required: false}, version = 1): Definition =>
  ({id, version, label, description, parameters, edits, review: "approver", evidence, entry});
const listed = (item: Definition, builtin: boolean, activeVersion: number | null = item.version) =>
  ({definition: item, draft: null, builtin, active_version: activeVersion, latest_version: item.version});

// The nine HEAD built-ins exactly as GET /api/action-types lists them (action_registry.BUILTINS order).
export const builtinEntries: unknown = [
  definition("create_task", "Create task", "dialog", [], [{op: "create_task", title: ""}]),
  definition("complete_task", "Complete task", "dialog", [parameter("target", "Task", "task")], [{op: "complete_task"}]),
  definition("merge_entities", "Merge records", "dialog",
    [parameter("target", "Target", "object"), parameter("other", "Record to merge into target", "object")],
    [{op: "merge_entities"}]),
  definition("unmerge_entities", "Unmerge record", "dialog", [parameter("target", "Merged record", "object")],
    [{op: "unmerge_entities"}]),
  definition("select_property_value", "Select displayed value", "property_panel", [parameter("target", "Object", "object")],
    [{op: "select_property_value"}]),
  definition("create_object", "Create object", "evidence",
    [parameter("object_type", "Object type", "object_type"), parameter("name", "Name", "text", [], 200)],
    [{op: "create_object", type: "$object_type", name: "$name", properties: {}}],
    "Add an object to the graph, citing the source that records it."),
  definition("create_link", "Create link", "graph_pair",
    [parameter("link_type", "Relationship", "link_type"), parameter("source", "From", "object"),
      parameter("target", "To", "object")],
    [{op: "create_link", type: "$link_type", source: "$source", target: "$target"}],
    "Link two objects, citing the source that records the relationship."),
  definition("retire_link", "Retire link", "graph_link", [parameter("link", "Link", "link"), parameter("reason", "Reason", "text")],
    [{op: "retire_link", link: "$link"}], "Remove a link that should not be in the graph; its history is kept."),
  definition("change_type", "Change a type", "types", [], [{op: "change_type"}],
    "Propose a new version or status for an object type, link type, value type or interface; every record of the type follows it on approval."),
].map(item => listed(item, true));

// Custom types follow the built-ins in id order, as action_store.list_types lists them.
export const customEntries: unknown = [
  listed(definition("cite_meeting", "Cite meeting", "dialog", [parameter("target", "Entity", "object")],
    [{op: "create_task", title: "Follow up the meeting"}], "Record a meeting the source mentions.",
    {min_sources: 1, quote_required: true}, 2), false),
  listed(definition("draft_only", "Draft only", "dialog", [], [{op: "create_task", title: "Draft"}]), false, null),
  listed(definition("record_employment", "Record employment", "graph_pair",
    [parameter("person", "Person", "object", ["person"]), parameter("employer", "Employer", "object", ["organization"])],
    [{op: "create_link", type: "employed", source: "$person", target: "$employer"}], "", undefined, 2), false),
  listed(definition("wide_proof", "Wide proof", "dialog", [parameter("target", "Entity", "object")],
    [{op: "create_task", title: "Check both sources"}], "", {min_sources: 2, quote_required: false}), false),
];

const objectType = (id: string, label: string, status = "active") => ({kind: "object", id, label, status,
  latest_version: 1, versions: [1], definition: {id, version: 1, label, properties: []}, implementers: [], used_by: []});
const linkType = (id: string, label: string, directional: boolean,
  pairs: readonly (readonly [string, string])[], status = "active") => ({kind: "link", id, label, status,
  latest_version: 1, versions: [1], definition: {id, version: 1, label, directional,
    allowed_pairs: pairs.map(([source, target]) => ({source, target})), metadata: {}}, implementers: [], used_by: []});

export const registry: unknown = {
  object_types: [objectType("person", "Person"), objectType("organization", "Organization"), objectType("phone", "Phone"),
    objectType("vessel", "Vessel", "deprecated")],
  link_types: [
    linkType("uses", "Uses", false, [["person", "phone"]]),
    linkType("owns", "Owns", true, [["person", "organization"], ["organization", "person"]]),
    linkType("employed", "Employed", true, [["person", "organization"]]),
    linkType("contracted", "Contracted", true, [["person", "organization"]], "deprecated"),
  ],
  value_types: [],
  interfaces: [],
};

export const workspaceVersion: unknown = {
  meta: {title: "Ontograph", version: 7, synthetic: true},
  tasks: [{id: "t1", title: "Check the Geylang lease", status: "open"}, {id: "t2", title: "Close the old lead", status: "done"}],
  evidence: [],
};

const hit = (id: string, typeId: string, name: string) => ({id, type_id: typeId, name});
export const phones: unknown = [hit("ph1", "phone", "+65 8777 8888"), hit("ph2", "phone", "+65 9123 4567")];
const searchable = [...(phones as ReturnType<typeof hit>[]), hit("p02", "person", "Lim Ah Kow"),
  hit("o1", "organization", "Dragon Shipping")];

const SURVEILLANCE = "Tan Wei Ming was seen using +65 8777 8888 at the Geylang stash house.";
const document = (id: string, title: string, label: string, content: string, occurredAt: string) => ({
  id, title, kind: "text", content, occurred_at: occurredAt, locator: "line 1", version: 1, sha256: "a".repeat(64),
  file_sha256: "b".repeat(64), entity_ids: ["p01"], data_source_id: label === "SPF" ? "seed-spf" : "seed-cnb",
  source_label: label});
export const documents: unknown = [
  document("JD-TEXT-t1", "Surveillance log 12", "CNB Surveillance", SURVEILLANCE, "2025-06-10T08:30:00Z"),
  document("JD-TEXT-t2", "Raid report 3", "SPF", "Officers raided the Geylang stash house at dawn.", "2025-07-02T05:00:00Z"),
];
type SourceDocument = ReturnType<typeof document>;

export const TODAY_LABEL = "Source date";

export type ProposalsLog = {readonly queries: {readonly at: number; readonly body: unknown}[];
  readonly sourceSearches: string[]; readonly documents: string[]; readonly proposals: unknown[];
  readonly searches: string[]};

type QueryBody = {readonly type_id: string; readonly q: string};
const queryRows: Readonly<Record<string, readonly ReturnType<typeof hit>[]>> = {
  phone: phones as ReturnType<typeof hit>[],
  person: [hit("p01", "person", "Tan Wei Ming")],
  text: [hit("tx1", "text", "Surveillance log 12")],
};

function defaultQuery(body: QueryBody): Reply {
  const q = body.q.toLowerCase();
  const items = (queryRows[body.type_id] ?? []).filter(row => row.name.toLowerCase().includes(q))
    .map(row => ({...row, cells: {}}));
  return {json: {items, total: items.length, page: 1, per_page: 10}};
}

const listedDocument = (item: SourceDocument) =>
  ({id: item.id, title: item.title, kind: item.kind, occurred_at: item.occurred_at, source_label: item.source_label});

export function proposalApi(options: {
  readonly proposal?: (body: any) => Reply;
  readonly document?: (id: string) => Reply;
  readonly actionTypes?: Reply;
  readonly objects?: (id: string) => Reply | undefined;
  readonly query?: (body: any) => Reply | undefined;
} = {}): {readonly reply: (path: string, request: Request) => Reply | undefined; readonly log: ProposalsLog} {
  const log: ProposalsLog = {queries: [], sourceSearches: [], documents: [], proposals: [], searches: []};
  const reply = (path: string, request: Request): Reply | undefined => {
    const method = request.method(), url = new URL(request.url());
    if (method === "GET" && path === "/api/presentation") return {json: presentation};
    if (method === "GET" && path === "/api/action-types") {
      return options.actionTypes ?? {json: [...builtinEntries as unknown[], ...customEntries as unknown[]]};
    }
    if (method === "GET" && path === "/api/types") return {json: registry};
    if (method === "GET" && path === "/api/workspace") return {json: workspaceVersion};
    if (method === "GET" && path === "/api/entities/search") {
      const q = url.searchParams.get("q") ?? "";
      log.searches.push(q);
      const prefix = q.trim().toLowerCase();
      return {json: {items: searchable.filter(item => prefix && item.name.toLowerCase().startsWith(prefix))}};
    }
    if (method === "POST" && path === "/api/entities/query") {
      const body = request.postDataJSON() as QueryBody;
      log.queries.push({at: Date.now(), body});
      return options.query?.(body) ?? defaultQuery(body);
    }
    if (method === "GET" && path === "/api/sources") {
      const q = url.searchParams.get("q") ?? "";
      log.sourceSearches.push(q);
      const items = (documents as SourceDocument[]).filter(item => item.title.toLowerCase().includes(q.trim().toLowerCase()))
        .map(listedDocument);
      return {json: {items, total: items.length, page: 1, per_page: 10}};
    }
    const source = /^\/api\/sources\/([^/]+)$/.exec(path);
    if (method === "GET" && source?.[1]) {
      const id = decodeURIComponent(source[1]);
      log.documents.push(id);
      if (options.document) return options.document(id);
      const found = (documents as SourceDocument[]).find(item => item.id === id);
      return found ? {json: found} : {status: 404, json: {detail: "Evidence not found"}};
    }
    const object = /^\/api\/objects\/([^/]+)$/.exec(path);
    if (method === "GET" && object?.[1]) {
      return options.objects?.(decodeURIComponent(object[1])) ?? {status: 404, json: {detail: "Object not found"}};
    }
    if (method === "POST" && path === "/api/proposals") {
      const body = request.postDataJSON() as Record<string, unknown>;
      log.proposals.push(body);
      if (options.proposal) return options.proposal(body);
      const {idempotency_key: _key, ...rest} = body;
      return {json: {id: "prop-1", status: "pending", proposer_team_id: "T0003", ...rest}};
    }
    return undefined;
  };
  return {reply, log};
}

export function dialogPath(draft: unknown): string {
  return `/dialog?draft=${encodeURIComponent(JSON.stringify(draft))}`;
}

export function wizardPath(from: unknown): string {
  return `/wizard?from=${encodeURIComponent(JSON.stringify(from))}`;
}

export async function browserToday(page: Page): Promise<string> {
  return page.evaluate(() => {
    const now = new Date();
    const two = (value: number) => String(value).padStart(2, "0");
    return `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
  });
}

export async function currentLocation(page: Page): Promise<string> {
  return await page.locator("#location-probe").textContent() ?? "";
}

export const proposalPosts = (sent: readonly Sent[]): Sent[] =>
  sent.filter(item => item.method === "POST" && item.path === "/api/proposals");

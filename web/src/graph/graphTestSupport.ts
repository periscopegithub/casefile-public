import type {Page, Request} from "@playwright/test";
import {proposalApi} from "../proposals/proposalsTestSupport";
import {localConfig, sessions, tokens} from "../shell/shellTestSupport";
import {openPage, sourcePath} from "../test/browserBuild";
import type {Bundle, Opened, Reply} from "../test/browserBuild";

// The harness entry imports browser modules only; the Node-side fixtures are inlined as JSON (contract §4.0).
export const graphEntry = `
  import {StrictMode, useEffect} from "react";
  import {createRoot} from "react-dom/client";
  import {BrowserRouter, Route, Routes, useLocation} from "react-router";
  import {NuqsAdapter} from "nuqs/adapters/react-router/v7";
  import {Toaster} from "sonner";
  import {Deployment} from "${sourcePath("api/deployment.ts")}";
  import {SessionContext} from "${sourcePath("api/session.ts")}";
  import {ChangesProvider} from "${sourcePath("api/useChanges.ts")}";
  import {PresentationProvider} from "${sourcePath("api/usePresentation.ts")}";
  import {ViewContextProvider, useCurrentView} from "${sourcePath("copilot/viewContext.tsx")}";
  import {TooltipProvider} from "${sourcePath("ui/tooltip.tsx")}";
  import {currentGraphCommands, currentGraphSearch, subscribeGraphCommands} from "${sourcePath("graph/GraphCommands.ts")}";
  import {GraphPage} from "${sourcePath("graph/GraphPage.tsx")}";
  import "${sourcePath("styles/app.css")}";
  const CONFIG = {...${JSON.stringify(localConfig)}, qa: !location.search.includes("qa-off")};
  const SESSION = ${JSON.stringify(sessions.cara)};
  const signedIn = {config: CONFIG, token: ${JSON.stringify(tokens.cara)}, session: SESSION, signOut() {}, refresh() {}};
  window.__graphSearchesForTest = [];
  window.__graphSearchTimesForTest = [];
  window.__graphCommandsForTest = null;
  function record(catchUp) {
    const commands = currentGraphCommands();
    window.__graphCommandsForTest = commands;
    if (!commands || (catchUp && window.__graphSearchesForTest.length > 0)) return;
    window.__graphSearchesForTest.push(currentGraphSearch());
    window.__graphSearchTimesForTest.push(Date.now());
  }
  function CommandsProbe() {
    useEffect(() => {
      record(true);
      return subscribeGraphCommands(() => record(false));
    }, []);
    return null;
  }
  function Probe() {
    const view = useCurrentView();
    const location = useLocation();
    return <>
      <pre id="view-probe">{JSON.stringify(view)}</pre>
      <output id="location-probe">{location.pathname + location.search}</output>
    </>;
  }
  function Harness() {
    return <Deployment.Provider value={CONFIG}><SessionContext.Provider value={signedIn}>
      <BrowserRouter><NuqsAdapter><ViewContextProvider><ChangesProvider><PresentationProvider><TooltipProvider>
        <main style={{height: "100vh"}}>
          <Routes>
            <Route path="/graph" element={<GraphPage />} />
            <Route path="/entities/compare" element={<h1>Compare stub</h1>} />
            <Route path="/entities/:typeId/:objectId" element={<h1>Detail stub</h1>} />
            <Route path="/review" element={<h1>Review stub</h1>} />
          </Routes>
        </main>
        <Probe />
        <CommandsProbe />
        <Toaster theme="dark" />
      </TooltipProvider></PresentationProvider></ChangesProvider></ViewContextProvider></NuqsAdapter></BrowserRouter>
    </SessionContext.Provider></Deployment.Provider>;
  }
  createRoot(document.getElementById("root")).render(<StrictMode><Harness /></StrictMode>);`;

type Column = {readonly property: string; readonly label: string; readonly sortable: boolean};
const type = (label: string, plural: string, category: string, color: string, icon: string) => ({
  label, plural, category, color, icon, columns: [{property: "name", label: "Name", sortable: true} as Column],
  search_fields: ["name"], display_field: "name"});

export const graphPresentation: unknown = {
  object_types: {
    person: type("Person", "People", "object", "#3b82f6", "User"),
    phone: type("Phone", "Phones", "object", "#10b981", "Phone"),
    organization: type("Organization", "Organizations", "object", "#f97316", "Building"),
    vehicle: type("Vehicle", "Vehicles", "object", "#f59e0b", "Car"),
    text: type("Text", "Texts", "document", "#6b7280", "FileText"),
  },
  link_types: {uses: {label: "USES"}, owns: {label: "OWNS"}, associated_with: {label: "ASSOCIATED_WITH"},
    registered_to: {label: "REGISTERED_TO"}},
};

type WorldObject = {readonly id: string; readonly type_id: string; readonly name: string};
type WorldLink = {readonly id: string; readonly type_id: string; readonly type_version: number;
  readonly source_id: string; readonly target_id: string; readonly metadata: Readonly<Record<string, unknown>>;
  readonly data_source_id: string; readonly evidence_ids: readonly string[]; readonly version: number};

const object = (id: string, typeId: string, name: string): WorldObject => ({id, type_id: typeId, name});
const link = (id: string, typeId: string, source: string, target: string, dataSource: string,
  metadata: Readonly<Record<string, unknown>> = {}): WorldLink =>
  ({id, type_id: typeId, type_version: 1, source_id: source, target_id: target, metadata, data_source_id: dataSource,
    evidence_ids: [], version: 1});

const worldObjects: readonly WorldObject[] = [
  object("tan", "person", "Tan Wei Ming"),
  object("som", "person", "Somchai Rattanakorn"),
  object("ph1", "phone", "+65 8777 8888"),
  object("ph2", "phone", "+66 81 234 5678"),
  object("org1", "organization", "Dragon Shipping"),
  object("veh1", "vehicle", "SGX 1234 A"),
  object("txt1", "text", "Surveillance log 12"),
  object("leaf1", "phone", "+65 9000 0001"),
];

const worldLinks: readonly WorldLink[] = [
  link("l1", "uses", "tan", "ph1", "seed-cnb-surveillance",
    {sourceDate: "2025-06-10", securityLevel: 4, reference: "CNB-SUR-2025-0090"}),
  link("l2", "uses", "tan", "ph2", "seed-cnb-surveillance",
    {sourceDate: "2025-06-12", securityLevel: 3, reference: "CNB-SUR-2025-0091"}),
  link("l3", "uses", "som", "ph1", "seed-spf", {sourceDate: "2025-07-01", securityLevel: 2, reference: "SPF-2025-0012"}),
  link("l4", "uses", "som", "ph2", "seed-spf", {sourceDate: "2025-07-02", securityLevel: 2, reference: "SPF-2025-0013"}),
  link("l5", "associated_with", "tan", "org1", "seed-mas-tip-off",
    {sourceDate: "2025-05-20", securityLevel: 5, reference: "MAS-TIP-2025-0004"}),
  link("l6", "registered_to", "veh1", "org1", "seed-ica", {sourceDate: "2024-12-01", securityLevel: 1, reference: "ICA-REG-0042"}),
  link("l7", "uses", "ph1", "leaf1", "T0003", {sourceDate: "2026-11-01"}),
];

const worldLinkTypes = [
  {id: "uses", version: 1, label: "Uses", directional: false, allowed_pairs: [], metadata: {}},
  {id: "associated_with", version: 1, label: "Associated with", directional: false, allowed_pairs: [], metadata: {}},
  {id: "registered_to", version: 1, label: "Registered to", directional: true, allowed_pairs: [], metadata: {}},
];

export const world: {readonly objects: unknown[]; readonly links: unknown[]; readonly linkTypes: unknown[];
  readonly degrees: Readonly<Record<string, number>>; readonly sourceLabels: Readonly<Record<string, string>>} = {
  objects: [...worldObjects],
  links: [...worldLinks],
  linkTypes: worldLinkTypes,
  // The readable degree counts links the fake never sends (tan has 3 on the canvas but 7 readable).
  degrees: {tan: 7, som: 2, ph1: 3, ph2: 2, org1: 2, veh1: 1, txt1: 0, leaf1: 1},
  sourceLabels: {"seed-cnb-surveillance": "CNB Surveillance", "seed-spf": "SPF", "seed-mas-tip-off": "MAS Tip-off",
    "seed-ica": "ICA", "T0003": "Intel unit Singapore APAC (T0003)"},
};

export const tanSomAnalysis = {status: "found", path_ids: ["tan", "ph1", "som"], edge_ids: ["l1", "l3"],
  common_ids: ["ph1", "ph2"], common_truncated: false,
  paths: [{path_ids: ["tan", "ph1", "som"], edge_ids: ["l1", "l3"]}, {path_ids: ["tan", "ph2", "som"], edge_ids: ["l2", "l4"]}],
  max_hops: 6, visited: 6, graph_complete: true};

function defaultAnalysis(body: {readonly source_id: string; readonly target_id: string}): Reply {
  const pair = new Set([body.source_id, body.target_id]);
  if (pair.has("tan") && pair.has("som")) return {json: tanSomAnalysis};
  return {json: {status: "no_path", path_ids: [], edge_ids: [], common_ids: [], common_truncated: false, max_hops: 6,
    visited: 1, graph_complete: true}};
}

export type SliceRecord = {readonly at: number; readonly body: any};
export type GraphLog = {readonly slices: SliceRecord[]; readonly analyses: any[]; readonly searches: string[];
  readonly views: {readonly method: string; readonly path: string; readonly body: unknown}[];
  readonly objects: string[]; readonly paths: string[]; heads: number};

const sameIds = (left: unknown, right: readonly string[]) => Array.isArray(left) && left.length === right.length
  && left.every((id, index) => id === right[index]);

// Counting rule (contract §4.0): a test counts only the slices it means, by their body.
export function slicesWith(log: GraphLog, match: {readonly expand_id?: string | null;
  readonly node_ids?: readonly string[]}): SliceRecord[] {
  return log.slices.filter(slice => (match.expand_id === undefined || slice.body.expand_id === match.expand_id)
    && (match.node_ids === undefined || sameIds(slice.body.node_ids, match.node_ids)));
}

type StoredView = {readonly id: string; readonly name: string; readonly version: number; readonly state: unknown};

const card = (item: WorldObject): unknown => ({
  object: {id: item.id, type_id: item.type_id, name: item.name, properties: {}, name_source_id: "seed-ica",
    property_sources: {}},
  definition: {properties: [{name: "name", label: "Name"}]},
  links: [], link_types: [], source_labels: {"seed-ica": "ICA"}, assertions: [], violations: [], type_status: "active",
});

const hold = () => new Promise<Reply>(() => {});

export function graphApi(options: {
  readonly analyze?: (body: any) => Reply;
  readonly stream?: () => Reply | Promise<Reply>;
  readonly views?: unknown[];
  readonly hidden?: readonly string[];
  readonly extraObjects?: readonly {readonly id: string; readonly type_id: string; readonly name: string}[];
} = {}): {readonly reply: (path: string, request: Request) => Reply | Promise<Reply> | undefined;
  readonly log: GraphLog; readonly world: {links: unknown[]}} {
  const log: GraphLog = {slices: [], analyses: [], searches: [], views: [], objects: [], paths: [], heads: 0};
  const links = {links: [...worldLinks] as unknown[]};
  const hidden = new Set(options.hidden ?? []);
  const views = new Map<string, StoredView>(((options.views ?? []) as StoredView[]).map(view => [view.id, view]));
  const extras = (options.extraObjects ?? []).map(item => object(item.id, item.type_id, item.name));
  let streams = 0;
  const objects = () => [...worldObjects, ...extras].filter(item => !hidden.has(item.id));
  const shownLinks = () => (links.links as WorldLink[])
    .filter(item => !hidden.has(item.source_id) && !hidden.has(item.target_id));
  const find = (id: unknown) => objects().find(item => item.id === id);
  const notFound: Reply = {status: 404, json: {detail: "Object not found"}};

  function slice(body: any): Reply {
    const requested: unknown[] = Array.isArray(body.node_ids) ? body.node_ids : [];
    const ids = new Set<string>();
    for (const id of requested) {
      if (find(id)) ids.add(String(id));
      else if (!body.drop_missing) return notFound;
    }
    if (body.expand_id !== null && body.expand_id !== undefined) {
      if (!find(body.expand_id)) return notFound;
      const subject = String(body.expand_id);
      ids.add(subject);
      for (const item of shownLinks()) {
        if (item.source_id === subject) ids.add(item.target_id);
        if (item.target_id === subject) ids.add(item.source_id);
      }
    }
    const chosen = objects().filter(item => ids.has(item.id)).sort((a, b) => a.id < b.id ? -1 : a.id > b.id ? 1 : 0)
      .map(item => ({...item, version: 1, properties: {}, name_source_id: "seed-ica", property_sources: {}}));
    const between = shownLinks().filter(item => ids.has(item.source_id) && ids.has(item.target_id))
      .sort((a, b) => a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
    const degrees = Object.fromEntries(chosen.map(item => [item.id, world.degrees[item.id] ?? 0]));
    const sourceLabels = Object.fromEntries(between.flatMap(item => {
      const label = world.sourceLabels[item.data_source_id];
      return label === undefined ? [] : [[item.data_source_id, label]];
    }));
    return {json: {objects: chosen, links: between, link_types: worldLinkTypes, truncated: false, link_violations: {},
      statuses: {}, degrees, source_labels: sourceLabels}};
  }

  function view(method: string, id: string | null, request: Request, url: URL): Reply {
    const path = url.pathname + url.search;
    const body = method === "PUT" ? request.postDataJSON() as {name: string; expected_version: number; state: unknown}
      : null;
    log.views.push({method, path, body});
    const listed = () => [...views.values()].sort((a, b) => a.name < b.name ? -1 : a.name > b.name ? 1 : 0);
    if (id === null) return {json: listed()};
    const stored = views.get(id);
    if (method === "GET") return stored ? {json: stored} : {status: 404, json: {detail: "View not found"}};
    if (method === "PUT" && body) {
      if (stored && stored.version !== body.expected_version) {
        return {status: 409, json: {detail: "View changed in another session; reload before saving"}};
      }
      if (!stored && body.expected_version !== 0) {
        return {status: 409, json: {detail: "View no longer exists; save a new view"}};
      }
      const saved = {id, name: body.name, version: (stored?.version ?? 0) + 1, state: body.state};
      views.set(id, saved);
      return {json: saved};
    }
    if (method === "DELETE") {
      if (!stored) return {status: 404, json: {detail: "View not found"}};
      if (Number(url.searchParams.get("expected_version")) !== stored.version) {
        return {status: 409, json: {detail: "View changed in another session; reload before deleting"}};
      }
      views.delete(id);
      // D-53: the answer shows the view as GET shows it, which may differ from what the page last saw.
      return {json: {...stored, name: `${stored.name} (shown)`}};
    }
    return undefined;
  }

  const proposals = proposalApi();
  const reply = (path: string, request: Request): Reply | Promise<Reply> | undefined => {
    const method = request.method(), url = new URL(request.url());
    if (path.startsWith("/api/")) log.paths.push(`${method} ${path}${url.search}`);
    if (method === "POST" && path === "/api/graph") {
      const body = request.postDataJSON();
      const answer = slice(body);
      log.slices.push({at: Date.now(), body});
      return answer;
    }
    if (method === "POST" && path === "/api/graph/analyze") {
      const body = request.postDataJSON();
      log.analyses.push(body);
      if (!find(body.source_id) || !find(body.target_id)) return notFound;
      return options.analyze ? options.analyze(body) : defaultAnalysis(body);
    }
    if (path === "/api/graph/views") return view(method, null, request, url);
    const saved = /^\/api\/graph\/views\/([^/]+)$/.exec(path);
    if (saved?.[1]) return view(method, decodeURIComponent(saved[1]), request, url);
    if (method === "GET" && path === "/api/entities/search") {
      const q = url.searchParams.get("q") ?? "";
      log.searches.push(q);
      const prefix = q.trim().toLowerCase();
      const items = prefix ? objects().filter(item => item.name.toLowerCase().startsWith(prefix)).slice(0, 40) : [];
      return {json: {items}};
    }
    const single = /^\/api\/objects\/([^/]+)$/.exec(path);
    if (method === "GET" && single?.[1]) {
      const id = decodeURIComponent(single[1]);
      log.objects.push(id);
      const found = find(id);
      return found ? {json: card(found)} : notFound;
    }
    if (method === "GET" && path === "/api/presentation") return {json: graphPresentation};
    if (method === "GET" && path === "/api/changes") {
      const after = url.searchParams.get("after");
      if (after === null) { log.heads += 1; return {json: {entries: [], cursor: "e:0000000000000001", more: false}}; }
      return {json: {entries: [], cursor: after, more: false}};
    }
    if (method === "GET" && path === "/api/changes/stream") {
      streams += 1;
      // Only the first stream call answers: a body that ends makes the feed reconnect, never restart.
      return streams === 1 && options.stream ? options.stream() : hold();
    }
    return proposals.reply(path, request);
  };
  return {reply, log, world: links};
}

export async function openGraph(code: Bundle, path: string, api: ReturnType<typeof graphApi> = graphApi()):
  Promise<Opened & {readonly log: GraphLog}> {
  const opened = await openPage(code, api.reply, {path, width: 1280, height: 800, colorScheme: "dark"});
  return {...opened, log: api.log};
}

export type HookHighlight = {readonly kind: "path" | "expansion" | "seed"; readonly nodeIds: string[];
  readonly linkIds: string[]} | null;
export type HookData = {
  readonly nodeIds: string[]; readonly linkIds: string[]; readonly visibleNodeIds: string[];
  readonly visibleLinkIds: string[]; readonly selection: string[]; readonly pinnedIds: string[];
  readonly hiddenTypeIds: string[]; readonly hiddenLinkTypeIds: string[]; readonly highlight: HookHighlight;
  readonly degrees: Record<string, number>; readonly radii: Record<string, number>;
  readonly alphas: Record<string, number>; readonly scaleByConnections: boolean; readonly showLinkLabels: boolean;
  readonly cardId: string | null; readonly loading: boolean; readonly settled: boolean; readonly zoom: number;
};
type Point = {readonly x: number; readonly y: number};
type HookWindow = {__ontographGraph?: Record<string, unknown> & {
  screen(id: string): Point | null; linkScreen(id: string): Point | null}};

export async function hook(page: Page): Promise<HookData> {
  await page.waitForFunction(() => (window as unknown as HookWindow).__ontographGraph !== undefined, null,
    {timeout: 20000});
  return page.evaluate(() => {
    const state = (window as unknown as HookWindow).__ontographGraph ?? {};
    return JSON.parse(JSON.stringify(Object.fromEntries(Object.entries(state)
      .filter(([, value]) => typeof value !== "function")))) as HookData;
  });
}

export async function waitSettled(page: Page): Promise<void> {
  await page.waitForFunction(() => (window as unknown as HookWindow).__ontographGraph?.["settled"] === true, null,
    {timeout: 20000});
}

async function screenOf(page: Page, id: string, kind: "node" | "link"): Promise<Point> {
  await waitSettled(page);
  const point = await page.evaluate(([item, which]) => {
    const state = (window as unknown as HookWindow).__ontographGraph;
    return which === "node" ? state?.screen(item) ?? null : state?.linkScreen(item) ?? null;
  }, [id, kind] as const);
  if (!point) throw new Error(`${kind} ${id} is not on the canvas`);
  return point;
}

export async function clickNode(page: Page, id: string, how: "single" | "double" | "shift" | "right" = "single"):
  Promise<void> {
  const {x, y} = await screenOf(page, id, "node");
  if (how === "shift") {
    await page.keyboard.down("Shift");
    await page.mouse.click(x, y);
    await page.keyboard.up("Shift");
  } else if (how === "double") {
    await page.mouse.click(x, y);
    await page.waitForTimeout(80);
    await page.mouse.click(x, y);
  } else if (how === "right") {
    await page.mouse.click(x, y, {button: "right"});
  } else {
    await page.mouse.click(x, y);
  }
}

export async function hoverLink(page: Page, id: string): Promise<void> {
  const {x, y} = await screenOf(page, id, "link");
  await page.mouse.move(x, y);
}

export async function clickLink(page: Page, id: string): Promise<void> {
  const {x, y} = await screenOf(page, id, "link");
  await page.mouse.click(x, y);
}

// A click on the canvas far from every node: zoom-to-fit keeps 120 px of padding.
export async function clickBackground(page: Page): Promise<void> {
  const box = await page.locator("[data-graph-container]").boundingBox();
  if (!box) throw new Error("No graph canvas");
  await page.mouse.click(box.x + 16, box.y + box.height - 16);
}

export async function currentView(page: Page): Promise<unknown> {
  return JSON.parse(await page.locator("#view-probe").textContent() ?? "null") as unknown;
}

export async function currentLocation(page: Page): Promise<string> {
  return await page.locator("#location-probe").textContent() ?? "";
}

export const sse = (...events: readonly [string, unknown][]): Reply => ({contentType: "text/event-stream",
  body: events.map(([event, data]) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`).join(": heartbeat\n\n")});

export const sorted = (ids: readonly string[]): string[] => [...ids].sort();

export async function until(check: () => boolean, timeoutMs = 20000): Promise<void> {
  const started = Date.now();
  while (!check()) {
    if (Date.now() - started > timeoutMs) throw new Error("Timed out waiting");
    await new Promise(resolve => setTimeout(resolve, 25));
  }
}

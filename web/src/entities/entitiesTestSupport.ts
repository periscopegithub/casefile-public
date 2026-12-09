import {expect as browserExpect, type Page, type Request} from "@playwright/test";
import {localConfig, sessions, tokens} from "../shell/shellTestSupport";
import {openPage, origin, sourcePath} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";

// The harness entry imports browser modules only; the Node-side fixtures are inlined as JSON (contract §4.0).
export const entitiesEntry = `
  import {StrictMode} from "react";
  import {createRoot} from "react-dom/client";
  import {BrowserRouter, Route, Routes, useLocation} from "react-router";
  import {NuqsAdapter} from "nuqs/adapters/react-router/v7";
  import {SessionContext} from "${sourcePath("api/session.ts")}";
  import {PresentationProvider} from "${sourcePath("api/usePresentation.ts")}";
  import {ViewContextProvider, useCurrentView} from "${sourcePath("copilot/viewContext.tsx")}";
  import {TooltipProvider} from "${sourcePath("ui/tooltip.tsx")}";
  import {EntitiesPage} from "${sourcePath("entities/EntitiesPage.tsx")}";
  import {ComparePage} from "${sourcePath("entities/ComparePage.tsx")}";
  import "${sourcePath("styles/app.css")}";
  const CONFIG = ${JSON.stringify(localConfig)};
  const SESSION = ${JSON.stringify(sessions.cara)};
  const signedIn = {config: CONFIG, token: ${JSON.stringify(tokens.cara)}, session: SESSION, signOut() {}, refresh() {}};
  function Probe() {
    const view = useCurrentView();
    const location = useLocation();
    return <>
      <pre id="view-probe">{JSON.stringify(view)}</pre>
      <output id="location-probe">{location.pathname + location.search}</output>
    </>;
  }
  function Harness() {
    return <SessionContext.Provider value={signedIn}>
      <BrowserRouter><NuqsAdapter><ViewContextProvider><PresentationProvider><TooltipProvider>
        <Routes>
          <Route path="/entities" element={<EntitiesPage />} />
          <Route path="/entities/compare" element={<ComparePage />} />
          <Route path="/entities/:typeId/:objectId" element={<h1>Detail stub</h1>} />
          <Route path="/graph" element={<h1>Graph stub</h1>} />
        </Routes>
        <Probe />
      </TooltipProvider></PresentationProvider></ViewContextProvider></NuqsAdapter></BrowserRouter>
    </SessionContext.Provider>;
  }
  createRoot(document.getElementById("root")).render(<StrictMode><Harness /></StrictMode>);`;

type Column = {readonly property: string; readonly label: string; readonly sortable: boolean};
const column = (property: string, label: string, sortable = false): Column => ({property, label, sortable});
const type = (label: string, plural: string, category: string, color: string, icon: string,
  columns: readonly Column[], searchFields: readonly string[] = [columns[0]?.property ?? "name"]) => ({
  label, plural, category, color, icon, columns, search_fields: searchFields, display_field: columns[0]?.property ?? "name"});

// Meeting is listed before phone on purpose: the tabs must still show Phone under OBJECTS before Meeting.
export const presentation: unknown = {
  object_types: {
    person: type("Person", "People", "object", "#3b82f6", "User", [
      column("name", "Name", true), column("nationality", "Nationality", true), column("dateOfBirth", "Date of Birth"),
      column("gender", "Gender"), column("idType", "ID Type"), column("idNumber", "ID Number"),
    ], ["name", "nationality"]),
    organization: type("Organization", "Organizations", "object", "#f97316", "Building",
      [column("name", "Name", true), column("orgType", "Type")]),
    meeting: type("Meeting", "Meetings", "event", "#ef4444", "Briefcase",
      [column("title", "Title", true), column("status", "Status")]),
    phone: type("Phone", "Phones", "object", "#10b981", "Phone",
      [column("number", "Number", true), column("carrier", "Carrier")]),
    text: type("Text", "Texts", "document", "#6b7280", "FileText", [column("subject", "Subject")]),
  },
  link_types: {owns: {label: "OWNS"}, uses: {label: "USES"}},
};

export type Cell = {readonly value: unknown; readonly source_label: string};
export type PersonRow = {readonly id: string; readonly name: string; readonly cells: Readonly<Record<string, Cell>>};

const two = (n: number) => String(n).padStart(2, "0");
const personName = (n: number) => n === 1 ? "Tan Wei Ming" : `Person ${two(n)}`;

function personRow(n: number): PersonRow {
  const name = personName(n);
  const cells: Record<string, Cell> = {name: {value: name, source_label: "ICA"}};
  if (n !== 5) cells["nationality"] = n % 2 === 1 ? {value: "Singaporean", source_label: "ICA"}
    : {value: "Malaysian", source_label: "SPF"};
  if (n === 1) cells["dateOfBirth"] = {value: "1980-04-12", source_label: "SPF"};
  return {id: `p${two(n)}`, name, cells};
}

export const people: readonly PersonRow[] = Array.from({length: 40}, (_, index) => personRow(index + 1));

const personItem = (row: PersonRow) => ({id: row.id, type_id: "person", name: row.name, cells: row.cells});

export function personPage(body: {readonly page: number; readonly sort: string | null; readonly order: string}): unknown {
  const rows = body.sort && body.order === "desc" ? [...people].reverse() : [...people];
  const start = (body.page - 1) * 25;
  return {items: rows.slice(start, start + 25).map(personItem), total: people.length, page: body.page, per_page: 25};
}

export function pageOf(ids: readonly string[]): unknown {
  const rows = ids.map(id => people.find(row => row.id === id)).filter((row): row is PersonRow => row !== undefined);
  return {items: rows.map(personItem), total: rows.length, page: 1, per_page: 25};
}

const nameOf = (id: string) => people.find(row => row.id === id)?.name ?? id;

export const cardDetail = (id: string): unknown => ({
  object: {id, type_id: "person", name: nameOf(id),
    properties: {nationality: "Singaporean", dateOfBirth: "1980-04-12", aliases: ["Tan WM"], gender: null},
    name_source_id: "seed-ica",
    property_sources: {nationality: "seed-ica", dateOfBirth: "seed-spf", aliases: "seed-spf"}},
  definition: {properties: [
    {name: "name", label: "Name"}, {name: "nationality", label: "Nationality"},
    {name: "dateOfBirth", label: "Date of Birth"}, {name: "gender", label: "Gender"}, {name: "idType", label: "ID Type"},
    {name: "idNumber", label: "ID Number"}, {name: "aliases", label: "Aliases"},
  ]},
  links: [
    {id: "l1", type_id: "owns", source_id: id, target_id: "o1"},
    {id: "l2", type_id: "owns", source_id: id, target_id: "o2"},
    {id: "l3", type_id: "uses", source_id: id, target_id: "ph1"},
  ],
  link_types: [{id: "owns", label: "Owns (definition)"}, {id: "uses", label: "Uses"}],
  source_labels: {"seed-ica": "ICA", "seed-spf": "SPF"},
  assertions: [],
  violations: [],
  type_status: "active",
});

const harbourHoldings = {id: "o1", type_id: "organization", name: "Harbour Holdings"};
const entity = (id: string) => ({id, type_id: "person", name: nameOf(id)});
const value = (id: string, raw: unknown, label: string, date: string | null = null) =>
  ({object_id: id, value: raw, source_label: label, source_date: date});

function nationality(id: string): unknown {
  const row = people.find(item => item.id === id);
  const cell = row?.cells["nationality"];
  if (!cell) return null;
  return value(id, cell.value, cell.source_label, cell.source_label === "SPF" ? "2024-01-02" : null);
}

export function compareReply(ids: readonly string[]): unknown {
  const [first, second] = ids;
  const reply = {
    objects: ids.map(entity),
    rows: [
      {property: "name", label: "Name", values: ids.map(id => value(id, nameOf(id), "ICA"))},
      {property: "nationality", label: "Nationality", values: ids.map(nationality)},
      {property: "aliases", label: "Aliases", values: ids.map(id => id === "p01" ? value(id, ["Tan WM"], "SPF") : null)},
    ],
  };
  if (ids.length !== 2 || first === undefined || second === undefined) return reply;
  return {...reply, pair: {status: "found",
    paths: [{objects: [entity(first), harbourHoldings, entity(second)], link_ids: ["l1", "l2"]}],
    common_neighbours: [harbourHoldings], common_truncated: false}};
}

export type QueryBody = {readonly type_id: string; readonly q: string; readonly sort: string | null;
  readonly order: string; readonly page: number; readonly per_page: number};
export type CompareBody = {readonly object_ids: readonly string[]};
export type EntitiesLog = {readonly queries: {readonly at: number; readonly body: QueryBody}[];
  readonly objects: string[]; readonly compares: CompareBody[]; readonly paths: string[]};

export function entitiesApi(options: {
  readonly query?: (body: QueryBody) => Reply | Promise<Reply>;
  readonly object?: (id: string) => Reply;
  readonly compare?: (body: CompareBody) => Reply;
  readonly presentation?: Reply;
} = {}) {
  const log: EntitiesLog = {queries: [], objects: [], compares: [], paths: []};
  const reply = (path: string, request: Request): Reply | Promise<Reply> => {
    const method = request.method();
    if (path.startsWith("/api/")) log.paths.push(`${method} ${path}${new URL(request.url()).search}`);
    if (path === "/api/presentation" && method === "GET") return options.presentation ?? {json: presentation};
    if (path === "/api/entities/query" && method === "POST") {
      const body = request.postDataJSON() as QueryBody;
      log.queries.push({at: Date.now(), body});
      if (options.query) return options.query(body);
      return {json: body.type_id === "person" ? personPage(body) : {items: [], total: 0, page: body.page, per_page: 25}};
    }
    if (path === "/api/objects/compare-many" && method === "POST") {
      const body = request.postDataJSON() as CompareBody;
      log.compares.push(body);
      return options.compare ? options.compare(body) : {json: compareReply(body.object_ids)};
    }
    const object = /^\/api\/objects\/([^/]+)$/.exec(path);
    if (object?.[1] && method === "GET") {
      const id = decodeURIComponent(object[1]);
      log.objects.push(id);
      return options.object ? options.object(id) : {json: cardDetail(id)};
    }
    return undefined;
  };
  return {reply, log};
}

export async function openEntities(code: Bundle, path: string, api: ReturnType<typeof entitiesApi> = entitiesApi()) {
  const opened = await openPage(code, api.reply, {path, width: 1280, height: 800});
  return {...opened, log: api.log};
}

type OpenedWindow = Window & {__opened?: unknown[][]};

export async function stubWindowOpen(page: Page): Promise<void> {
  await page.evaluate(() => {
    const target = window as OpenedWindow;
    target.__opened = [];
    target.open = (...args: unknown[]) => { target.__opened?.push(args); return null; };
  });
}

export async function openedWindows(page: Page): Promise<unknown[][]> {
  return page.evaluate(() => (window as OpenedWindow).__opened ?? []);
}

export async function currentView(page: Page): Promise<unknown> {
  return JSON.parse(await page.locator("#view-probe").textContent() ?? "null") as unknown;
}

export async function currentLocation(page: Page): Promise<string> {
  return await page.locator("#location-probe").textContent() ?? "";
}

export function params(location: string): Record<string, string> {
  return Object.fromEntries(new URL(location, origin).searchParams);
}

export const hold = (ms: number, reply: Reply) => new Promise<Reply>(resolve => setTimeout(() => resolve(reply), ms));

export const rows = (page: Page) => page.locator("tbody tr[data-row-id]");

export async function rowIds(page: Page): Promise<string[]> {
  return rows(page).evaluateAll(items => items.map(item => item.getAttribute("data-row-id") ?? ""));
}

export async function cellUnder(page: Page, id: string, header: string) {
  const headers = (await page.locator("thead th").allTextContents()).map(text => text.trim());
  const index = headers.indexOf(header);
  browserExpect(index, `column ${header}`).toBeGreaterThan(-1);
  return page.locator(`tbody tr[data-row-id="${id}"] > td`).nth(index);
}

export async function firstDataCell(page: Page, id: string) {
  return cellUnder(page, id, "Name");
}

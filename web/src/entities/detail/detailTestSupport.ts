import type {Page, Request} from "@playwright/test";
import {proposalApi} from "../../proposals/proposalsTestSupport";
import type {ProposalsLog} from "../../proposals/proposalsTestSupport";
import {localConfig, sessions, tokens} from "../../shell/shellTestSupport";
import {sourcePath} from "../../test/browserBuild";
import type {Reply} from "../../test/browserBuild";

export const detailEntry = `
  import {StrictMode} from "react";
  import {createRoot} from "react-dom/client";
  import {BrowserRouter, Route, Routes, useLocation} from "react-router";
  import {NuqsAdapter} from "nuqs/adapters/react-router/v7";
  import {Toaster} from "sonner";
  import {SessionContext} from "${sourcePath("api/session.ts")}";
  import {PresentationProvider} from "${sourcePath("api/usePresentation.ts")}";
  import {ViewContextProvider, useCurrentView} from "${sourcePath("copilot/viewContext.tsx")}";
  import {TooltipProvider} from "${sourcePath("ui/tooltip.tsx")}";
  import {EntityDetailPage} from "${sourcePath("entities/detail/EntityDetailPage.tsx")}";
  import "${sourcePath("styles/app.css")}";
  const CONFIG = ${JSON.stringify(localConfig)};
  const SESSION = ${JSON.stringify(sessions.ana)};
  const signedIn = {config: CONFIG, token: ${JSON.stringify(tokens.ana)}, session: SESSION, signOut() {}, refresh() {}};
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
          <Route path="/entities" element={<h1>Entities stub</h1>} />
          <Route path="/entities/:typeId/:objectId" element={<EntityDetailPage />} />
          <Route path="/graph" element={<h1>Graph stub</h1>} />
          <Route path="/review" element={<h1>Review stub</h1>} />
        </Routes>
        <Probe />
        <Toaster theme="dark" />
      </TooltipProvider></PresentationProvider></ViewContextProvider></NuqsAdapter></BrowserRouter>
    </SessionContext.Provider>;
  }
  createRoot(document.getElementById("root")).render(<StrictMode><Harness /></StrictMode>);`;

const proof = (locator: string, quote: string) =>
  ({evidence_id: "JD-TEXT-t1", version: 1, sha256: "c".repeat(64), locator, quote});

const candidate = (id: string, property: string, value: unknown, source: string, date: string | null,
  security: number | null, cited = false) => ({id, object_id: "p01", property_name: property, value,
  ...(cited ? {source: proof("line 1", "Tan Wei Ming")} : {}), data_source_id: source,
  ...(date ? {source_date: date} : {}), ...(security === null ? {} : {security_level: security})});

const property = (name: string, label: string, kind: string, deprecated = false) =>
  ({name, label, kind, ...(deprecated ? {deprecated: true} : {})});

export const tanDetail: unknown = {
  object: {id: "p01", type_id: "person", name: "Tan Wei Ming", version: 3,
    description: "Primary kingpin of Operation Jade Dragon.",
    properties: {name: "Tan Wei Ming", nationality: "Singaporean", dateOfBirth: "1978-06-12",
      aliases: ["The Dragon", "Ah Ming"], notes: "Heads the cross-border syndicate.",
      properties: {riskLevel: "critical", surveillanceActive: true}, idType: "NRIC"},
    name_source_id: "seed-ica",
    property_sources: {nationality: "seed-ica", dateOfBirth: "seed-ica", aliases: "seed-spf", notes: "seed-spf",
      properties: "seed-spf", idType: "T0003"}},
  definition: {id: "person", label: "Person", properties: [
    property("name", "Name", "text"), property("nationality", "Nationality", "text"),
    property("dateOfBirth", "Date of Birth", "date"), property("gender", "Gender", "text"),
    property("idType", "ID Type", "text"), property("idNumber", "ID Number", "text", true),
    property("aliases", "Aliases", "json"), property("notes", "Notes", "text"), property("properties", "Properties", "json"),
  ]},
  assertions: [
    candidate("a-name", "name", "Tan Wei Ming", "seed-ica", "2024-01-01", 1, true),
    candidate("a-nat-1", "nationality", "Singaporean", "seed-ica", "2024-05-01", 2, true),
    candidate("a-nat-2", "nationality", "Singaporean", "seed-spf", "2023-03-01", 1),
    candidate("a-nat-3", "nationality", "Malaysian", "seed-cnb", "2022-01-01", 3, true),
    candidate("a-nat-4", "nationality", "Thai", "seed-mas", null, 0, true),
    candidate("a-dob-1", "dateOfBirth", "1978-06-12", "seed-ica", "2024-05-01", 2),
    candidate("a-dob-2", "dateOfBirth", "1978-06-21", "seed-cnb", "2021-07-01", 4),
    candidate("a-ali", "aliases", ["The Dragon", "Ah Ming"], "seed-spf", "2023-03-01", 1),
    candidate("a-notes", "notes", "Heads the cross-border syndicate.", "seed-spf", "2023-03-01", 1),
    candidate("a-props", "properties", {riskLevel: "critical", surveillanceActive: true}, "seed-spf", "2023-03-01", 1),
    candidate("a-gen", "gender", null, "seed-ica", "2024-05-01", 1),
    candidate("a-idn", "idNumber", "S7812345A", "seed-ica", "2024-05-01", 2),
  ],
  type_status: "active",
  source_labels: {"seed-ica": "ICA", "seed-spf": "SPF", "seed-cnb": "CNB Surveillance", "seed-mas": "MAS Tip-off",
    T0003: "Intel unit Singapore APAC (T0003)"},
  links: [{id: "l1", type_id: "uses", source_id: "p01", target_id: "ph1"}],
  link_types: [{id: "uses", label: "Uses"}],
  violations: [],
  value_types: [],
};

const item = (linkId: string, typeId: string, label: string, direction: string, other: readonly [string, string, string],
  date: string | null, source: string) =>
  ({link_id: linkId, type_id: typeId, label, direction, other: {id: other[0], type_id: other[1], name: other[2]}, date,
    source_label: source});

export const tanTimeline: unknown = {
  items: [
    item("l1", "uses", "USES", "outgoing", ["ph1", "phone", "+65 8777 8888"], "2025-06-10", "CNB Surveillance"),
    item("l2", "uses", "USES", "outgoing", ["ph2", "phone", "+65 9123 4567"], "2024-01-20", "CNB Surveillance"),
    item("l3", "owns", "OWNS", "outgoing", ["o1", "organization", "Dragon Shipping"], "2023-05-01", "SPF"),
    item("l4", "belongs_to", "BELONGS_TO", "incoming", ["ph1", "phone", "+65 8777 8888"], null, "ICA"),
  ],
  truncated: false,
};

const two = (n: number) => String(n).padStart(2, "0");

// The first five others appear twice, so n items name fewer distinct entities than n.
export function manyTimeline(n: number): unknown {
  const others = [1, 1, 2, 2, 3, 3, 4, 4, 5, 5];
  const items = Array.from({length: n}, (_, index) => {
    const other = others[index] ?? index - 4;
    return item(`m${two(index + 1)}`, "uses", "USES", "outgoing", [`e${two(other)}`, "phone", `Phone ${two(other)}`],
      null, "CNB Surveillance");
  });
  return {items, truncated: false};
}

export type DetailLog = ProposalsLog & {readonly paths: string[]};

const notFound: Reply = {status: 404, json: {detail: "Object not found"}};

export function detailApi(options: {
  readonly object?: (id: string) => Reply;
  readonly timeline?: (id: string) => Reply;
  readonly proposal?: (body: any) => Reply;
} = {}): {readonly reply: (path: string, request: Request) => Reply | undefined; readonly log: DetailLog} {
  const proposals = proposalApi(options.proposal ? {proposal: options.proposal} : {});
  const log: DetailLog = Object.assign(proposals.log, {paths: [] as string[]});
  const reply = (path: string, request: Request): Reply | undefined => {
    const method = request.method();
    if (path.startsWith("/api/")) log.paths.push(path + new URL(request.url()).search);
    const timeline = /^\/api\/objects\/([^/]+)\/timeline$/.exec(path);
    if (method === "GET" && timeline?.[1]) {
      const id = decodeURIComponent(timeline[1]);
      if (options.timeline) return options.timeline(id);
      return id === "p01" ? {json: tanTimeline} : notFound;
    }
    const object = /^\/api\/objects\/([^/]+)$/.exec(path);
    if (method === "GET" && object?.[1]) {
      const id = decodeURIComponent(object[1]);
      if (options.object) return options.object(id);
      return id === "p01" ? {json: tanDetail} : notFound;
    }
    return proposals.reply(path, request);
  };
  return {reply, log};
}

export async function currentView(page: Page): Promise<unknown> {
  return JSON.parse(await page.locator("#view-probe").textContent() ?? "null") as unknown;
}

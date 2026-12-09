import {expect as browserExpect, type Page, type Request} from "@playwright/test";
import {sourcePath} from "../test/browserBuild";
import type {Reply} from "../test/browserBuild";

export const appEntry = `
  import "${sourcePath("invitationBootstrap.ts")}";
  import {StrictMode} from "react";
  import {createRoot} from "react-dom/client";
  import {OntographApp} from "${sourcePath("shell/OntographApp.tsx")}";
  import "${sourcePath("styles/app.css")}";
  createRoot(document.getElementById("root")).render(<StrictMode><OntographApp /></StrictMode>);`;

export type Who = "cara" | "ana" | "localDeveloper" | "zoe" | "nat";

export const tokens: Readonly<Record<Who, string>> = {
  cara: "synthetic-shell-token-cara-000000000001",
  ana: "synthetic-shell-token-ana-0000000000002",
  localDeveloper: "synthetic-shell-token-local-developer-03",
  zoe: "synthetic-shell-token-zoe-0000000000004",
  nat: "synthetic-shell-token-nat-0000000000005",
};

const headOffice = {id: "T0001", label: "Head office Global Global (T0001)", function: "global_approver"};
export const sessions: Readonly<Record<Who, unknown>> = {
  cara: {user: {staff_id: "cara", display_name: "Cara", is_admin: false}, team: headOffice, ai_admin: false},
  ana: {user: {staff_id: "ana", display_name: "Ana", is_admin: false},
    team: {id: "T0003", label: "Intel unit Singapore APAC (T0003)", function: "read"}, ai_admin: false},
  localDeveloper: {user: {staff_id: "local-developer", display_name: "Local Developer", is_admin: true},
    team: headOffice, ai_admin: true},
  zoe: {user: {staff_id: "zoe", display_name: "Zoe", is_admin: true}, team: null, ai_admin: false},
  nat: {user: {staff_id: "nat", display_name: "Nat", is_admin: false}, team: null, ai_admin: false},
};

const type = (label: string, plural: string, category: string, color: string, icon: string) => ({
  label, plural, category, color, icon, columns: [{property: "name", label: "Name", sortable: true}],
  search_fields: ["name"], display_field: "name"});

export const presentation: unknown = {
  object_types: {
    person: type("Person", "People", "object", "#3b82f6", "User"),
    organization: type("Organization", "Organizations", "object", "#f97316", "Building"),
    vehicle: type("Vehicle", "Vehicles", "object", "#f59e0b", "Car"),
    account: type("Account", "Accounts", "object", "#06b6d4", "Wallet"),
    phone: type("Phone", "Phones", "object", "#10b981", "Phone"),
    address: type("Address", "Addresses", "object", "#8b5cf6", "MapPin"),
    case_record: type("Case", "Cases", "event", "#ef4444", "Briefcase"),
    text: type("Text", "Texts", "document", "#6b7280", "FileText"),
    vessel: type("Vessel", "Vessels", "object", "#6b7280", "Circle"),
  },
  link_types: {owns: {label: "OWNS"}, uses: {label: "USES"}},
};

export const searchHits: unknown = {items: [
  {id: "tan-wei-ming", type_id: "person", name: "Tan Wei Ming"},
  {id: "tan-mei-ling", type_id: "person", name: "Tan Mei Ling"},
  {id: "tan-holdings", type_id: "organization", name: "Tan Holdings"},
]};

export const localConfig = {auth_mode: "development", supabase_url: "", supabase_publishable_key: "", ai_available: false,
  deployment_profile: "local", connection_console_url: null, release_id: null};

export type ApiLog = {readonly searches: string[]; readonly sessions: string[]; readonly paths: string[]};

const whoByToken = new Map(Object.entries(tokens).map(([who, token]) => [token, who as Who]));

export function shellApi(options: {readonly config?: unknown; readonly session?: (token: string) => Reply;
  readonly overrides?: (path: string, request: Request) => Reply | undefined} = {}) {
  const log: ApiLog = {searches: [], sessions: [], paths: []};
  const reply = (path: string, request: Request): Reply => {
    const url = new URL(request.url());
    if (path.startsWith("/api")) log.paths.push(path + url.search);
    const bearer = (request.headers()["authorization"] ?? "").replace(/^Bearer /, "");
    if (path === "/api/session") log.sessions.push(bearer);
    if (path === "/api/entities/search") log.searches.push(url.searchParams.get("q") ?? "");
    const override = options.overrides?.(path, request);
    if (override !== undefined) return override;
    switch (path) {
      case "/api/config": return {json: options.config ?? localConfig};
      case "/api/session": {
        if (options.session) return options.session(bearer);
        const who = whoByToken.get(bearer);
        return who ? {json: sessions[who]} : {status: 401, json: {detail: "Invalid development token"}};
      }
      case "/api/presentation": return {json: presentation};
      case "/api/dashboard/kpis": return {json: {types: [], links: 0, awaiting_my_approval: 0}};
      case "/api/admin/org": return {json: {root: {id: "T0001", parent_id: null, label: "Head office Global Global (T0001)", department: "Head office", market: "Global", region: "Global", function: "read_approve", active_members: 2, version: 1, removed: false, remove_refusal: "The root Team can't be removed.", children: []}}};
      case "/api/conversations": return {json: []};
      case "/api/assistant/suggestions": return {json: {items: []}};
      case "/api/personal-ai/status": return {json: {enabled: true, connected: true, ready: false, model: "model-a", generation: "g1", error: null, effort: "high", supported_efforts: ["model_default", "high"], tested_effort: null, time_budget_seconds: 300, capability_registry_version: "v1", can_manage: false, connection_mode: "local", connection_console_url: null, asynchronous_tests: true, queued: 0, running: 0}};
      case "/api/entities/search": return {json: url.searchParams.get("q") === "tan" ? searchHits : {items: []}};
      case "/api/changes": return {json: {entries: [], cursor: "c:1", more: false}};
      case "/api/changes/stream": return {status: 503, json: {detail: "The change stream is unavailable"}};
      default: return undefined;
    }
  };
  return {reply, log};
}

export async function signIn(page: Page, token: string): Promise<void> {
  await page.getByLabel("Development token").fill(token);
  await page.getByRole("button", {name: "Sign in", exact: true}).click();
  await browserExpect(page.getByRole("navigation", {name: "Main navigation"}).or(page.getByRole("alert")).first())
    .toBeVisible();
}

export async function paneWidth(page: Page): Promise<number> {
  const box = await page.locator("#copilot-pane").boundingBox();
  return box?.width ?? 0;
}

export async function navigateTo(page: Page, url: string): Promise<void> {
  await page.evaluate(target => {
    window.history.pushState(null, "", target);
    window.dispatchEvent(new PopStateEvent("popstate"));
  }, url);
}

export async function settle(page: Page, ms = 100): Promise<void> {
  await page.evaluate(wait => new Promise(resolve => requestAnimationFrame(() => setTimeout(resolve, wait))), ms);
}

export async function storedPrefs(page: Page): Promise<Record<string, string>> {
  return page.evaluate(() => Object.fromEntries(Object.entries(localStorage).filter(([key]) => key.startsWith("ontograph:"))));
}

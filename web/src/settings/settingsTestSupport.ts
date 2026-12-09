import type {Request} from "@playwright/test";
import {sessions} from "../shell/shellTestSupport";
import {openPage, sourcePath} from "../test/browserBuild";
import type {Bundle, Opened, Reply} from "../test/browserBuild";
import {pluginTree} from "./settingsFixtures";

export const ADMIN_TOKEN = "synthetic-settings-admin-0000000000001";

const CONFIG = {auth_mode: "development", supabase_url: "", supabase_publishable_key: "", ai_available: false,
  deployment_profile: "local", connection_console_url: null, release_id: null};

export const pluginsEntry = `
  import {createRoot} from "react-dom/client";
  import {SessionContext} from "${sourcePath("api/session.ts")}";
  import {TooltipProvider} from "${sourcePath("ui/tooltip.tsx")}";
  import {AssistantPluginsSection} from "${sourcePath("settings/AssistantPlugins.tsx")}";
  import "${sourcePath("styles/app.css")}";
  const CONFIG = ${JSON.stringify(CONFIG)};
  const SESSION = ${JSON.stringify(sessions.localDeveloper)};
  const root = createRoot(document.getElementById("root"));
  window.showIdentity = (token, owner) => root.render(
    <SessionContext.Provider value={{config: CONFIG, token, session: SESSION, signOut() {}, refresh() {}}}>
      <TooltipProvider><AssistantPluginsSection owner={owner} /></TooltipProvider>
    </SessionContext.Provider>);
  window.hideSettings = () => root.render(null);
  window.showIdentity(${JSON.stringify(ADMIN_TOKEN)}, true);`;

export function openPlugins(code: Bundle, reply: (path: string, request: Request) => Reply | Promise<Reply>): Promise<Opened> {
  return openPage(code, reply, {colorScheme: "dark"});
}

export type PersonalStatusJson = Readonly<Record<string, unknown>>;

export const adminStatus: PersonalStatusJson = {enabled: true, connected: true, ready: true, model: "model-a",
  generation: "g1", error: null, effort: "high", supported_efforts: ["model_default", "high"], tested_effort: "high",
  time_budget_seconds: 300, capability_registry_version: "v1", provider: "ChatGPT (Sign in with ChatGPT)",
  allowance_used: 2, allowance_limit: 20, can_manage: true, connection_mode: "local", connection_console_url: null,
  asynchronous_tests: true, queued: 0, running: 0, paused_reason: null};

export const adminModels = [
  {slug: "model-a", display_name: "Model A", supported_efforts: ["model_default", "high"]},
  {slug: "model-b", display_name: "Model B", supported_efforts: ["model_default", "high"]},
];

const workspace = {meta: {title: "Ontograph", description: "", synthetic: true, version: 1},
  proposals: [], tasks: [], notes: [], audit: [], evidence: [], ontology: null};

export type SettingsLog = {readonly reads: string[]};

export function settingsApi(options: {readonly status?: () => PersonalStatusJson; readonly plugins?: () => unknown} = {}) {
  const log: SettingsLog = {reads: []};
  const overrides = (path: string, request: Request): Reply | undefined => {
    if (path.startsWith("/api/personal-ai/") && request.method() === "GET") log.reads.push(path);
    switch (path) {
      case "/api/personal-ai/status": return {json: options.status?.() ?? adminStatus};
      case "/api/personal-ai/models": return {json: adminModels};
      case "/api/personal-ai/admin/events": return {json: []};
      case "/api/personal-ai/admin/usage": return {json: {today: [], last_7_days: []}};
      case "/api/personal-ai/plugins": return {json: options.plugins?.() ?? pluginTree};
      case "/api/workspace": return {json: workspace};
      case "/api/review/queue": return {json: {tab: "awaiting", items: [], next_offset: null}};
      default: return undefined;
    }
  };
  return {overrides, log};
}

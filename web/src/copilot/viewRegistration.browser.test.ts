import {expect as browserExpect} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {navigateTo, signIn, tokens} from "../shell/shellTestSupport";
import {openPage} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";
import {copilotApi, copilotBundle, pane} from "./copilotTestSupport";
import {viewContextSchema} from "./viewContextContract";
import type {ViewKind} from "./viewContextContract";

const routes: readonly (readonly [url: string, view: ViewKind])[] = [
  ["/", "dashboard"],
  ["/entities?type=person", "entities.list"],
  ["/entities/compare?ids=a,b", "entities.compare"],
  ["/entities/person/p1", "entities.detail"],
  ["/graph", "graph"],
  ["/review", "review"],
  ["/sources", "sources"],
  ["/sources/E1", "sources.detail"],
  ["/data", "data"],
  ["/insights", "insights"],
  ["/hypotheses", "hypotheses"],
  ["/automation", "automation"],
  ["/schema", "schema"],
  ["/admin/org", "admin.org"],
  ["/admin/users", "admin.users"],
  ["/admin/teams/T0003", "admin.team"],
  ["/settings/ai", "settings.ai"],
];

function personalAI(path: string): Reply | undefined {
  switch (path) {
    case "/api/personal-ai/status": return {json: {enabled: true, connected: true, ready: false, model: "model-a",
      generation: "g1", error: null, effort: "high", supported_efforts: ["model_default", "high"], tested_effort: null,
      time_budget_seconds: 300, capability_registry_version: "v1", can_manage: true, connection_mode: "local",
      connection_console_url: null, asynchronous_tests: true, queued: 0, running: 0}};
    case "/api/personal-ai/models": return {json: [{slug: "model-a", display_name: "Model A",
      supported_efforts: ["model_default", "high"]}]};
    case "/api/personal-ai/admin/events": return {json: []};
    case "/api/personal-ai/admin/usage": return {json: {today: [], last_7_days: []}};
    case "/api/personal-ai/plugins": return {json: {profile: "default", description: "", prompt_version: "personal-analyst-v13",
      modes: [], tools: [], plugins: [], disabled: []}};
    default: return undefined;
  }
}

function entityScreens(path: string): Reply | undefined {
  if (path === "/api/entities/query") return {json: {items: [], total: 0, page: 1, per_page: 25}};
  if (path === "/api/objects/compare-many") return {status: 404, json: {detail: "Object not found"}};
  return undefined;
}

function entityDetail(path: string): Reply | undefined {
  if (path === "/api/objects/p1") return {json: {object: {id: "p1", type_id: "person", name: "Entity 360", version: 1,
    properties: {}}, definition: {id: "person", label: "Person", properties: []}, assertions: [], source_labels: {}}};
  if (path === "/api/objects/p1/timeline") return {json: {items: [], truncated: false}};
  return undefined;
}

function graphScreen(path: string): Reply | undefined {
  if (path === "/api/graph/views") return {json: []};
  return undefined;
}

function reviewScreen(path: string): Reply | undefined {
  if (path === "/api/review/queue") return {json: {tab: "awaiting", items: [], next_offset: null}};
  if (path === "/api/workspace") return {json: {meta: {title: "Ontograph", description: "", synthetic: true, version: 1},
    proposals: [], tasks: [], notes: [], audit: [], evidence: [], ontology: null}};
  return undefined;
}

function sourceScreens(path: string): Reply | undefined {
  if (path === "/api/sources") return {json: {items: [], total: 0, page: 1, per_page: 25}};
  if (path === "/api/sources/E1") return {json: {id: "E1", title: "Source document", kind: "text", content: "",
    occurred_at: "", locator: "lines 1-end", version: 1, sha256: "", file_sha256: "", entity_ids: [],
    data_source_id: "", source_label: ""}};
  return undefined;
}

function dataScreens(path: string): Reply | undefined {
  if (path === "/api/operations") return {json: []};
  if (path === "/api/types") return {json: {object_types: [], link_types: [], value_types: [], interfaces: []}};
  return undefined;
}

function insightsScreens(path: string): Reply | undefined {
  if (path === "/api/summaries" || path === "/api/datasets" || path === "/api/dashboards") return {json: []};
  return undefined;
}

function automationScreens(path: string): Reply | undefined {
  if (path === "/api/triggers" || path === "/api/action-types") return {json: []};
  return undefined;
}

function adminScreens(path: string): Reply | undefined {
  const team = (id: string, parent: string | null, department: string, market: string, region: string) => ({id,
    parent_id: parent, label: `${department} ${market} ${region} (${id})`, department, market, region, function: "read",
    active_members: 0, version: 1, removed: false, remove_refusal: parent === null ? "The root Team can't be removed." : null});
  const intel = team("T0003", "T0001", "Intel unit", "Singapore", "APAC");
  if (path === "/api/admin/org") return {json: {root: {...team("T0001", null, "Head office", "Global", "Global"),
    children: [{...intel, children: []}]}}};
  if (path === "/api/admin/users") return {json: []};
  if (path === "/api/admin/teams/T0003/access") return {json: {team: intel, own_source: {id: "T0003", label: intel.label},
    sections: [{title: "External sources", items: []}, {title: "Teams", items: []}], access_version: 1}};
  if (path === "/api/admin/teams/T0003/warnings") return {json: []};
  return undefined;
}

const screenReplies: readonly ((path: string) => Reply | undefined)[] = [
  personalAI,
  entityScreens,
  entityDetail,
  graphScreen,
  reviewScreen,
  sourceScreens,
  dataScreens,
  insightsScreens,
  automationScreens,
  adminScreens,
];

function screenReply(path: string): Reply | undefined {
  for (const reply of screenReplies) { const answer = reply(path); if (answer) return answer; }
  return undefined;
}

let code: Bundle;
beforeAll(async () => { code = await copilotBundle(); }, 120000);

describe("the co-pilot view registration", () => {
  it("registers each screen's view and sends it to the co-pilot", async () => {
    // Given the local developer, a system admin and AI admin with a Team, signed in on the dashboard.
    const api = copilotApi({overrides: path => screenReply(path)});
    const {browser, page, errors} = await openPage(code, api.reply, {width: 1280, height: 800, colorScheme: "dark"});
    try {
      await signIn(page, tokens.localDeveloper);
      await browserExpect(pane(page)).toBeVisible();
      for (const [url, kind] of routes) {
        // When each screen is opened.
        if (url !== "/") await navigateTo(page, url);
        // Then the co-pilot asks for suggestions with that screen's view.
        const sent = () => api.backend.suggestionBodies.find(item => item.body.view.route === url)?.body.view;
        await browserExpect.poll(() => sent()?.view, {timeout: 10000, message: url}).toBe(kind);
        expect(viewContextSchema.safeParse(sent()).success, url).toBe(true);
      }
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 300000);
});

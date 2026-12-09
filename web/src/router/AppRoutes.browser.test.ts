import {expect as browserExpect, type Page} from "@playwright/test";
import {beforeAll, describe, expect, it} from "vitest";
import {appEntry, navigateTo, shellApi, signIn, tokens} from "../shell/shellTestSupport";
import type {Who} from "../shell/shellTestSupport";
import {bundle, openPage} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";

const NO_TEAM = "Ask a system admin to assign you to a Team.";
const screens: readonly (readonly [url: string, heading: string, badge: string])[] = [
  ["/", "Dashboard", "Dashboard"],
  ["/entities?type=person", "Entities", "Entities"],
  ["/entities/compare?ids=a,b", "Compare", "Compare · 2 entities"],
  ["/entities/person/p1", "Entity 360", "Entity"],
  ["/graph", "Graph", "Graph"],
  ["/review", "Review", "Review"],
  ["/sources", "Sources", "Sources"],
  ["/sources/E1", "Source document", "Source document"],
  ["/data", "Data", "Data"],
  ["/insights", "Summaries & dashboards", "Summaries & dashboards"],
  ["/hypotheses", "Hypotheses", "Hypotheses"],
  ["/automation", "Automation", "Automation"],
  ["/schema", "Schema", "Schema"],
  ["/admin/org", "Org chart", "Org chart"],
  ["/admin/users", "Users", "Users"],
  ["/admin/teams/T0003", "Team setup", "Team setup"],
  ["/settings/ai", "Organisation AI", "Organisation AI"],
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
beforeAll(async () => { code = await bundle(appEntry); }, 60000);

async function open(who: Who) {
  const api = shellApi({overrides: screenReply});
  const opened = await openPage(code, api.reply);
  await signIn(opened.page, tokens[who]);
  await browserExpect(opened.page.getByRole("navigation", {name: "Main navigation"})).toBeVisible();
  return {...opened, log: api.log};
}

const h1 = (page: Page, name: string) => page.getByRole("heading", {level: 1, name, exact: true});
const notFound = async (page: Page) => {
  await browserExpect(h1(page, "Not found")).toBeVisible();
  await browserExpect(page.getByText("There is no page at this address, or you can't open it.")).toBeVisible();
  await browserExpect(page.getByRole("link", {name: "Go to the dashboard"})).toHaveAttribute("href", "/");
};

describe("the app routes", () => {
  it("renders every D4 route's stub heading through its lazy module and registers its view", async () => {
    // Given the local developer, a system admin and AI admin with a Team.
    const {browser, page, errors} = await open("localDeveloper");
    const badge = page.locator('[aria-label^="Co-pilot context: "]');
    try {
      for (const [url, heading, label] of screens) {
        // When each D4 route is opened.
        await navigateTo(page, url);
        // Then its screen heading shows and the co-pilot badge names its view.
        if (url === "/settings/ai") {
          await browserExpect(page.getByRole("heading", {level: 2, name: heading, exact: true})).toBeVisible();
        } else {
          await browserExpect(h1(page, heading)).toBeVisible();
        }
        await browserExpect(badge).toHaveText(label, {timeout: 2000});
        expect(new URL(page.url()).pathname + new URL(page.url()).search).toBe(url);
      }
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 60000);

  it("shows Not found for unknown paths", async () => {
    // Given the local developer signed in.
    const {browser, page, errors} = await open("localDeveloper");
    try {
      for (const url of ["/nope", "/entities/person", "/admin"]) {
        // When a path outside D4 is opened.
        await navigateTo(page, url);
        // Then the Not found page shows.
        await notFound(page);
      }
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("shows Not found to non-admins on admin routes and to non-AI-admins on Organisation AI", async () => {
    // Given ana, who is neither a system admin nor an AI admin.
    const {browser, page, errors, log} = await open("ana");
    try {
      for (const url of ["/admin/org", "/admin/users", "/admin/teams/T0003", "/settings/ai"]) {
        // When she opens an admin or AI admin route.
        await navigateTo(page, url);
        // Then she sees Not found and no admin screen.
        await notFound(page);
        await browserExpect(page.getByRole("heading", {name: "Organisation AI"})).toHaveCount(0);
      }
      expect(log.paths.filter(path => path.startsWith("/api/personal-ai/") && path !== "/api/personal-ai/status")).toEqual([]);
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);

  it("sends a Team-less admin from the dashboard to the org chart and shows the Team notice elsewhere", async () => {
    // Given zoe, a system admin without a Team, signed in at the root.
    const {browser, page, errors} = await open("zoe");
    try {
      // Then she lands on the org chart.
      await browserExpect(h1(page, "Org chart")).toBeVisible();
      expect(new URL(page.url()).pathname).toBe("/admin/org");
      // When she opens a Team screen.
      await navigateTo(page, "/graph");
      // Then the Team notice shows in place of the screen.
      await browserExpect(page.getByRole("alert")).toHaveText(NO_TEAM);
      await browserExpect(h1(page, "Graph")).toHaveCount(0);
      // When she opens the root again.
      await navigateTo(page, "/");
      // Then she is sent back to the org chart, replacing the history entry.
      await browserExpect(h1(page, "Org chart")).toBeVisible();
      expect(new URL(page.url()).pathname).toBe("/admin/org");
      expect(errors).toEqual([]);
    } finally { await browser.close(); }
  }, 30000);
});

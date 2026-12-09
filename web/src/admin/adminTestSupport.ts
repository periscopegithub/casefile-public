import {expect as browserExpect, type Locator, type Page, type Request} from "@playwright/test";
import {localConfig, sessions, tokens} from "../shell/shellTestSupport";
import {openPage, sourcePath} from "../test/browserBuild";
import type {Bundle, Opened, Reply, Sent} from "../test/browserBuild";
import {SEEDS, d16Chart, d16Users, defaultAccesses, defaultPreviews, defaultWarnings} from "./adminFixtures";
import type {Json} from "./adminFixtures";

// Contract D-30 and D-39: this harness imports no web/src/admin production module and mounts no change feed.
const ADMIN_TOKENS = {localDeveloper: tokens.localDeveloper, zoe: tokens.zoe};
const ADMIN_SESSIONS = {localDeveloper: sessions.localDeveloper, zoe: sessions.zoe};

export const adminEntry = `
  import {StrictMode} from "react";
  import {createRoot} from "react-dom/client";
  import {BrowserRouter, Route, Routes, useLocation} from "react-router";
  import {Toaster} from "sonner";
  import {SessionContext} from "${sourcePath("api/session.ts")}";
  import {ViewContextProvider, useCurrentView} from "${sourcePath("copilot/viewContext.tsx")}";
  import {TooltipProvider} from "${sourcePath("ui/tooltip.tsx")}";
  import {OrgChart} from "${sourcePath("admin/OrgChart.tsx")}";
  import {UsersAdmin} from "${sourcePath("admin/UsersAdmin.tsx")}";
  import {TeamSetup} from "${sourcePath("admin/TeamSetup.tsx")}";
  import "${sourcePath("styles/app.css")}";
  const CONFIG = ${JSON.stringify(localConfig)};
  const TOKENS = ${JSON.stringify(ADMIN_TOKENS)};
  const SESSIONS = ${JSON.stringify(ADMIN_SESSIONS)};
  const query = window.location.search.replace(/^\\?/, "").split("&").filter(part => part !== "");
  const asked = query.find(part => part.startsWith("as="))?.slice(3) ?? "localDeveloper";
  const who = Object.hasOwn(TOKENS, asked) ? asked : "localDeveloper";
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
      <BrowserRouter><ViewContextProvider><TooltipProvider>
        <Routes>
          <Route path="/admin/org" element={<OrgChart />} />
          <Route path="/admin/users" element={<UsersAdmin />} />
          <Route path="/admin/teams/:teamId" element={<TeamSetup />} />
          <Route path="/" element={<h1>Dashboard stub</h1>} />
        </Routes>
        <Probe />
        <Toaster theme="dark" />
      </TooltipProvider></ViewContextProvider></BrowserRouter>
    </SessionContext.Provider>;
  }
  createRoot(document.getElementById("root")).render(<StrictMode><Harness /></StrictMode>);`;

export type AdminApiOptions = {
  readonly chart?: Json;
  readonly users?: readonly Json[];
  readonly accesses?: Readonly<Record<string, Json>>;
  readonly warnings?: Readonly<Record<string, readonly string[]>>;
  readonly previews?: Readonly<Record<string, Json>>;
  readonly refuse?: (method: string, path: string, body: Json | null) => Reply | undefined;
  readonly bumpAccess?: string;
};

export type AdminState = {
  readonly chart: {root: Json};
  readonly users: Json[];
  readonly accesses: Record<string, Json>;
  bumped: boolean;
};

const NO_TEAM = "That Team doesn't exist.";
const TEAM_CHANGED = "Someone changed this Team; reload.";
const ACCESS_CHANGED = "Someone changed this Team's access; reload.";
const REMOVED_LOCKED = "A removed Team can't be changed.";

const clone = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T;
const detail = (status: number, sentence: string): Reply => ({status, json: {detail: sentence}});
const text = (value: unknown) => String(value);
const childrenOf = (team: Json) => team.children as Json[];

function compareD6(a: Json, b: Json): number {
  const key = (team: Json) => [text(team.region).toLowerCase(), text(team.market).toLowerCase(),
    text(team.department).toLowerCase()];
  const [left, right] = [key(a), key(b)];
  for (const [index, value] of left.entries()) {
    const other = right[index] ?? "";
    if (value !== other) return value < other ? -1 : 1;
  }
  const [idA, idB] = [text(a.id), text(b.id)];
  if (idA.length !== idB.length) return idA.length - idB.length;
  return idA === idB ? 0 : idA < idB ? -1 : 1;
}

function allTeams(root: Json): Json[] {
  return [root, ...childrenOf(root).flatMap(allTeams)];
}

function strip(team: Json): Json {
  const {children: _children, ...view} = team;
  return view;
}

function labelOf(team: Json): string {
  const label = `${text(team.department)} ${text(team.market)} ${text(team.region)} (${text(team.id)})`;
  return team.removed ? `${label} (removed)` : label;
}

function insertSorted(siblings: Json[], team: Json): void {
  const index = siblings.findIndex(sibling => compareD6(team, sibling) < 0);
  siblings.splice(index === -1 ? siblings.length : index, 0, team);
}

export function adminApi(options: AdminApiOptions = {}): {
  readonly reply: (path: string, request: Request) => Reply;
  readonly state: AdminState;
} {
  const state: AdminState = {
    chart: clone((options.chart ?? d16Chart) as {root: Json}),
    users: clone([...(options.users ?? d16Users)]),
    accesses: clone({...defaultAccesses, ...options.accesses}),
    bumped: false,
  };
  const previews = {...defaultPreviews, ...options.previews};
  const warnings = {...defaultWarnings, ...options.warnings};

  const find = (teamId: string) => allTeams(state.chart.root).find(team => team.id === teamId) ?? null;
  const parentOf = (teamId: string) =>
    allTeams(state.chart.root).find(team => childrenOf(team).some(child => child.id === teamId)) ?? null;

  const accessOf = (teamId: string): Json => {
    const stored = state.accesses[teamId];
    if (stored) return stored;
    const team = find(teamId) as Json;
    const others = allTeams(state.chart.root).filter(other => other.id !== teamId).sort(compareD6);
    const generated: Json = {team: strip(team), own_source: {id: team.id, label: team.label}, sections: [
      {title: "External sources", items: SEEDS.map(source => ({...source, checked: false}))},
      {title: "Teams", items: others.map(other => ({id: other.id, label: other.label, checked: false}))},
    ], access_version: 1};
    state.accesses[teamId] = generated;
    return generated;
  };

  const retick = (view: Json, ticked: (id: string, was: boolean) => boolean, version: number): Json => ({
    ...view, access_version: version,
    sections: (view.sections as Json[]).map(section => ({...section,
      items: (section.items as Json[]).map(item => ({...item, checked: ticked(text(item.id), item.checked === true)}))})),
  });

  const createTeam = (body: Json): Reply => {
    const parent = find(text(body.parent_id));
    if (!parent) return detail(422, "The new parent Team doesn't exist.");
    if (parent.removed) return detail(422, "A Team can't be added under a removed Team.");
    const highest = Math.max(...allTeams(state.chart.root).map(team => Number(text(team.id).slice(1))));
    const team: Json = {id: `T${String(highest + 1).padStart(4, "0")}`, parent_id: parent.id, label: "",
      department: body.department, market: body.market, region: body.region, function: body.function,
      active_members: 0, version: 1, removed: false, remove_refusal: null, children: []};
    team.label = labelOf(team);
    insertSorted(childrenOf(parent), team);
    return {status: 201, json: strip(team)};
  };

  const updateTeam = (teamId: string, body: Json): Reply => {
    const team = find(teamId);
    if (!team) return detail(404, NO_TEAM);
    if (body.expected_version !== team.version) return detail(409, TEAM_CHANGED);
    if (team.removed) return detail(422, REMOVED_LOCKED);
    for (const field of ["department", "market", "region", "function"]) {
      if (field in body) team[field] = body[field];
    }
    if ("parent_id" in body && body.parent_id !== team.parent_id) {
      const target = find(text(body.parent_id));
      if (!target) return detail(422, "The new parent Team doesn't exist.");
      const old = parentOf(teamId) as Json;
      old.children = childrenOf(old).filter(child => child.id !== teamId);
      team.parent_id = target.id;
      insertSorted(childrenOf(target), team);
    }
    team.label = labelOf(team);
    team.version = Number(team.version) + 1;
    const parent = parentOf(teamId);
    if (parent) parent.children = childrenOf(parent).sort(compareD6);
    const stored = state.accesses[teamId];
    if (stored) state.accesses[teamId] = {...stored, team: strip(team)};
    return {json: strip(team)};
  };

  const removeTeam = (teamId: string, request: Request): Reply => {
    const team = find(teamId);
    if (!team) return detail(404, NO_TEAM);
    const raw = new URL(request.url()).searchParams.get("expected_version");
    if (raw === null || !/^-?\d+$/.test(raw)) return detail(422, "expected_version is required.");
    if (Number(raw) !== team.version) return detail(409, TEAM_CHANGED);
    if (team.remove_refusal !== null) return detail(422, text(team.remove_refusal));
    team.removed = true;
    team.label = labelOf(team);
    team.remove_refusal = "That Team is already removed.";
    team.version = Number(team.version) + 1;
    return {json: strip(team)};
  };

  const setAccess = (teamId: string, body: Json): Reply => {
    if (!find(teamId)) return detail(404, NO_TEAM);
    if (options.bumpAccess === teamId && !state.bumped) {
      state.bumped = true;
      const view = accessOf(teamId);
      state.accesses[teamId] = retick(view, (id, was) => id === "seed-spf" ? false : was,
        Number(view.access_version) + 1);
    }
    const view = accessOf(teamId);
    if (body.expected_access_version !== view.access_version) return detail(409, ACCESS_CHANGED);
    if ((view.team as Json).removed) return detail(422, REMOVED_LOCKED);
    const chosen = new Set((body.source_ids as unknown[]).map(text));
    const saved = retick(view, id => chosen.has(id), Number(view.access_version) + 1);
    state.accesses[teamId] = saved;
    return {json: saved};
  };

  const replicate = (teamId: string, body: Json): Reply => {
    if (!find(teamId)) return detail(404, NO_TEAM);
    const preview = previews[`${teamId}:${text(body.mode)}`];
    if (preview) return {json: preview};
    return detail(422, body.mode === "parent" ? "This Team has no parent." : "This Team has no Teams below it.");
  };

  const teamOf = (teamId: unknown): Json | null | "missing" => {
    if (teamId === null || teamId === undefined) return null;
    const team = find(text(teamId));
    return team ? {id: team.id, label: team.label, removed: team.removed} : "missing";
  };

  const createUser = (body: Json): Reply => {
    if (state.users.some(user => user.staff_id === body.staff_id)) return detail(409, "That staff id is already in use.");
    const team = teamOf(body.team_id);
    if (team === "missing") return detail(422, NO_TEAM);
    const user: Json = {staff_id: body.staff_id, display_name: body.display_name, sign_in_email: body.sign_in_email,
      team, is_admin: body.is_admin, active: true, version: 1};
    state.users.push(user);
    state.users.sort((a, b) => text(a.staff_id).toUpperCase() < text(b.staff_id).toUpperCase() ? -1 : 1);
    return {status: 201, json: user};
  };

  const updateUser = (staffId: string, body: Json): Reply => {
    const user = state.users.find(candidate => candidate.staff_id === staffId);
    if (!user) return detail(404, "That user doesn't exist.");
    if (body.expected_version !== user.version) return detail(409, "Someone changed this user; reload.");
    for (const field of ["display_name", "sign_in_email", "is_admin", "active"]) {
      if (field in body) user[field] = body[field];
    }
    if ("team_id" in body) {
      const team = teamOf(body.team_id);
      if (team === "missing") return detail(422, NO_TEAM);
      user.team = team;
    }
    user.version = Number(user.version) + 1;
    return {json: user};
  };

  const reply = (path: string, request: Request): Reply => {
    const method = request.method();
    const body = method === "GET" || !request.postData() ? null : request.postDataJSON() as Json;
    if (method !== "GET") {
      const refused = options.refuse?.(method, path, body);
      if (refused !== undefined) return refused;
    }
    if (path === "/api/admin/org" && method === "GET") return {json: state.chart};
    if (path === "/api/admin/users") {
      if (method === "GET") return {json: state.users};
      if (method === "POST") return createUser(body ?? {});
    }
    if (path === "/api/admin/teams" && method === "POST") return createTeam(body ?? {});
    const user = /^\/api\/admin\/users\/([^/]+)$/.exec(path);
    if (user && method === "PATCH") return updateUser(decodeURIComponent(user[1] ?? ""), body ?? {});
    const match = /^\/api\/admin\/teams\/([^/]+)(\/access|\/access\/replicate|\/warnings)?$/.exec(path);
    if (!match) return undefined;
    const teamId = decodeURIComponent(match[1] ?? "");
    const route = `${method} ${match[2] ?? ""}`;
    switch (route) {
      case "PATCH ": return updateTeam(teamId, body ?? {});
      case "DELETE ": return removeTeam(teamId, request);
      case "GET /access": return find(teamId) ? {json: accessOf(teamId)} : detail(404, NO_TEAM);
      case "PUT /access": return setAccess(teamId, body ?? {});
      case "POST /access/replicate": return replicate(teamId, body ?? {});
      case "GET /warnings": return find(teamId) ? {json: warnings[teamId] ?? []} : detail(404, NO_TEAM);
      default: return undefined;
    }
  };
  return {reply, state};
}

export async function openAdmin(code: Bundle, path: string, options: AdminApiOptions = {})
  : Promise<Opened & {readonly state: AdminState}> {
  const api = adminApi(options);
  const opened = await openPage(code, api.reply, {path, colorScheme: "dark"});
  return {...opened, state: api.state};
}

const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

export async function viewProbe(page: Page): Promise<unknown> {
  const started = Date.now();
  for (;;) {
    const view = JSON.parse(await page.locator("#view-probe").textContent() ?? "null") as unknown;
    if (view !== null) return view;
    if (Date.now() - started > 5000) return null;
    await sleep(100);
  }
}

export function adminSnapshot(view: string, title: string, route: string, focus: string | null, query = ""): unknown {
  return {view, title, route, type_id: null, query, sort: null, order: null, page: 1, object_ids: [],
    focus_id: focus, selection_ids: [], graph: null};
}

export function nonGets(sent: readonly Sent[]): Sent[] {
  return sent.filter(item => item.method !== "GET");
}

export function requested(opened: Opened, pathname: string): number {
  return opened.requests.filter(url => new URL(url).pathname === pathname).length;
}

export async function expectGated(page: Page, scope: Locator, name: string, reason: string): Promise<void> {
  const button = scope.getByRole("button", {name, exact: true});
  await browserExpect(button).toHaveAttribute("aria-disabled", "true");
  await button.hover();
  await browserExpect(page.locator('[data-slot="tooltip-content"]')).toHaveText(reason);
  await button.click({force: true});
  await page.mouse.move(0, 0);
  await browserExpect(page.locator('[data-slot="tooltip-content"]')).toHaveCount(0);
}

const GATED_ONLY = new Set(["cursor-not-allowed", "opacity-50"]);

async function classesOf(button: Locator, skip: ReadonlySet<string>): Promise<string[]> {
  const value = (await button.getAttribute("class")) ?? "";
  return value.split(/\s+/).filter(name => name !== "" && !skip.has(name)).sort();
}

export async function expectSameLook(gated: Locator, enabled: Locator): Promise<void> {
  const want = await classesOf(enabled, new Set());
  browserExpect(want.length).toBeGreaterThan(0);
  browserExpect(await classesOf(gated, GATED_ONLY)).toEqual(want);
}

export function treeItem(page: Page, label: string): Locator {
  return page.getByRole("tree", {name: "Org chart"}).getByRole("link", {name: label, exact: true})
    .locator("xpath=ancestor::*[@role='treeitem'][1]");
}

export async function treeOrder(page: Page): Promise<string[]> {
  return page.getByRole("tree", {name: "Org chart"}).getByRole("treeitem")
    .evaluateAll(items => items.map(item => `${item.querySelector("a")?.textContent ?? ""}:${item.getAttribute("aria-level") ?? ""}`));
}

export function toast(page: Page, sentence: string): Locator {
  return page.locator("[data-sonner-toast]").filter({hasText: sentence});
}

export function dialog(page: Page, title: string): Locator {
  return page.getByRole("dialog", {name: title, exact: true});
}

export type Box = {readonly label: string; readonly checked: boolean};

export async function checkboxes(page: Page): Promise<Box[]> {
  const boxes = page.getByRole("checkbox");
  const found: Box[] = [];
  for (let index = 0; index < await boxes.count(); index++) {
    const box = boxes.nth(index);
    found.push({label: await box.getAttribute("aria-label") ?? "", checked: await box.isChecked()});
  }
  return found;
}

export async function tickedLabels(page: Page): Promise<string[]> {
  return (await checkboxes(page)).filter(box => box.checked).map(box => box.label);
}

import {expect as browserExpect, type Request} from "@playwright/test";
import {
  HIGHER, SELF, authorEligibility, bodyOf, commonReply, definitionsEntry, definitionsPath, settleDefinitions, whoOf,
} from "../automation/automationTestSupport";
import type {DefinitionsLog, DefinitionsWho} from "../automation/automationTestSupport";
import {ANA_LABEL} from "../dashboard/screensTestSupport";
import {openPage} from "../test/browserBuild";
import type {Bundle, Reply} from "../test/browserBuild";
import {actionTypesJson, previewJson, shipmentChangeJson, shipmentV1, typeRegistryJson} from "./schemaFixtures";

// Contract §4.0: this harness imports no web/src/schema production module; the fixtures it sends are plain JSON.
export {HIGHER, SELF, UUID, definitionsLocation, posts, snapshot, viewProbe} from "../automation/automationTestSupport";
export type {DefinitionsLog} from "../automation/automationTestSupport";

export const schemaEntry = definitionsEntry("/schema", {file: "schema/SchemaPage.tsx", name: "SchemaPage"});

type Json = Record<string, unknown>;
const AT = "2026-11-24T08:00:00+00:00";
const clone = <T>(value: T): T => structuredClone(value);

export const TYPE_CHANGE_ID = "tc1";
export const TYPE_CHANGE_TITLE = "Change Shipment to v2";

type QueueItem = {readonly kind: "proposal" | "type_change"; readonly id: string; readonly title: string;
  readonly proposer: {readonly staff_id: string; readonly team_label: string}; readonly created_at: string;
  readonly can_approve: boolean; readonly reason: string | null};

export function fillerItems(n: number): QueueItem[] {
  return Array.from({length: n}, (_, index) => ({kind: "proposal", id: `q${index + 1}`, title: `Proposal ${index + 1}`,
    proposer: {staff_id: "ben", team_label: "Narcotics Singapore APAC (T0002)"}, created_at: AT, can_approve: false,
    reason: HIGHER}));
}

function typeChangeItem(who: DefinitionsWho): QueueItem {
  const decision = authorEligibility("ana", who) as {json: {can_approve: boolean; reason: string | null}};
  return {kind: "type_change", id: TYPE_CHANGE_ID, title: TYPE_CHANGE_TITLE,
    proposer: {staff_id: "ana", team_label: ANA_LABEL}, created_at: AT, ...decision.json};
}

export type SchemaState = {
  types: Json;
  versions: Record<string, unknown[]>;
  fillers: number;
  pending: boolean;
  actionTypes: Json[];
  actionAuthors: Record<string, string>;
  actionLog: Record<string, unknown[]>;
};

export type SchemaLog = DefinitionsLog & {readonly queues: URLSearchParams[]};

type SchemaOptions = {
  readonly state?: Partial<SchemaState>;
  readonly propose?: (body: Json) => Reply | undefined;
  readonly saveAction?: (id: string, body: Json) => Reply | undefined;
  readonly stream?: () => Reply | Promise<Reply>;
};

const never = () => new Promise<Reply>(() => undefined);
const notFound = (detail: string): Reply => ({status: 404, json: {detail}});

export const QUEUE_LIMIT = 100;

export function schemaApi(options: SchemaOptions = {}): {
  readonly reply: (path: string, request: Request) => Reply | Promise<Reply>; readonly log: SchemaLog;
  readonly state: SchemaState;
} {
  const state: SchemaState = {types: clone(typeRegistryJson) as Json, versions: {"object/shipment": [shipmentV1]},
    fillers: 0, pending: true, actionTypes: clone(actionTypesJson) as Json[],
    actionAuthors: {"record_employment:1": "gil", "record_employment:2": "ana"},
    actionLog: {record_employment: [{id: "p7", title: "Hire Ada", action_version: 1, status: "approved",
      proposed_by: "ana", reviewed_by: "ben"}]}, ...options.state};
  const log: SchemaLog = {gets: [], sent: [], queues: []};
  const stream = options.stream ?? never;
  let serial = 0;
  const actionOf = (id: string) => state.actionTypes.find(item => (item.definition as Json).id === id);

  function queue(who: DefinitionsWho, offset: number, limit: number): Reply {
    const items = [...fillerItems(state.fillers), ...(state.pending ? [typeChangeItem(who)] : [])];
    const page = items.slice(offset, offset + limit);
    return {json: {tab: "all", items: page, next_offset: offset + limit < items.length ? offset + limit : null}};
  }

  function workspace(): Reply {
    const proposals = state.pending ? [{id: TYPE_CHANGE_ID, title: TYPE_CHANGE_TITLE, action: "change_type",
      status: "pending", proposed_by: "ana", proposed_at: AT, target_id: "", other_id: "", evidence_ids: [],
      changes: {objects: [], links: [], retire: [], tasks: [], type_change: shipmentChangeJson}}] : [];
    return {json: {meta: {title: "Ontograph", description: "", synthetic: true, version: 7}, tasks: [], proposals}};
  }

  function actionRoute(method: string, parts: readonly string[], who: DefinitionsWho, body: Json): Reply | undefined {
    const [id = "", family, version, action] = parts;
    const found = actionOf(id);
    if (method === "POST" && family === "versions" && version === undefined) {
      const refused = options.saveAction?.(id, body);
      if (refused) return refused;
      const posted = body.definition as Json;
      const parameters = ((posted.parameters ?? []) as Json[]).map(parameter =>
        ({required: true, max_length: 500, object_types: [], link_types: [], ...parameter}));
      const definition = {...posted, parameters, version: found ? Number(found.latest_version) + 1 : 1};
      state.actionAuthors[`${id}:${String(definition.version)}`] = who;
      if (found) Object.assign(found, {draft: definition, latest_version: definition.version});
      else state.actionTypes.push({definition, draft: null, builtin: false, active_version: null, latest_version: 1});
      return {status: 201, json: definition};
    }
    if (!found) return notFound("Action type not found");
    if (method === "GET" && family === "versions" && action === "approval") {
      const author = state.actionAuthors[`${id}:${version ?? ""}`];
      return author === undefined ? notFound("Action type version not found") : authorEligibility(author, who);
    }
    if (method === "POST" && family === "activation") {
      const asked = body.version === null ? Number(found.active_version) : Number(body.version);
      const author = state.actionAuthors[`${id}:${String(asked)}`] ?? "";
      if (author === who) return {status: 403, json: {detail: SELF}};
      if (who !== "ben") return {status: 403, json: {detail: HIGHER}};
      const draft = found.draft as Json | null;
      Object.assign(found, body.version === null ? {active_version: null}
        : {active_version: asked, ...(draft && asked === found.latest_version ? {definition: draft, draft: null} : {})});
      return {json: found};
    }
    if (method === "GET" && family === "log") return {json: state.actionLog[id] ?? []};
    return undefined;
  }

  const reply = (path: string, request: Request): Reply | Promise<Reply> => {
    const method = request.method(), url = new URL(request.url()), who = whoOf(request);
    if (method === "GET") {
      if (path.startsWith("/api/")) log.gets.push(path + url.search);
    } else {
      log.sent.push({method, path, body: bodyOf(request)});
    }
    const common = commonReply(path, method, stream);
    if (common) return common;
    const parts = path.split("/").slice(2).map(decodeURIComponent);
    const body = (method === "GET" ? null : bodyOf(request)) as Json;
    if (method === "GET" && path === "/api/workspace") return workspace();
    if (method === "GET" && path === "/api/types") return {json: state.types};
    if (method === "GET" && parts[0] === "types" && parts[3] === "versions") {
      return {json: state.versions[`${parts[1] ?? ""}/${parts[2] ?? ""}`] ?? []};
    }
    if (method === "POST" && path === "/api/types/preview") return {json: previewJson};
    if (method === "POST" && path === "/api/proposals") {
      serial += 1;
      return options.propose?.(body) ?? {json: {id: `p${serial + 10}`, status: "pending"}};
    }
    if (method === "GET" && path === "/api/review/queue") {
      log.queues.push(url.searchParams);
      return queue(who, Number(url.searchParams.get("offset") ?? "0"), Number(url.searchParams.get("limit") ?? "50"));
    }
    const decision = /^\/api\/proposals\/([^/]+)\/review$/.exec(path);
    if (method === "POST" && decision?.[1]) {
      if (decodeURIComponent(decision[1]) !== TYPE_CHANGE_ID) return notFound("Proposal not found");
      if (who !== "ben") return {status: 403, json: {detail: who === "ana" ? SELF : HIGHER}};
      state.pending = false;
      return {json: {id: TYPE_CHANGE_ID, status: (body as {decision?: string}).decision ?? "approved"}};
    }
    if (method === "GET" && path === "/api/action-types") return {json: state.actionTypes};
    if (parts[0] === "action-types") return actionRoute(method, parts.slice(1), who, body);
    return undefined;
  };
  return {reply, log, state};
}

export async function openSchema(code: Bundle, path: string, who: DefinitionsWho = "ana", options: SchemaOptions = {}) {
  const api = schemaApi(options);
  const opened = await openPage(code, api.reply, {path: definitionsPath(path, who), width: 1280, height: 800,
    colorScheme: "dark"});
  try {
    await browserExpect(opened.page.getByRole("heading", {level: 1, name: "Schema", exact: true}))
      .toBeVisible({timeout: 5000});
    await settleDefinitions(api.log);
  } catch (cause) {
    await opened.browser.close();
    throw cause;
  }
  return {...opened, log: api.log, state: api.state};
}

import { z } from "zod";

export const VIEW_KINDS = ["dashboard", "entities.list", "entities.detail", "entities.compare", "graph", "review",
  "sources", "sources.detail", "data", "insights", "hypotheses", "automation", "schema", "admin.org", "admin.users",
  "admin.team", "settings.ai"] as const;
export type ViewKind = (typeof VIEW_KINDS)[number];
const viewKinds: readonly unknown[] = VIEW_KINDS;
export const isViewKind = (value: unknown): value is ViewKind => viewKinds.includes(value);

export const MAX_VIEW_BYTES = 16384;
export const VIEW_LIMITS = {
  title: 120, route: 300, query: 200, id: 80, sort: 80, pageMax: 10000, objectIds: 50, selectionIds: 10,
  nodeIds: 150, linkIds: 300, hiddenTypeIds: 20, hiddenLinkTypeIds: 40, highlightIds: 20,
} as const;

// Pydantic counts str length in code points, so every length here does too.
const codePoints = (value: string) => Array.from(value).length;
const noNul = (value: string) => !value.includes("\u0000");

const text = (max: number, min = 0) => z.string()
  .refine(value => codePoints(value) >= min && codePoints(value) <= max, { message: `Expected ${min}-${max} characters` })
  .refine(noNul, { message: "Expected no NUL character" });

export const viewIdSchema: z.ZodType<string> = text(VIEW_LIMITS.id, 1);
const ids = (max: number) => z.array(viewIdSchema).max(max);

export const graphHighlightSchema = z.strictObject({
  kind: z.enum(["path", "expansion", "seed"]),
  ids: ids(VIEW_LIMITS.highlightIds),
});
export const graphViewSchema = z.strictObject({
  node_ids: ids(VIEW_LIMITS.nodeIds),
  link_ids: ids(VIEW_LIMITS.linkIds),
  hidden_type_ids: ids(VIEW_LIMITS.hiddenTypeIds),
  hidden_link_type_ids: ids(VIEW_LIMITS.hiddenLinkTypeIds),
  highlight: graphHighlightSchema.nullable(),
});
const viewObjectSchema = z.strictObject({
  view: z.enum(VIEW_KINDS),
  title: text(VIEW_LIMITS.title),
  route: text(VIEW_LIMITS.route),
  type_id: viewIdSchema.nullable(),
  query: text(VIEW_LIMITS.query),
  sort: text(VIEW_LIMITS.sort, 1).nullable(),
  order: z.enum(["asc", "desc"]).nullable(),
  page: z.number().int().min(1).max(VIEW_LIMITS.pageMax),
  object_ids: ids(VIEW_LIMITS.objectIds),
  focus_id: viewIdSchema.nullable(),
  selection_ids: ids(VIEW_LIMITS.selectionIds),
  graph: graphViewSchema.nullable(),
});
export type ViewContext = z.infer<typeof viewObjectSchema>;

export function viewBytes(view: ViewContext): number {
  return new TextEncoder().encode(JSON.stringify(view)).length;
}

export const viewContextSchema = viewObjectSchema.refine(view => viewBytes(view) <= MAX_VIEW_BYTES,
  { message: `Expected at most ${MAX_VIEW_BYTES} bytes` });

type HighlightKind = "path" | "expansion" | "seed";
export type GraphSnapshot = {
  readonly node_ids?: readonly string[] | undefined;
  readonly link_ids?: readonly string[] | undefined;
  readonly hidden_type_ids?: readonly string[] | undefined;
  readonly hidden_link_type_ids?: readonly string[] | undefined;
  readonly highlight?: { readonly kind: HighlightKind; readonly ids?: readonly string[] | undefined } | null | undefined;
};
export type ViewSnapshot = {
  readonly view: ViewKind;
  readonly title?: string | undefined;
  readonly type_id?: string | null | undefined;
  readonly query?: string | undefined;
  readonly sort?: string | null | undefined;
  readonly order?: "asc" | "desc" | null | undefined;
  readonly page?: number | undefined;
  readonly object_ids?: readonly string[] | undefined;
  readonly focus_id?: string | null | undefined;
  readonly selection_ids?: readonly string[] | undefined;
  readonly graph?: GraphSnapshot | null | undefined;
};

const stripNul = (value: unknown) => typeof value === "string" ? value.replaceAll("\u0000", "") : "";
const clip = (value: unknown, max: number) => Array.from(stripNul(value)).slice(0, max).join("");
const validId = (value: unknown): value is string =>
  typeof value === "string" && value.length > 0 && codePoints(value) <= VIEW_LIMITS.id && noNul(value);
const idOrNull = (value: unknown) => validId(value) ? value : null;
const idList = (value: unknown, max: number) => Array.isArray(value) ? value.filter(validId).slice(0, max) : [];
const highlightKinds: readonly unknown[] = ["path", "expansion", "seed"];

function normalizeGraph(graph: GraphSnapshot | null | undefined): ViewContext["graph"] {
  if (!graph || typeof graph !== "object") return null;
  const highlight = graph.highlight && typeof graph.highlight === "object" && highlightKinds.includes(graph.highlight.kind)
    ? { kind: graph.highlight.kind, ids: idList(graph.highlight.ids, VIEW_LIMITS.highlightIds) } : null;
  return {
    node_ids: idList(graph.node_ids, VIEW_LIMITS.nodeIds),
    link_ids: idList(graph.link_ids, VIEW_LIMITS.linkIds),
    hidden_type_ids: idList(graph.hidden_type_ids, VIEW_LIMITS.hiddenTypeIds),
    hidden_link_type_ids: idList(graph.hidden_link_type_ids, VIEW_LIMITS.hiddenLinkTypeIds),
    highlight,
  };
}

function trimmableLists(view: ViewContext): string[][] {
  const graph = view.graph;
  return [graph?.link_ids, graph?.node_ids, view.object_ids, graph?.hidden_link_type_ids, graph?.hidden_type_ids,
    graph?.highlight?.ids, view.selection_ids].filter((list): list is string[] => list !== undefined);
}

const jsonBytes = (value: string) => new TextEncoder().encode(JSON.stringify(value)).length;

function trimToFit(view: ViewContext): ViewContext {
  let bytes = viewBytes(view);
  for (const list of trimmableLists(view)) {
    while (bytes > MAX_VIEW_BYTES && list.length > 0) {
      const removed = list.pop() ?? "";
      bytes -= jsonBytes(removed) + (list.length > 0 ? 1 : 0);
    }
  }
  return view;
}

export function normalizeView(snapshot: ViewSnapshot, route: string): ViewContext {
  if (!isViewKind(snapshot.view)) throw new TypeError(`Unknown view kind: ${String(snapshot.view)}`);
  const sort = clip(snapshot.sort, VIEW_LIMITS.sort);
  const page = typeof snapshot.page === "number" && Number.isFinite(snapshot.page) ? Math.floor(snapshot.page) : 1;
  const view: ViewContext = {
    view: snapshot.view,
    title: clip(snapshot.title, VIEW_LIMITS.title),
    route: clip(route, VIEW_LIMITS.route),
    type_id: idOrNull(snapshot.type_id),
    query: clip(snapshot.query, VIEW_LIMITS.query),
    sort: sort ? sort : null,
    order: snapshot.order === "asc" || snapshot.order === "desc" ? snapshot.order : null,
    page: Math.min(Math.max(page, 1), VIEW_LIMITS.pageMax),
    object_ids: idList(snapshot.object_ids, VIEW_LIMITS.objectIds),
    focus_id: idOrNull(snapshot.focus_id),
    selection_ids: idList(snapshot.selection_ids, VIEW_LIMITS.selectionIds),
    graph: normalizeGraph(snapshot.graph),
  };
  return trimToFit(view);
}

export const VIEW_LABELS: Readonly<Record<ViewKind, string>> = {
  "dashboard": "Dashboard",
  "entities.list": "Entities",
  "entities.detail": "Entity",
  "entities.compare": "Compare",
  "graph": "Graph",
  "review": "Review",
  "sources": "Sources",
  "sources.detail": "Source document",
  "data": "Data",
  "insights": "Summaries & dashboards",
  "hypotheses": "Hypotheses",
  "automation": "Automation",
  "schema": "Schema",
  "admin.org": "Org chart",
  "admin.users": "Users",
  "admin.team": "Team setup",
  "settings.ai": "Organisation AI",
};

export function viewBadgeText(view: ViewContext): string {
  const label = VIEW_LABELS[view.view];
  const count = view.graph ? view.graph.node_ids.length : view.object_ids.length;
  if (count === 0) return label;
  return count === 1 ? `${label} · 1 entity` : `${label} · ${count} entities`;
}

export const suggestionSchema = z.object({
  label: z.string().min(1).max(80),
  action: z.string(),
  params: z.record(z.string(), z.union([z.string(), z.array(z.string())])),
});
export const suggestionListSchema = z.object({ items: z.array(suggestionSchema).max(4) });
export type Suggestion = z.infer<typeof suggestionSchema>;
export type SuggestionList = z.infer<typeof suggestionListSchema>;

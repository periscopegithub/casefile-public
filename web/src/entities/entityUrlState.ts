import { createParser, parseAsString, parseAsStringLiteral } from "nuqs";
import type { Presentation, TypePresentation } from "../api/contracts";
import type { ViewSnapshot } from "../copilot/viewContextContract";
import { groupTypes } from "../shell/navigation";
import type { EntityQueryBody } from "./entityContracts";

export type PresentationColumn = TypePresentation["columns"][number];

export const PAGE_SIZE = 25;
export const MAX_COMPARE = 10;
export const MAX_SELECTION = 11;
export const MAX_QUERY = 200;
export const SEARCH_DEBOUNCE_MS = 300;

const MAX_PAGE = 10000;

export const pageParser = createParser<number>({
  parse: value => /^[1-9]\d{0,4}$/.test(value) && Number(value) <= MAX_PAGE ? Number(value) : null,
  serialize: String,
});

export const entityListParsers = {
  type: parseAsString.withDefault(""),
  q: parseAsString.withDefault(""),
  sort: parseAsString.withDefault(""),
  order: parseAsStringLiteral(["asc", "desc"] as const).withDefault("asc"),
  page: pageParser.withDefault(1),
};

export type RawListState = {
  readonly type: string; readonly q: string; readonly sort: string; readonly order: "asc" | "desc";
  readonly page: number;
};
export type ListState = {
  readonly type: string | null; readonly q: string; readonly sort: string | null; readonly order: "asc" | "desc";
  readonly page: number;
};

export function firstType(presentation: Presentation): string | null {
  return groupTypes(presentation)[0]?.types[0]?.id ?? null;
}

export function typeOf(presentation: Presentation | null, type: string | null): TypePresentation | null {
  if (!presentation || !type || !Object.hasOwn(presentation.object_types, type)) return null;
  return presentation.object_types[type] ?? null;
}

export function sortableKeys(presentation: Presentation, type: string): ReadonlySet<string> {
  const columns = typeOf(presentation, type)?.columns ?? [];
  return new Set(columns.filter(column => column.sortable).map(column => column.property));
}

export function cleanQuery(q: string): string {
  return Array.from(q.replaceAll("\u0000", "")).slice(0, MAX_QUERY).join("");
}

export function resolveListState(raw: RawListState, presentation: Presentation): ListState {
  const type = Object.hasOwn(presentation.object_types, raw.type) ? raw.type : firstType(presentation);
  const sort = type && raw.sort && sortableKeys(presentation, type).has(raw.sort) ? raw.sort : null;
  return { type, q: cleanQuery(raw.q), sort, order: raw.order, page: raw.page };
}

export function nextSort(state: ListState, key: string): { readonly sort: string; readonly order: "asc" | "desc" } {
  return { sort: key, order: state.sort === key && state.order === "asc" ? "desc" : "asc" };
}

export function queryBody(state: ListState & { readonly type: string }): EntityQueryBody {
  return { type_id: state.type, q: state.q, sort: state.sort, order: state.order, page: state.page,
    per_page: PAGE_SIZE };
}

export function pageCount(total: number): number {
  return Math.max(1, Math.ceil(total / PAGE_SIZE));
}

export function shownRange(page: number, count: number): { readonly start: number; readonly end: number } {
  const start = (page - 1) * PAGE_SIZE + 1;
  return { start, end: start + count - 1 };
}

export function listView(state: ListState, presentation: Presentation | null, rowIds: readonly string[],
  selected: readonly string[]): ViewSnapshot {
  const shown = typeOf(presentation, state.type);
  return {
    view: "entities.list",
    title: shown ? `Entities · ${shown.plural}` : "Entities",
    type_id: state.type,
    query: state.q,
    sort: state.sort,
    order: state.sort ? state.order : null,
    page: state.page,
    object_ids: rowIds,
    selection_ids: selected,
  };
}

export function pendingListView(raw: RawListState): ViewSnapshot {
  return { view: "entities.list", title: "Entities", type_id: raw.type || null, query: cleanQuery(raw.q), sort: null,
    order: null, page: raw.page, object_ids: [], selection_ids: [] };
}

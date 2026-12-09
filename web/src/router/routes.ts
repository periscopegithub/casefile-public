export const routes = {
  dashboard: "/",
  entities: "/entities",
  entity: "/entities/:typeId/:objectId",
  compare: "/entities/compare",
  graph: "/graph",
  review: "/review",
  sources: "/sources",
  source: "/sources/:evidenceId",
  data: "/data",
  insights: "/insights",
  hypotheses: "/hypotheses",
  automation: "/automation",
  schema: "/schema",
  orgChart: "/admin/org",
  users: "/admin/users",
  team: "/admin/teams/:teamId",
  organisationAI: "/settings/ai",
  notFound: "*",
} as const;

export const routeTabs = {
  entity: ["overview", "timeline"],
  review: ["awaiting", "mine", "all", "tasks", "notes", "activity"],
  data: ["datasets", "pipelines", "quality", "imports"],
  insights: ["summaries", "dashboards"],
  schema: ["types", "actions"],
} as const;

export type RouteName = Exclude<keyof typeof routes, "notFound">;
export type RouteTab<N extends keyof typeof routeTabs> = (typeof routeTabs)[N][number];

type Optional<T> = { readonly [K in keyof T]?: T[K] | undefined };
type RouteQueries = {
  readonly entities: Optional<{ type: string; q: string; sort: string; order: "asc" | "desc"; page: number }>;
  readonly entity: Optional<{ tab: RouteTab<"entity"> }>;
  readonly compare: { readonly ids: readonly string[] };
  readonly graph: Optional<{ seed: readonly string[]; pathFrom: string; pathTo: string; view: string }>;
  readonly review: Optional<{ tab: RouteTab<"review"> }>;
  readonly data: Optional<{ tab: RouteTab<"data"> }>;
  readonly insights: Optional<{ tab: RouteTab<"insights"> }>;
  readonly schema: Optional<{ tab: RouteTab<"schema"> }>;
};

type ParamName<P extends string> = P extends `${string}:${infer Name}/${infer Rest}` ? Name | ParamName<Rest>
  : P extends `${string}:${infer Name}` ? Name : never;
type RouteParams<N extends RouteName> = { readonly [K in ParamName<(typeof routes)[N]>]: string };
type QueryArgs<N extends RouteName> = N extends keyof RouteQueries
  ? Partial<RouteQueries[N]> extends RouteQueries[N] ? [query?: RouteQueries[N]] : [query: RouteQueries[N]]
  : [];
export type HrefArgs<N extends RouteName> = [ParamName<(typeof routes)[N]>] extends [never]
  ? QueryArgs<N> : [params: RouteParams<N>, ...QueryArgs<N>];

type QueryValue = string | number | readonly string[] | undefined;

export function href<N extends RouteName>(name: N, ...args: HrefArgs<N>): string;
export function href(name: RouteName, ...args: unknown[]): string {
  const pattern: string = routes[name];
  const [params, query] = pattern.includes(":") ? args : [undefined, ...args];
  const values = (params ?? {}) as Readonly<Record<string, string>>;
  const path = pattern.replace(/:(\w+)/g, (_, key: string) => encodeURIComponent(values[key] ?? ""));
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries((query ?? {}) as Readonly<Record<string, QueryValue>>)) {
    const text = typeof value === "object" ? value.join(",") : value === undefined ? "" : String(value);
    if (text) search.set(key, text);
  }
  // D4 writes lists as ids=a,b; URLSearchParams reads "," and "%2C" alike, so this changes no value.
  const queryString = search.toString().replaceAll("%2C", ",");
  return queryString ? `${path}?${queryString}` : path;
}

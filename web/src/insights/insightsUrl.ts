import { useCallback } from "react";
import { parseAsInteger, parseAsString, parseAsStringLiteral, useQueryStates } from "nuqs";
import { routeTabs } from "../router/routes";
import type { RouteTab } from "../router/routes";

export type InsightsTab = RouteTab<"insights">;

export const insightsParsers = {
  tab: parseAsStringLiteral(routeTabs.insights).withDefault("summaries"),
  summary: parseAsString.withDefault(""),
  dataset: parseAsString.withDefault(""),
  run: parseAsString.withDefault(""),
  dashboard: parseAsString.withDefault(""),
  version: parseAsInteger,
};

export const INSIGHTS_URL_OPTIONS = { shallow: false, history: "push" } as const;

export type InsightsUrl = {
  readonly tab: InsightsTab;
  readonly summary: string;
  readonly dataset: string;
  readonly run: string;
  readonly dashboard: string;
  readonly version: number | null;
};
export type InsightsUrlPatch = Partial<Record<"tab" | "summary" | "dataset" | "run" | "dashboard", string | null>>
  & { readonly version?: number | null };
type SetInsightsUrl = (patch: InsightsUrlPatch, options?: { readonly history?: "push" | "replace" }) => void;

const insightsTabs: readonly string[] = routeTabs.insights;
const isInsightsTab = (value: string): value is InsightsTab => insightsTabs.includes(value);

export function useInsightsUrl(): readonly [InsightsUrl, SetInsightsUrl] {
  const [url, setQuery] = useQueryStates(insightsParsers, INSIGHTS_URL_OPTIONS);
  const setUrl = useCallback<SetInsightsUrl>((patch, options) => {
    const { tab, ...rest } = patch;
    const next = tab === undefined ? rest : { ...rest, tab: tab !== null && isInsightsTab(tab) ? tab : null };
    void setQuery(next, options?.history ? { history: options.history } : undefined);
  }, [setQuery]);
  return [url, setUrl] as const;
}

const KEYS = ["tab", "summary", "dataset", "run", "dashboard", "version"] as const;

export function insightsHref(query: {
  readonly tab?: InsightsTab; readonly summary?: string; readonly dataset?: string; readonly run?: string;
  readonly dashboard?: string; readonly version?: number;
} = {}): string {
  const search = new URLSearchParams();
  for (const key of KEYS) {
    const value = query[key];
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `/insights?${text}` : "/insights";
}

export function insightsFocus(url: InsightsUrl): string | null {
  switch (url.tab) {
    case "summaries": return url.run || url.summary || null;
    case "dashboards": return url.dashboard || null;
    default: return url.tab satisfies never;
  }
}

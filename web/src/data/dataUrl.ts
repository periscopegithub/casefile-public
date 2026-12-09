import { useCallback } from "react";
import { parseAsString, parseAsStringLiteral, useQueryStates } from "nuqs";
import { routeTabs } from "../router/routes";
import type { RouteTab } from "../router/routes";

export type DataTab = RouteTab<"data">;

export const dataParsers = {
  tab: parseAsStringLiteral(routeTabs.data).withDefault("datasets"),
  dataset: parseAsString.withDefault(""),
  revision: parseAsString.withDefault(""),
  pipeline: parseAsString.withDefault(""),
};

export const DATA_URL_OPTIONS = { shallow: false, history: "push" } as const;

export type DataUrl = {
  readonly tab: DataTab;
  readonly dataset: string;
  readonly revision: string;
  readonly pipeline: string;
};
export type DataUrlPatch = Partial<Record<"tab" | "dataset" | "revision" | "pipeline", string | null>>;
type SetDataUrl = (patch: DataUrlPatch, options?: { readonly history?: "push" | "replace" }) => void;

const dataTabs: readonly string[] = routeTabs.data;
const isDataTab = (value: string): value is DataTab => dataTabs.includes(value);

export function useDataUrl(): readonly [DataUrl, SetDataUrl] {
  const [url, setQuery] = useQueryStates(dataParsers, DATA_URL_OPTIONS);
  const setUrl = useCallback<SetDataUrl>((patch, options) => {
    const { tab, ...rest } = patch;
    const next = tab === undefined ? rest : { ...rest, tab: tab !== null && isDataTab(tab) ? tab : null };
    void setQuery(next, options?.history ? { history: options.history } : undefined);
  }, [setQuery]);
  return [url, setUrl] as const;
}

const KEYS = ["tab", "dataset", "revision", "pipeline"] as const;

export function dataHref(query: {
  readonly tab?: DataTab; readonly dataset?: string; readonly revision?: string; readonly pipeline?: string;
} = {}): string {
  const search = new URLSearchParams();
  for (const key of KEYS) {
    const value = query[key];
    if (value) search.set(key, value);
  }
  const text = search.toString();
  return text ? `/data?${text}` : "/data";
}

export function dataFocus(url: DataUrl): string | null {
  switch (url.tab) {
    case "datasets": return url.revision || url.dataset || null;
    case "pipelines": return url.pipeline || null;
    case "quality": return url.dataset || null;
    case "imports": return null;
    default: return url.tab satisfies never;
  }
}

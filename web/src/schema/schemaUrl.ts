import { useCallback } from "react";
import { parseAsString, parseAsStringLiteral, useQueryStates } from "nuqs";
import { routeTabs } from "../router/routes";
import type { RouteTab } from "../router/routes";
import type { TypeKind } from "../typeContracts";

export type SchemaTab = RouteTab<"schema">;

const TYPE_KINDS = ["object", "link", "value", "interface"] as const satisfies readonly TypeKind[];

export const schemaParsers = {
  tab: parseAsStringLiteral(routeTabs.schema).withDefault("types"),
  kind: parseAsStringLiteral(TYPE_KINDS).withDefault("object"),
  type: parseAsString.withDefault(""),
  action: parseAsString.withDefault(""),
};

export const SCHEMA_URL_OPTIONS = { shallow: false, history: "push" } as const;

export type SchemaUrl = {
  readonly tab: SchemaTab;
  readonly kind: TypeKind;
  readonly type: string;
  readonly action: string;
};
export type SchemaUrlPatch = {
  readonly tab?: SchemaTab | null; readonly kind?: TypeKind | null; readonly type?: string | null;
  readonly action?: string | null;
};
type SetSchemaUrl = (patch: SchemaUrlPatch) => void;

export function useSchemaUrl(): readonly [SchemaUrl, SetSchemaUrl] {
  const [url, setQuery] = useQueryStates(schemaParsers, SCHEMA_URL_OPTIONS);
  const setUrl = useCallback<SetSchemaUrl>(patch => { void setQuery(patch); }, [setQuery]);
  return [url, setUrl] as const;
}

const KEYS = ["tab", "kind", "type", "action"] as const;

export function schemaHref(query: Partial<Record<(typeof KEYS)[number], string>> = {}): string {
  const search = new URLSearchParams();
  for (const key of KEYS) {
    const value = query[key];
    if (value) search.set(key, value);
  }
  const text = search.toString();
  return text ? `/schema?${text}` : "/schema";
}

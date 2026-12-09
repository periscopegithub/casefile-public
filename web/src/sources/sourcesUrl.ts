import { parseAsString } from "nuqs";
import { pageParser } from "../entities/entityUrlState";
import { href } from "../router/routes";

export const sourcesParsers = { q: parseAsString.withDefault(""), page: pageParser.withDefault(1) };
export const SOURCES_URL_OPTIONS = { shallow: false, history: "push" } as const;

export function sourcesHref(query: { readonly q?: string; readonly page?: number } = {}): string {
  const search = new URLSearchParams();
  if (query.q) search.set("q", query.q);
  if (query.page !== undefined && query.page !== 1) search.set("page", String(query.page));
  const text = search.toString();
  return text ? `${href("sources")}?${text}` : href("sources");
}

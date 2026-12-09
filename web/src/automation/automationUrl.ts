import { useCallback } from "react";
import { parseAsString, useQueryStates } from "nuqs";
import { href } from "../router/routes";

export const automationParsers = { trigger: parseAsString.withDefault("") };

export const AUTOMATION_URL_OPTIONS = { shallow: false, history: "push" } as const;

export type AutomationUrl = { readonly trigger: string };

export function useAutomationUrl(): readonly [AutomationUrl, (trigger: string | null) => void] {
  const [url, setQuery] = useQueryStates(automationParsers, AUTOMATION_URL_OPTIONS);
  const setTrigger = useCallback((trigger: string | null) => { void setQuery({ trigger: trigger || null }); }, [setQuery]);
  return [url, setTrigger] as const;
}

export function automationHref(trigger?: string): string {
  const base = href("automation");
  return trigger ? `${base}?${new URLSearchParams({ trigger }).toString()}` : base;
}

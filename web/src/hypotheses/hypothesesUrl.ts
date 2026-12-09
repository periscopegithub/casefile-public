import { useCallback } from "react";
import { parseAsString, parseAsStringLiteral, useQueryStates } from "nuqs";
import { HYPOTHESIS_STATUSES } from "./hypothesesContracts";
import type { HypothesisFilter } from "./hypothesesContracts";

export const hypothesesParsers = {
  q: parseAsString.withDefault(""),
  status: parseAsStringLiteral(["all", ...HYPOTHESIS_STATUSES] as const).withDefault("all"),
};

export const HYPOTHESES_URL_OPTIONS = { shallow: false, history: "push" } as const;

export type HypothesesUrlPatch = { readonly q?: string | null; readonly status?: HypothesisFilter["status"] | null };
type SetHypothesesUrl = (patch: HypothesesUrlPatch, options?: { readonly history?: "push" | "replace" }) => void;

export function useHypothesesUrl(): readonly [HypothesisFilter, SetHypothesesUrl] {
  const [url, setQuery] = useQueryStates(hypothesesParsers, HYPOTHESES_URL_OPTIONS);
  const setUrl = useCallback<SetHypothesesUrl>((patch, options) => {
    void setQuery(patch, options?.history ? { history: options.history } : undefined);
  }, [setQuery]);
  return [url, setUrl] as const;
}

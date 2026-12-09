import { useEffect, useRef, useState } from "react";
import type { KyInstance } from "ky";
import { useApi } from "../api/session";
import { suggestionListSchema } from "./viewContextContract";
import type { Suggestion, ViewContext } from "./viewContextContract";

export const SUGGESTIONS_DELAY_MS = 800;

const NONE: readonly Suggestion[] = [];

type Requested = { readonly api: KyInstance; readonly json: string };
type Result = Requested & { readonly items: readonly Suggestion[] };

export function useSuggestions(view: ViewContext | null, enabled: boolean): readonly Suggestion[] {
  const api = useApi();
  const [result, setResult] = useState<Result | null>(null);
  const requested = useRef<Requested | null>(null);
  const json = view ? JSON.stringify(view) : null;

  useEffect(() => {
    if (!enabled || json === null) return;
    const last = requested.current;
    if (last && last.api === api && last.json === json) return;
    const controller = new AbortController();
    const own: Requested = { api, json };
    let settled = false;
    const finish = (items: readonly Suggestion[]) => {
      settled = true;
      if (!controller.signal.aborted) setResult({ ...own, items });
    };
    const timer = setTimeout(() => {
      requested.current = own;
      api.post("assistant/suggestions", { json: { view: JSON.parse(json) as unknown }, signal: controller.signal })
        .json()
        .then(raw => finish(suggestionListSchema.parse(raw).items))
        .catch(() => finish(NONE));
    }, SUGGESTIONS_DELAY_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
      if (!settled && requested.current === own) requested.current = null;
    };
  }, [api, enabled, json]);

  return result && result.api === api && result.json === json ? result.items : NONE;
}

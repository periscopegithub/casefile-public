import { useContext, useEffect, useId, useRef, useState } from "react";
import type { z } from "zod";
import { useDataRequest } from "../data/useDataRequest";
import type { JsonValue } from "../entities/entityContracts";
import { InsightsRequestScope } from "./requestScope";

export type InsightsRequest = { readonly path: string; readonly payload: Readonly<Record<string, JsonValue>> };

function refused(cause: unknown): boolean {
  const status = typeof cause === "object" && cause !== null && "response" in cause && cause.response instanceof Response
    ? cause.response.status : 0;
  return status >= 400 && status < 500;
}

export function useInsightsMutation<T>(schema: z.ZodType<T>, onSuccess: (result: T) => void): {
  readonly submit: (request: InsightsRequest) => void;
  readonly busy: boolean; readonly error: string; readonly uncertain: boolean; readonly locked: boolean;
  readonly retry: () => void;
} {
  const scope = useContext(InsightsRequestScope);
  const id = useId();
  const { run, busy, error } = useDataRequest();
  const saved = useRef<InsightsRequest | null>(null);
  const [uncertain, setUncertain] = useState(false);
  const { setLock } = scope;
  useEffect(() => {
    setLock(id, busy || uncertain);
    return () => setLock(id, false);
  }, [setLock, id, busy, uncertain]);

  function execute(request: InsightsRequest) {
    void run(async client => {
      try {
        const result = await client.post(request.path, request.payload, schema);
        if (result && client.active) {
          saved.current = null;
          setUncertain(false);
          onSuccess(result);
        }
      } catch (cause: unknown) {
        if (client.active) {
          const definitive = refused(cause);
          if (definitive) saved.current = null;
          setUncertain(!definitive);
        }
        throw cause;
      }
    });
  }

  function submit(request: InsightsRequest) {
    if (saved.current || busy || scope.locked) return;
    saved.current = request;
    execute(request);
  }

  return { submit, busy, error, uncertain, locked: busy || uncertain || scope.locked,
    retry: () => { if (saved.current && !busy) execute(saved.current); } };
}

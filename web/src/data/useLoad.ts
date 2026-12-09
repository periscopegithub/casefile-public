import { useCallback, useEffect, useState } from "react";
import type { z } from "zod";
import { useApi } from "../api/session";
import { failureMessage, isAbort } from "../entities/entityRequests";

export type Loaded<T> = {
  readonly status: "idle" | "loading" | "ready" | "error";
  readonly value: T | null;
  readonly error: string;
  readonly reload: () => void;
};

type LoadState<T> = { readonly path: string | null; readonly status: Loaded<T>["status"]; readonly value: T | null;
  readonly error: string };

export function useLoad<S extends z.ZodTypeAny>(path: string | null, schema: S, fallback: string): Loaded<z.infer<S>> {
  const api = useApi();
  const [state, setState] = useState<LoadState<z.infer<S>>>({ path: null, status: "idle", value: null, error: "" });
  const [generation, setGeneration] = useState(0);
  useEffect(() => {
    if (path === null) return;
    const controller = new AbortController();
    setState(previous => previous.path === path && previous.status === "ready" ? previous
      : { path, status: "loading", value: null, error: "" });
    api.get(path, { signal: controller.signal }).json()
      .then(raw => {
        if (!controller.signal.aborted) {
          setState({ path, status: "ready", value: schema.parse(raw) as z.infer<S>, error: "" });
        }
      })
      .catch(async (cause: unknown) => {
        if (controller.signal.aborted || isAbort(cause)) return;
        const error = await failureMessage(cause, fallback);
        if (!controller.signal.aborted) setState({ path, status: "error", value: null, error });
      });
    return () => controller.abort();
  }, [api, path, schema, fallback, generation]);
  const reload = useCallback(() => setGeneration(value => value + 1), []);
  if (path === null) return { status: "idle", value: null, error: "", reload };
  if (state.path !== path) return { status: "loading", value: null, error: "", reload };
  return { status: state.status, value: state.value, error: state.error, reload };
}

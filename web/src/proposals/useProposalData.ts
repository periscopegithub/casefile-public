import { useEffect, useState } from "react";
import type { z } from "zod";
import { useApi } from "../api/session";
import { failureMessage, isAbort } from "../entities/entityRequests";
import { actionTypeListSchema, typeRegistrySchema, workspaceVersionSchema } from "./proposalContracts";
import type { ActionTypeEntry, TypeRegistry, WorkspaceVersion } from "./proposalContracts";

export const FORM_FAILED = "Unable to load the proposal form. Check your connection and try again.";
export const SEARCH_DEBOUNCE_MS = 300;

export type Api = ReturnType<typeof useApi>;

export function httpStatus(error: unknown): number {
  return typeof error === "object" && error !== null && "response" in error && error.response instanceof Response
    ? error.response.status : 0;
}

type Loaded<T> = { readonly value: T | null; readonly error: string };

function useLoaded<S extends z.ZodTypeAny>(path: string, schema: S, enabled: boolean): Loaded<z.infer<S>> {
  const api = useApi();
  const [state, setState] = useState<Loaded<z.infer<S>>>({ value: null, error: "" });
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    api.get(path, { signal: controller.signal }).json()
      .then(raw => { if (!controller.signal.aborted) setState({ value: schema.parse(raw) as z.infer<S>, error: "" }); })
      .catch(async (cause: unknown) => {
        if (controller.signal.aborted || isAbort(cause)) return;
        const error = await failureMessage(cause, FORM_FAILED);
        if (!controller.signal.aborted) setState({ value: null, error });
      });
    return () => controller.abort();
  }, [api, path, schema, enabled]);
  return state;
}

export function useActionTypes(): {
  readonly entries: readonly ActionTypeEntry[];
  readonly error: string;
  readonly loading: boolean;
} {
  const { value, error } = useLoaded("action-types", actionTypeListSchema, true);
  return { entries: value ?? [], error, loading: value === null && !error };
}

export function useWorkspaceVersion(): {
  readonly version: number | null;
  readonly tasks: readonly { readonly id: string; readonly title: string }[];
  readonly error: string;
} {
  const { value, error } = useLoaded("workspace", workspaceVersionSchema, true);
  const workspace: WorkspaceVersion | null = value;
  return {
    version: workspace?.meta.version ?? null,
    tasks: (workspace?.tasks ?? []).filter(task => task.status === "open").map(task => ({ id: task.id, title: task.title })),
    error,
  };
}

export function useTypeRegistry(enabled: boolean): { readonly registry: TypeRegistry | null; readonly error: string } {
  const { value, error } = useLoaded("types", typeRegistrySchema, enabled);
  return { registry: value, error };
}

export function useDebounced(value: string, delay: number = SEARCH_DEBOUNCE_MS): string {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return settled;
}

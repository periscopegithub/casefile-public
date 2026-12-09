import { useCallback, useEffect, useState } from "react";
import { useApi } from "../api/session";
import { failureMessage } from "../entities/entityRequests";
import { httpStatus } from "../proposals/useProposalData";
import { SOURCES_PAGE_SIZE, sourceDetailSchema, sourcePageSchema } from "./sourcesContracts";
import type { SourceDetail, SourcePage } from "./sourcesContracts";

export const SOURCES_FAILED = "Unable to load source documents. Check your connection and try again.";
export const DOCUMENT_FAILED = "Unable to load the document. Check your connection and try again.";

type Settled<S, T> = { readonly request: string; readonly status: S; readonly value: T | null; readonly error: string };

export function useSourcePage(q: string, page: number): {
  readonly status: "loading" | "ready" | "error";
  readonly page: SourcePage | null;
  readonly error: string;
  readonly reload: () => void;
} {
  const api = useApi();
  const [generation, setGeneration] = useState(0);
  const [settled, setSettled] = useState<Settled<"ready" | "error", SourcePage> | null>(null);
  const reload = useCallback(() => setGeneration(value => value + 1), []);
  const search = new URLSearchParams({ page: String(page), per_page: String(SOURCES_PAGE_SIZE) });
  if (q.trim()) search.set("q", q);
  const path = `sources?${search.toString()}`;
  const request = `${generation}:${path}`;

  useEffect(() => {
    const controller = new AbortController();
    api.get(path, { signal: controller.signal }).json()
      .then(raw => {
        if (!controller.signal.aborted) {
          setSettled({ request, status: "ready", value: sourcePageSchema.parse(raw), error: "" });
        }
      })
      .catch(async (cause: unknown) => {
        if (controller.signal.aborted) return;
        const error = await failureMessage(cause, SOURCES_FAILED);
        if (!controller.signal.aborted) setSettled({ request, status: "error", value: null, error });
      });
    return () => controller.abort();
  }, [api, path, request]);

  if (settled?.request !== request) return { status: "loading", page: null, error: "", reload };
  return { status: settled.status, page: settled.value, error: settled.error, reload };
}

export function useSourceDocument(id: string): {
  readonly status: "loading" | "ready" | "missing" | "error";
  readonly document: SourceDetail | null;
  readonly error: string;
  readonly reload: () => void;
} {
  const api = useApi();
  const [generation, setGeneration] = useState(0);
  const [settled, setSettled] = useState<Settled<"ready" | "missing" | "error", SourceDetail> | null>(null);
  const reload = useCallback(() => setGeneration(value => value + 1), []);
  const path = `sources/${encodeURIComponent(id)}`;
  const request = `${generation}:${path}`;

  useEffect(() => {
    const controller = new AbortController();
    api.get(path, { signal: controller.signal }).json()
      .then(raw => {
        if (!controller.signal.aborted) {
          setSettled({ request, status: "ready", value: sourceDetailSchema.parse(raw), error: "" });
        }
      })
      .catch(async (cause: unknown) => {
        if (controller.signal.aborted) return;
        // A document the reader may not open answers 404 like an unknown one.
        if (httpStatus(cause) === 404) {
          setSettled({ request, status: "missing", value: null, error: "" });
          return;
        }
        const error = await failureMessage(cause, DOCUMENT_FAILED);
        if (!controller.signal.aborted) setSettled({ request, status: "error", value: null, error });
      });
    return () => controller.abort();
  }, [api, path, request]);

  if (settled?.request !== request) return { status: "loading", document: null, error: "", reload };
  return { status: settled.status, document: settled.value, error: settled.error, reload };
}

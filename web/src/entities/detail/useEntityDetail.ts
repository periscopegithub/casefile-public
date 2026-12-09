import { useCallback, useEffect, useState } from "react";
import type { z } from "zod";
import { useApi } from "../../api/session";
import { failureMessage } from "../entityRequests";
import { entityDetailSchema, timelineSchema } from "./detailContracts";
import type { EntityDetail, Timeline } from "./detailContracts";
import type { DetailStatus } from "./detailView";

export const DETAIL_FAILED = "Unable to load entity. Check your connection and try again.";
export const TIMELINE_FAILED = "Unable to load relationships. Check your connection and try again.";

export type Loaded<T> = {
  readonly status: DetailStatus;
  readonly value: T | null;
  readonly error: string;
  readonly reload: () => void;
};

function isNotFound(cause: unknown): boolean {
  if (typeof cause !== "object" || cause === null || !("response" in cause)) return false;
  const { response } = cause;
  return response instanceof Response && response.status === 404;
}

type Settled<T> = {
  readonly request: string;
  readonly status: Exclude<DetailStatus, "loading">;
  readonly value: T | null;
  readonly error: string;
};

function useObjectRequest<S extends z.ZodType>(path: string, schema: S, fallback: string): Loaded<z.infer<S>> {
  const api = useApi();
  const [generation, setGeneration] = useState(0);
  const [settled, setSettled] = useState<Settled<z.infer<S>> | null>(null);
  const reload = useCallback(() => setGeneration(value => value + 1), []);
  const request = `${generation}:${path}`;

  useEffect(() => {
    const controller = new AbortController();
    api.get(path, { signal: controller.signal }).json()
      .then(raw => {
        if (!controller.signal.aborted) {
          setSettled({ request, status: "ready", value: schema.parse(raw) as z.infer<S>, error: "" });
        }
      })
      .catch(async (cause: unknown) => {
        // Only a newer request or unmounting aborts this signal; a failure the browser reports still shows a sentence.
        if (controller.signal.aborted) return;
        if (isNotFound(cause)) {
          setSettled({ request, status: "missing", value: null, error: "" });
          return;
        }
        const error = await failureMessage(cause, fallback);
        if (!controller.signal.aborted) setSettled({ request, status: "error", value: null, error });
      });
    return () => controller.abort();
  }, [api, path, request, schema, fallback]);

  if (settled?.request !== request) return { status: "loading", value: null, error: "", reload };
  return { status: settled.status, value: settled.value, error: settled.error, reload };
}

export function useEntityDetail(objectId: string): Loaded<EntityDetail> {
  return useObjectRequest(`objects/${encodeURIComponent(objectId)}`, entityDetailSchema, DETAIL_FAILED);
}

export function useEntityTimeline(objectId: string): Loaded<Timeline> {
  return useObjectRequest(`objects/${encodeURIComponent(objectId)}/timeline`, timelineSchema, TIMELINE_FAILED);
}

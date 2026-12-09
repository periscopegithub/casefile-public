import { useCallback, useEffect, useState } from "react";
import { useApi } from "../api/session";
import { entityPageSchema } from "./entityContracts";
import type { EntityPage, EntityQueryBody } from "./entityContracts";
import { failureMessage, LOAD_FAILED } from "./entityRequests";

export type EntityPageState = {
  readonly status: "loading" | "error" | "ready";
  readonly page: EntityPage | null;
  readonly error: string;
  readonly reload: () => void;
};

type Settled = {
  readonly request: string;
  readonly status: "error" | "ready";
  readonly page: EntityPage | null;
  readonly error: string;
};

export function useEntityPage(body: EntityQueryBody | null): EntityPageState {
  const client = useApi();
  const [generation, setGeneration] = useState(0);
  const [settled, setSettled] = useState<Settled | null>(null);
  const reload = useCallback(() => setGeneration(value => value + 1), []);
  const json = body ? JSON.stringify(body) : null;
  const request = json === null ? null : `${generation}:${json}`;

  useEffect(() => {
    if (json === null || request === null) return;
    const controller = new AbortController();
    client.post("entities/query", { json: JSON.parse(json) as unknown, signal: controller.signal }).json()
      .then(raw => {
        if (!controller.signal.aborted) setSettled({ request, status: "ready", page: entityPageSchema.parse(raw), error: "" });
      })
      .catch(async (cause: unknown) => {
        // Only a newer request aborts this signal; a failure the browser reports still shows a sentence.
        if (controller.signal.aborted) return;
        const error = await failureMessage(cause, LOAD_FAILED);
        if (!controller.signal.aborted) setSettled({ request, status: "error", page: null, error });
      });
    return () => controller.abort();
  }, [client, json, request]);

  if (request === null || settled?.request !== request) return { status: "loading", page: null, error: "", reload };
  return { status: settled.status, page: settled.page, error: settled.error, reload };
}

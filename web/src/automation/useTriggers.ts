import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { useChanges } from "../api/useChanges";
import { isAbort } from "../entities/entityRequests";
import { triggerListSchema } from "./triggerContracts";
import type { TriggerEntry } from "./triggerContracts";

export type Triggers = {
  readonly entries: readonly TriggerEntry[];
  readonly status: "loading" | "ready" | "error";
  readonly error: string;
  readonly reload: () => void;
};

export function useTriggers(): Triggers {
  const api = useApi();
  const [entries, setEntries] = useState<readonly TriggerEntry[]>([]);
  const [status, setStatus] = useState<Triggers["status"]>("loading");
  const [error, setError] = useState("");
  const [request, setRequest] = useState(0);
  const reload = useCallback(() => setRequest(value => value + 1), []);
  useChanges({
    onChange: entry => { if (entry.topics.some(topic => topic === "triggers" || topic === "workspace")) reload(); },
    onRestart: reload,
  });
  useEffect(() => {
    const controller = new AbortController();
    api.get("triggers", { signal: controller.signal }).json()
      .then(raw => {
        if (controller.signal.aborted) return;
        setEntries(triggerListSchema.parse(raw));
        setStatus("ready");
        setError("");
      })
      .catch(async (cause: unknown) => {
        if (controller.signal.aborted || isAbort(cause)) return;
        const message = await errorMessage(cause);
        if (!controller.signal.aborted) { setStatus("error"); setError(message); }
      });
    return () => controller.abort();
  }, [api, request]);
  return { entries, status, error, reload };
}

import { useCallback, useEffect, useState } from "react";
import { useApi } from "../api/session";
import { failureMessage, isAbort } from "../entities/entityRequests";
import { kpisSchema } from "./dashboardContracts";
import type { Kpis } from "./dashboardContracts";

export const DASHBOARD_FAILED = "Unable to load the dashboard. Check your connection and try again.";

export type KpisState = {
  readonly status: "loading" | "ready" | "error";
  readonly kpis: Kpis | null;
  readonly error: string;
  readonly reload: () => void;
};

type Settled = { readonly generation: number; readonly kpis: Kpis | null; readonly error: string };

export function useKpis(): KpisState {
  const api = useApi();
  const [generation, setGeneration] = useState(0);
  const [settled, setSettled] = useState<Settled | null>(null);
  const reload = useCallback(() => setGeneration(value => value + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    api.get("dashboard/kpis", { signal: controller.signal }).json()
      .then(raw => {
        if (!controller.signal.aborted) setSettled({ generation, kpis: kpisSchema.parse(raw), error: "" });
      })
      .catch(async (cause: unknown) => {
        if (controller.signal.aborted || isAbort(cause)) return;
        const error = await failureMessage(cause, DASHBOARD_FAILED);
        if (!controller.signal.aborted) setSettled({ generation, kpis: null, error });
      });
    return () => controller.abort();
  }, [api, generation]);

  if (settled?.generation !== generation) return { status: "loading", kpis: null, error: "", reload };
  return settled.kpis ? { status: "ready", kpis: settled.kpis, error: "", reload }
    : { status: "error", kpis: null, error: settled.error, reload };
}

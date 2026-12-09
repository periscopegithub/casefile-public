import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import type { JoinReference, ReferenceSummary } from "./joinContracts";
import { readJoinReferences } from "./joinReferences";

export function useJoinReferences(enabled: boolean, reference: JoinReference | null): {
  readonly references: ReferenceSummary[];
  readonly loading: boolean;
  readonly error: string;
  readonly refresh: () => void;
} {
  const api = useApi();
  const [references, setReferences] = useState<ReferenceSummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [generation, setGeneration] = useState(0);
  const datasetId = reference?.dataset_id ?? "";
  const revisionId = reference?.revision_id ?? "";
  useEffect(() => {
    setReferences([]); setError("");
    if (!enabled) { setLoading(false); return; }
    const controller = new AbortController();
    setLoading(true);
    readJoinReferences(api, controller.signal, { dataset_id: datasetId, revision_id: revisionId }).then(list => {
      if (!controller.signal.aborted) { setReferences(list); setLoading(false); }
    }).catch(async (cause: unknown) => {
      const message = await errorMessage(cause);
      if (!controller.signal.aborted) { setError(message); setLoading(false); }
    });
    return () => controller.abort();
  }, [api, enabled, datasetId, revisionId, generation]);
  const refresh = useCallback(() => setGeneration(value => value + 1), []);
  return { references, loading, error, refresh };
}

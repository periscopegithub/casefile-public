import { useCallback, useEffect, useState } from "react";
import { useApi } from "../api/session";
import { failureMessage, isAbort } from "../entities/entityRequests";
import { reviewWorkspaceSchema } from "./reviewContracts";
import type { ReviewWorkspace } from "./reviewContracts";

export const DETAILS_FAILED = "Unable to load the proposal details. Check your connection and try again.";

type WorkspaceState = { readonly workspace: ReviewWorkspace | null; readonly error: string };

export function useReviewWorkspace(): {
  readonly workspace: ReviewWorkspace | null;
  readonly error: string;
  readonly reload: () => void;
} {
  const api = useApi();
  const [generation, setGeneration] = useState(0);
  const [state, setState] = useState<WorkspaceState>({ workspace: null, error: "" });

  useEffect(() => {
    const controller = new AbortController();
    api.get("workspace", { signal: controller.signal }).json()
      .then(raw => {
        if (!controller.signal.aborted) setState({ workspace: reviewWorkspaceSchema.parse(raw), error: "" });
      })
      .catch(async (cause: unknown) => {
        if (controller.signal.aborted || isAbort(cause)) return;
        const error = await failureMessage(cause, DETAILS_FAILED);
        if (!controller.signal.aborted) setState({ workspace: null, error });
      });
    return () => controller.abort();
  }, [api, generation]);

  const reload = useCallback(() => setGeneration(value => value + 1), []);
  return { workspace: state.workspace, error: state.error, reload };
}

import { useCallback, useEffect, useRef } from "react";
import { useChanges } from "../api/useChanges";
import { workspaceVersionSchema } from "../proposals/proposalContracts";
import { useLoad } from "./useLoad";

export const VERSION_FAILED = "Unable to load the workspace version. Check your connection and try again.";
const RELOAD_DELAY_MS = 500;

export type CurrentVersion = { readonly version: number | null; readonly error: string; readonly reload: () => void };

export function useCurrentVersion(): CurrentVersion {
  const { value, error, reload } = useLoad("workspace", workspaceVersionSchema, VERSION_FAILED);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const schedule = useCallback(() => {
    if (timer.current !== null) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      timer.current = null;
      reload();
    }, RELOAD_DELAY_MS);
  }, [reload]);
  useEffect(() => () => { if (timer.current !== null) clearTimeout(timer.current); }, []);
  useChanges({ onChange: entry => { if (entry.topics.includes("workspace")) schedule(); }, onRestart: schedule });
  return { version: value?.meta.version ?? null, error, reload };
}

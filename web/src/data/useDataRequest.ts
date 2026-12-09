import { useCallback, useEffect, useRef, useState } from "react";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { DataRequests } from "./dataRequests";

export function useDataRequest(): {
  readonly run: (task: (client: DataRequests) => Promise<void>) => Promise<void>;
  readonly busy: boolean;
  readonly error: string;
  readonly setError: (message: string) => void;
} {
  const api = useApi();
  const requests = useRef<DataRequests | null>(null);
  const pending = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    const current = new DataRequests(api);
    requests.current = current;
    pending.current = false;
    setBusy(false);
    return () => current.stop();
  }, [api]);
  const run = useCallback(async (task: (client: DataRequests) => Promise<void>) => {
    const current = requests.current;
    if (!current || pending.current || !current.active) return;
    pending.current = true; setBusy(true); setError("");
    try { await task(current); }
    catch (cause: unknown) {
      const message = await errorMessage(cause);
      if (current.active) setError(message);
    } finally {
      if (current.active) { pending.current = false; setBusy(false); }
    }
  }, []);
  return { run, busy, error, setError };
}

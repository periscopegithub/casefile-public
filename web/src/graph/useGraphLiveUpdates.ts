import { useEffect, useMemo, useRef } from "react";
import { useChanges } from "../api/useChanges";
import type { FeedEntry } from "../changeContracts";
import { liveRequest } from "./graphModel";
import type { GraphData, LiveRequest } from "./graphModel";

export const LIVE_COALESCE_MS = 300;

export function useGraphLiveUpdates(data: GraphData, refresh: (request: LiveRequest) => void): void {
  const dataRef = useRef(data);
  dataRef.current = data;
  const refreshRef = useRef(refresh);
  refreshRef.current = refresh;
  const pending = useRef<{ entries: FeedEntry[]; all: boolean }>({ entries: [], all: false });
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const startedUp = useRef(false);

  useEffect(() => {
    startedUp.current = false;
    return () => {
      if (timer.current !== null) clearTimeout(timer.current);
      timer.current = null;
      pending.current = { entries: [], all: false };
    };
  }, []);

  const listener = useMemo(() => {
    const flush = () => {
      timer.current = null;
      const { entries, all } = pending.current;
      pending.current = { entries: [], all: false };
      const current = dataRef.current;
      if (current.nodes.length === 0) return;
      const request: LiveRequest = all ? { kind: "all" } : liveRequest(entries, current);
      if (request.kind !== "none") refreshRef.current(request);
    };
    const schedule = () => {
      if (timer.current === null) timer.current = setTimeout(flush, LIVE_COALESCE_MS);
    };
    return {
      onChange: (entry: FeedEntry) => {
        pending.current.entries.push(entry);
        schedule();
      },
      onRestart: () => {
        if (!startedUp.current) {
          startedUp.current = true;
          return;
        }
        pending.current.all = true;
        schedule();
      },
    };
  }, []);

  useChanges(listener);
}

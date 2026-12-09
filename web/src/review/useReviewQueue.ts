import { useCallback, useEffect, useRef, useState } from "react";
import { useApi } from "../api/session";
import { failureMessage, isAbort } from "../entities/entityRequests";
import { reviewQueueSchema } from "./reviewContracts";
import type { QueueItem, ReviewQueue } from "./reviewContracts";
import type { QueueTab } from "./reviewUrl";

export const QUEUE_LIMIT = 50;
export const LOOKUP_LIMIT = 100;
export const QUEUE_FAILED = "Unable to load the review queue. Check your connection and try again.";

type Api = ReturnType<typeof useApi>;
type QueueStatus = "idle" | "loading" | "ready" | "error";
type QueueState = {
  readonly tab: QueueTab | null;
  readonly status: QueueStatus;
  readonly items: readonly QueueItem[];
  readonly next: number | null;
  readonly error: string;
  readonly version: number;
};

const NO_ITEMS: readonly QueueItem[] = [];

async function readQueue(api: Api, tab: QueueTab, offset: number, limit: number,
  signal: AbortSignal): Promise<ReviewQueue> {
  const search = new URLSearchParams({ tab, offset: String(offset), limit: String(limit) });
  return reviewQueueSchema.parse(await api.get(`review/queue?${search.toString()}`, { signal }).json());
}

// The server lists only approvable items on Awaiting; the client drops any other as well (defence in depth).
const listed = (tab: QueueTab, items: readonly QueueItem[]) =>
  tab === "awaiting" ? items.filter(item => item.can_approve) : items;

export function useReviewQueue(tab: QueueTab | null): {
  readonly status: QueueStatus;
  readonly items: readonly QueueItem[];
  readonly error: string;
  readonly more: boolean;
  readonly paging: boolean;
  readonly loadMore: () => void;
  readonly reload: () => void;
  readonly drop: (id: string) => void;
  readonly version: number;
} {
  const api = useApi();
  const [state, setState] = useState<QueueState>({ tab: null, status: "idle", items: NO_ITEMS, next: null, error: "",
    version: 0 });
  const [generation, setGeneration] = useState(0);
  const [paging, setPaging] = useState(false);
  const loaded = useRef(0);
  const pager = useRef<AbortController | null>(null);
  loaded.current = state.tab === tab ? state.items.length : 0;

  useEffect(() => {
    pager.current?.abort();
    setPaging(false);
    if (tab === null) return;
    const controller = new AbortController();
    const limit = Math.min(LOOKUP_LIMIT, Math.max(QUEUE_LIMIT, loaded.current));
    readQueue(api, tab, 0, limit, controller.signal)
      .then(page => {
        if (controller.signal.aborted) return;
        setState(previous => ({ tab, status: "ready", items: listed(tab, page.items), next: page.next_offset, error: "",
          version: previous.version + 1 }));
      })
      .catch(async (cause: unknown) => {
        if (controller.signal.aborted || isAbort(cause)) return;
        const error = await failureMessage(cause, QUEUE_FAILED);
        if (!controller.signal.aborted) {
          setState(previous => ({ tab, status: "error", items: NO_ITEMS, next: null, error, version: previous.version }));
        }
      });
    return () => controller.abort();
  }, [api, tab, generation]);

  const current = state.tab === tab ? state : null;
  const next = current?.status === "ready" ? current.next : null;

  const loadMore = useCallback(() => {
    if (tab === null || next === null || pager.current) return;
    const controller = new AbortController();
    pager.current = controller;
    setPaging(true);
    readQueue(api, tab, next, QUEUE_LIMIT, controller.signal)
      .then(page => {
        if (controller.signal.aborted) return;
        setState(previous => {
          if (previous.tab !== tab) return previous;
          const known = new Set(previous.items.map(item => item.id));
          const added = listed(tab, page.items).filter(item => !known.has(item.id));
          return { ...previous, items: [...previous.items, ...added], next: page.next_offset };
        });
      })
      .catch(async (cause: unknown) => {
        if (controller.signal.aborted || isAbort(cause)) return;
        const error = await failureMessage(cause, QUEUE_FAILED);
        if (!controller.signal.aborted) setState(previous => ({ ...previous, status: "error", error }));
      })
      .finally(() => {
        if (pager.current === controller) {
          pager.current = null;
          setPaging(false);
        }
      });
  }, [api, tab, next]);

  useEffect(() => () => pager.current?.abort(), []);

  const reload = useCallback(() => setGeneration(value => value + 1), []);
  const drop = useCallback((id: string) => {
    setState(previous => ({ ...previous, items: previous.items.filter(item => item.id !== id) }));
  }, []);

  if (tab === null) {
    return { status: "idle", items: NO_ITEMS, error: "", more: false, paging: false, loadMore, reload, drop,
      version: state.version };
  }
  if (current === null) {
    return { status: "loading", items: NO_ITEMS, error: "", more: false, paging: false, loadMore, reload, drop,
      version: state.version };
  }
  return { status: current.status, items: current.items, error: current.error, more: next !== null, paging,
    loadMore, reload, drop, version: current.version };
}

type LookupState = {
  readonly id: string;
  readonly status: "found" | "missing" | "error";
  readonly item: QueueItem | null;
  readonly error: string;
};

export function useQueueLookup(id: string, known: QueueItem | undefined, version: number): {
  readonly status: "idle" | "loading" | "found" | "missing" | "error";
  readonly item: QueueItem | null;
  readonly error: string;
} {
  const api = useApi();
  const [state, setState] = useState<LookupState | null>(null);
  const wanted = id !== "" && known === undefined;

  useEffect(() => {
    if (!wanted) return;
    const controller = new AbortController();
    const find = async () => {
      let offset: number | null = 0;
      while (offset !== null) {
        const page = await readQueue(api, "all", offset, LOOKUP_LIMIT, controller.signal);
        const found = page.items.find(item => item.id === id);
        if (found) return found;
        offset = page.next_offset;
      }
      return null;
    };
    find()
      .then(item => {
        if (!controller.signal.aborted) {
          setState({ id, status: item ? "found" : "missing", item, error: "" });
        }
      })
      .catch(async (cause: unknown) => {
        if (controller.signal.aborted || isAbort(cause)) return;
        const error = await failureMessage(cause, QUEUE_FAILED);
        if (!controller.signal.aborted) setState({ id, status: "error", item: null, error });
      });
    return () => controller.abort();
  }, [api, id, wanted, version]);

  if (!wanted) return { status: "idle", item: null, error: "" };
  if (state?.id !== id) return { status: "loading", item: null, error: "" };
  return state;
}

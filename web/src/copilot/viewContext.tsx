import { createContext, useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import type { ReactNode } from "react";
import { useLocation } from "react-router";
import { isViewKind, normalizeView } from "./viewContextContract";
import type { ViewContext, ViewSnapshot } from "./viewContextContract";

export const VIEW_DEBOUNCE_MS = 300;

export type ViewStore = {
  register(key: symbol, view: ViewContext): void;
  unregister(key: symbol): void;
  getSnapshot(): ViewContext | null;
  subscribe(listener: () => void): () => void;
};

type Timers = { readonly set: (run: () => void, ms: number) => unknown; readonly clear: (handle: unknown) => void };

const browserTimers: Timers = {
  set: (run, ms) => setTimeout(run, ms),
  clear: handle => clearTimeout(handle as ReturnType<typeof setTimeout>),
};

export function createViewStore(delay: number = VIEW_DEBOUNCE_MS, timers: Timers = browserTimers): ViewStore {
  const registrations = new Map<symbol, { readonly view: ViewContext; readonly json: string }>();
  const listeners = new Set<() => void>();
  let current: ViewContext | null = null;
  let currentJson = "null";
  let pendingJson: string | null = null;
  let timer: unknown = null;

  const cancel = () => {
    if (timer !== null) timers.clear(timer);
    timer = null;
    pendingJson = null;
  };

  const candidate = () => {
    let last: { readonly view: ViewContext; readonly json: string } | null = null;
    for (const registration of registrations.values()) last = registration;
    return last;
  };

  const settle = () => {
    const next = candidate();
    const json = next ? next.json : "null";
    if (json === currentJson) { cancel(); return; }
    if (json === pendingJson) return;
    cancel();
    pendingJson = json;
    timer = timers.set(() => {
      timer = null;
      pendingJson = null;
      const latest = candidate();
      current = latest ? latest.view : null;
      currentJson = latest ? latest.json : "null";
      for (const listener of [...listeners]) listener();
    }, delay);
  };

  return {
    register(key, view) {
      const json = JSON.stringify(view);
      if (registrations.get(key)?.json === json) return;
      registrations.set(key, { view, json });
      settle();
    },
    unregister(key) {
      if (!registrations.delete(key)) return;
      settle();
    },
    getSnapshot: () => current,
    subscribe(listener) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
  };
}

type ViewContextValue = { readonly store: ViewStore; readonly route: string };
const ViewStoreContext = createContext<ViewContextValue | null>(null);

export function ViewContextProvider({ children }: { readonly children: ReactNode }) {
  const location = useLocation();
  const [store] = useState(() => createViewStore());
  const route = location.pathname + location.search;
  const value = useMemo(() => ({ store, route }), [store, route]);
  return <ViewStoreContext.Provider value={value}>{children}</ViewStoreContext.Provider>;
}

export function useViewContext(snapshot: ViewSnapshot | null): void {
  const context = useContext(ViewStoreContext);
  const key = useRef(Symbol("view"));
  const snapshotJson = snapshot && isViewKind(snapshot.view) ? JSON.stringify(snapshot) : null;
  const route = context?.route ?? "";
  const json = useMemo(() => context && snapshotJson !== null
    ? JSON.stringify(normalizeView(JSON.parse(snapshotJson) as ViewSnapshot, route)) : null,
  [context, snapshotJson, route]);
  const store = context?.store ?? null;
  useEffect(() => {
    if (!store) return;
    const own = key.current;
    if (json === null) { store.unregister(own); return; }
    store.register(own, JSON.parse(json) as ViewContext);
  }, [store, json]);
  useEffect(() => {
    if (!store) return;
    const own = key.current;
    return () => store.unregister(own);
  }, [store]);
}

const noopSubscribe = () => () => {};

export function useCurrentView(): ViewContext | null {
  const context = useContext(ViewStoreContext);
  const store = context?.store ?? null;
  const getSnapshot = () => store ? store.getSnapshot() : null;
  return useSyncExternalStore(store ? store.subscribe : noopSubscribe, getSnapshot, getSnapshot);
}

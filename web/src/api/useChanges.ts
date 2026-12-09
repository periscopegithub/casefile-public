import { HTTPError } from "ky";
import { createContext, createElement, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode, RefObject } from "react";
import { z } from "zod";
import { feedCursorSchema, feedEntrySchema, feedPageSchema } from "../changeContracts";
import type { FeedEntry } from "../changeContracts";
import { artifactReleaseId } from "../release";
import { nextDelay, parseEvents } from "./changeStream";
import type { StreamEvent } from "./changeStream";
import { api, errorMessage, reportIdentityRefusal } from "./client";
import { SessionContext } from "./session";

export type LiveMode = "live" | "polling" | "paused";
export type ChangeListener = { readonly onChange?: (entry: FeedEntry) => void; readonly onRestart?: () => void };
export type ChangesStatus = { readonly mode: LiveMode; readonly error: string };

export const POLL_MS = 5000;
const STREAM_RETRY_MS = 60000;
const STALL_MS = 45000;
const STOP = new Set([401, 403, 404]);
const RESTART = new Set([410, 422]);

type Handlers = { readonly onChange: (entry: FeedEntry) => void; readonly onRestart: () => void };
type Outcome = "reconnect" | "restart" | "closed" | "failed";
type Follow = {
  readonly token: string;
  readonly signal: AbortSignal;
  readonly cursor: RefObject<string>;
  readonly handlers: RefObject<Handlers>;
  readonly setMode: (mode: LiveMode) => void;
  readonly setError: (message: string) => void;
};

class Stopped extends Error {}

const wait = (ms: number, signal: AbortSignal) => new Promise<void>(resolve => {
  const timer = setTimeout(done, ms);
  function done() { clearTimeout(timer); signal.removeEventListener("abort", done); resolve(); }
  signal.addEventListener("abort", done);
});

const statusOf = (cause: unknown) => cause instanceof HTTPError ? cause.response.status : 0;

async function headCursor(o: Follow): Promise<string> {
  for (let attempt = 0; !o.signal.aborted; attempt++) {
    try {
      const raw = await api(o.token).get("changes", { signal: o.signal }).json();
      return feedPageSchema.parse(raw).cursor;
    } catch (cause: unknown) {
      if (STOP.has(statusOf(cause))) throw cause;
      if (!o.signal.aborted) o.setError(await errorMessage(cause));
      await wait(nextDelay(attempt), o.signal);
    }
  }
  return "";
}

function handle(o: Follow, item: StreamEvent): Outcome | null {
  if (item.event === "reconnect") return "reconnect";
  if (item.event === "restarted") return "restart";
  if (item.event === "closed") return "closed";
  let data: unknown = null;
  try { data = JSON.parse(item.data); } catch { return null; }
  if (item.event === "cursor") {
    const parsed = feedCursorSchema.safeParse(data);
    if (parsed.success) o.cursor.current = parsed.data.cursor;
  } else if (item.event === "change") {
    const parsed = feedEntrySchema.safeParse(data);
    if (parsed.success) o.handlers.current.onChange(parsed.data);
  }
  return null;
}

async function openStream(o: Follow): Promise<{ outcome: Outcome; received: boolean }> {
  const stream = new AbortController();
  const stop = () => stream.abort();
  o.signal.addEventListener("abort", stop);
  let stall = setTimeout(stop, STALL_MS), received = false;
  try {
    const release = artifactReleaseId();
    const response = await fetch(`/api/changes/stream?after=${encodeURIComponent(o.cursor.current)}`, {
      headers: { Accept: "text/event-stream", Authorization: `Bearer ${o.token}`, ...(release ? { "X-Casefile-Release": release } : {}) },
      cache: "no-store", signal: stream.signal,
    });
    if (RESTART.has(response.status)) return { outcome: "restart", received };
    if (STOP.has(response.status)) {
      const detail = z.object({ detail: z.string() }).safeParse(await response.json().catch(() => null));
      if (detail.success) reportIdentityRefusal(detail.data.detail, o.token);
      throw new Stopped(detail.success ? detail.data.detail : `Request failed (${response.status})`);
    }
    if (!response.ok || !response.body) return { outcome: "failed", received };
    o.setMode("live");
    o.setError("");
    const reader = response.body.getReader(), decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return { outcome: "failed", received };
      received = true;
      clearTimeout(stall);
      stall = setTimeout(stop, STALL_MS);
      const parsed = parseEvents(decoder.decode(value, { stream: true }), buffer);
      buffer = parsed.buffer;
      for (const item of parsed.events) {
        const outcome = handle(o, item);
        if (outcome) return { outcome, received };
      }
    }
  } catch (cause: unknown) {
    if (cause instanceof Stopped) throw cause;
    return { outcome: "failed", received };
  } finally {
    clearTimeout(stall);
    o.signal.removeEventListener("abort", stop);
    stream.abort();
  }
}

async function poll(o: Follow): Promise<"restart" | null> {
  try {
    for (let more = true; more && !o.signal.aborted;) {
      const raw = await api(o.token).get("changes",
        { searchParams: { after: o.cursor.current, limit: 100 }, signal: o.signal }).json();
      if (o.signal.aborted) return null;
      const page = feedPageSchema.parse(raw);
      for (const entry of page.entries) o.handlers.current.onChange(entry);
      o.cursor.current = page.cursor;
      more = page.more;
    }
    o.setError("");
  } catch (cause: unknown) {
    if (o.signal.aborted) return null;
    if (RESTART.has(statusOf(cause))) return "restart";
    if (STOP.has(statusOf(cause))) throw cause;
    o.setError(await errorMessage(cause));
  }
  return null;
}

async function follow(o: Follow) {
  const streamable = typeof ReadableStream !== "undefined" && typeof TextDecoder !== "undefined";
  let failures = 0, retryStreamAt = streamable ? 0 : Infinity, first = true;
  const restart = () => { o.cursor.current = ""; o.handlers.current.onRestart(); };
  while (!o.signal.aborted) {
    if (!o.cursor.current) {
      o.cursor.current = await headCursor(o);
      // A change between the first screen read and this head would otherwise wait for the next one.
      if (first && o.cursor.current && !o.signal.aborted) o.handlers.current.onRestart();
      first = false;
    }
    if (o.signal.aborted) return;
    if (Date.now() >= retryStreamAt) {
      const retrying = retryStreamAt > 0;
      const { outcome, received } = await openStream(o);
      if (o.signal.aborted) return;
      if (received) failures = 0;
      if (outcome === "reconnect") { retryStreamAt = 0; continue; }
      if (outcome === "restart") { restart(); continue; }
      if (outcome === "closed") { o.setMode("paused"); o.handlers.current.onRestart(); return; }
      failures += 1;
      if (!retrying && failures < 2) { await wait(nextDelay(failures - 1), o.signal); continue; }
      failures = 0;
      retryStreamAt = Date.now() + STREAM_RETRY_MS;
    }
    o.setMode("polling");
    if (await poll(o) === "restart") { restart(); continue; }
    await wait(POLL_MS, o.signal);
  }
}

export function useChangeFeed(token: string, enabled: boolean, onChange: (entry: FeedEntry) => void,
  onRestart: () => void): ChangesStatus {
  const [mode, setMode] = useState<LiveMode>("paused");
  const [error, setError] = useState("");
  const [hidden, setHidden] = useState(() => typeof document !== "undefined" && document.hidden);
  const cursor = useRef("");
  const handlers = useRef<Handlers>({ onChange, onRestart });
  handlers.current = { onChange, onRestart };
  useEffect(() => {
    const update = () => setHidden(document.hidden);
    document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, []);
  useEffect(() => { cursor.current = ""; setError(""); }, [token, enabled]);
  useEffect(() => {
    setMode("paused");
    if (!token || !enabled || hidden) return;
    const controller = new AbortController(), signal = controller.signal;
    const guard = <T,>(set: (value: T) => void) => (value: T) => { if (!signal.aborted) set(value); };
    void follow({ token, signal, cursor, handlers, setMode: guard(setMode), setError: guard(setError) })
      .catch(async (cause: unknown) => {
        const message = await errorMessage(cause);
        if (signal.aborted) return;
        setMode("paused");
        setError(message);
      });
    return () => controller.abort();
  }, [token, enabled, hidden]);
  return useMemo(() => ({ mode, error }), [mode, error]);
}

type ChangesHub = { readonly status: ChangesStatus; readonly subscribe: (listener: RefObject<ChangeListener>) => () => void };
const ChangesContext = createContext<ChangesHub | null>(null);
const PAUSED: ChangesStatus = { mode: "paused", error: "" };

export function ChangesProvider({ children }: { readonly children: ReactNode }) {
  const signedIn = useContext(SessionContext);
  const token = signedIn?.token ?? "";
  const enabled = signedIn !== null && signedIn.session.team !== null
    && signedIn.config.deployment_profile !== "preproduction_console";
  const listeners = useRef(new Set<RefObject<ChangeListener>>());
  const onChange = useCallback((entry: FeedEntry) => {
    for (const listener of [...listeners.current]) listener.current.onChange?.(entry);
  }, []);
  const onRestart = useCallback(() => {
    for (const listener of [...listeners.current]) listener.current.onRestart?.();
  }, []);
  const status = useChangeFeed(token, enabled, onChange, onRestart);
  const subscribe = useCallback((listener: RefObject<ChangeListener>) => {
    listeners.current.add(listener);
    return () => { listeners.current.delete(listener); };
  }, []);
  const hub = useMemo(() => ({ status, subscribe }), [status, subscribe]);
  return createElement(ChangesContext.Provider, { value: hub }, children);
}

export function useChanges(listener?: ChangeListener): ChangesStatus {
  const hub = useContext(ChangesContext);
  const latest = useRef<ChangeListener>(listener ?? {});
  latest.current = listener ?? {};
  const subscribe = hub?.subscribe;
  useEffect(() => subscribe?.(latest), [subscribe]);
  return hub?.status ?? PAUSED;
}

import { useSyncExternalStore } from "react";

export type GraphCommandResult = { readonly ok: boolean; readonly message: string };
export type GraphCommands = {
  readonly expand: (objectId: string) => Promise<GraphCommandResult>;
  readonly findPath: (fromId: string, toId: string) => Promise<GraphCommandResult>;
  readonly filterTypes: (typeIds: readonly string[]) => GraphCommandResult;
  readonly select: (objectIds: readonly string[]) => GraphCommandResult;
};

export const GRAPH_NOT_OPEN = "The graph is not open.";
const WAIT_MS = 10000;

type Registration = { readonly commands: GraphCommands; readonly search: string };

let current: Registration | null = null;
const listeners = new Set<() => void>();

function changed(): void {
  for (const listener of [...listeners]) listener();
}

export function registerGraphCommands(commands: GraphCommands, search: string): () => void {
  const registration: Registration = { commands, search };
  current = registration;
  changed();
  return () => {
    if (current !== registration) return;
    current = null;
    changed();
  };
}

export function currentGraphCommands(): GraphCommands | null {
  return current?.commands ?? null;
}

export function currentGraphSearch(): string | null {
  return current?.search ?? null;
}

export function subscribeGraphCommands(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function useGraphCommands(): GraphCommands | null {
  return useSyncExternalStore(subscribeGraphCommands, currentGraphCommands, () => null);
}

export function waitForGraphCommands(options?: {
  readonly signal?: AbortSignal; readonly timeoutMs?: number; readonly search?: string;
}): Promise<GraphCommands> {
  const search = options?.search;
  const ready = () => current !== null && (search === undefined || current.search === search)
    ? current.commands : null;
  const found = ready();
  if (found) return Promise.resolve(found);
  const signal = options?.signal;
  if (signal?.aborted) return Promise.reject(new Error(GRAPH_NOT_OPEN));
  return new Promise<GraphCommands>((resolve, reject) => {
    const finish = () => {
      clearTimeout(timer);
      unsubscribe();
      signal?.removeEventListener("abort", fail);
    };
    const fail = () => { finish(); reject(new Error(GRAPH_NOT_OPEN)); };
    const unsubscribe = subscribeGraphCommands(() => {
      const commands = ready();
      if (!commands) return;
      finish();
      resolve(commands);
    });
    const timer = setTimeout(fail, options?.timeoutMs ?? WAIT_MS);
    signal?.addEventListener("abort", fail, { once: true });
  });
}

import type { GraphHookState } from "./graphHook";

declare global {
  interface Window { __ontographGraph?: GraphHookState }
}

export function installGraphHook(read: () => GraphHookState): () => void {
  Object.defineProperty(window, "__ontographGraph", { configurable: true, get: read });
  return () => { delete window.__ontographGraph; };
}

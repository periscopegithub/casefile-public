import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Presentation } from "../api/contracts";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { usePresentation } from "../api/usePresentation";
import { MAX_CANVAS, analyzePath, isNotFound, loadSlice } from "./graphApi";
import type { GraphAnalysisData, GraphLinkType } from "./graphApi";
import {
  EMPTY_GRAPH, collapseTargets, linkLabel, mergeSlice, toNode, togglePinned, withoutNodes,
} from "./graphModel";
import type { GraphData } from "./graphModel";

export const CANVAS_FULL = "The canvas holds at most 100 entities. Remove some first.";
export const NOT_LOADED = "Could not load that entity.";

export type LoadOutcome = {
  readonly ok: true; readonly added: readonly string[]; readonly removed: readonly string[];
  readonly truncated: boolean;
} | { readonly ok: false; readonly message: string; readonly notFound: boolean };

export type GraphDataState = {
  readonly data: GraphData; readonly degrees: ReadonlyMap<string, number>;
  readonly sourceLabels: ReadonlyMap<string, string>;
  readonly linkTypes: readonly GraphLinkType[]; readonly loading: boolean;
  readonly expand: (id: string) => Promise<LoadOutcome>;
  readonly load: (ids: readonly string[], options?: { readonly replace?: boolean }) => Promise<LoadOutcome>;
  readonly analyze: (from: string, to: string) => Promise<GraphAnalysisData>;
  readonly remove: (id: string) => void; readonly collapse: (id: string) => void;
  readonly togglePin: (id: string) => void;
  readonly place: (positions: readonly {
    readonly id: string; readonly x: number; readonly y: number; readonly pinned: boolean;
  }[]) => void;
};

type Lookups = {
  readonly degrees: ReadonlyMap<string, number>; readonly sourceLabels: ReadonlyMap<string, string>;
  readonly linkTypes: readonly GraphLinkType[];
};

const NOTHING: LoadOutcome = { ok: true, added: [], removed: [], truncated: false };
const EMPTY_LOOKUPS: Lookups = { degrees: new Map(), sourceLabels: new Map(), linkTypes: [] };

function restyle(data: GraphData, presentation: Presentation | null, types: readonly GraphLinkType[]): GraphData {
  let changed = false;
  for (const node of data.nodes) {
    const styled = toNode({ id: node.id, type_id: node.typeId, name: node.label }, presentation);
    if (styled.color === node.color && styled.icon === node.icon) continue;
    node.color = styled.color;
    node.icon = styled.icon;
    changed = true;
  }
  for (const link of data.links) {
    const label = linkLabel(link.typeId, presentation, types);
    if (label === link.label) continue;
    link.label = label;
    changed = true;
  }
  return changed ? { nodes: [...data.nodes], links: [...data.links] } : data;
}

function mergeTypes(known: readonly GraphLinkType[], incoming: readonly GraphLinkType[]): readonly GraphLinkType[] {
  const fresh = incoming.filter(type => !known.some(item => item.id === type.id && item.version === type.version));
  return fresh.length > 0 ? [...known, ...fresh] : known;
}

export function useGraphData(): GraphDataState {
  const api = useApi();
  const { presentation } = usePresentation();
  const [data, setData] = useState<GraphData>(EMPTY_GRAPH);
  const [lookups, setLookups] = useState<Lookups>(EMPTY_LOOKUPS);
  const [running, setRunning] = useState(0);
  const dataRef = useRef<GraphData>(EMPTY_GRAPH);
  const lookupsRef = useRef<Lookups>(EMPTY_LOOKUPS);
  const presentationRef = useRef(presentation);
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const controller = useRef(new AbortController());

  useEffect(() => {
    const mounted = new AbortController();
    controller.current = mounted;
    return () => mounted.abort();
  }, []);

  const commit = useCallback((next: GraphData) => {
    if (next === dataRef.current) return;
    dataRef.current = next;
    if (!controller.current.signal.aborted) setData(next);
  }, []);

  useEffect(() => {
    presentationRef.current = presentation;
    commit(restyle(dataRef.current, presentation, lookupsRef.current.linkTypes));
  }, [presentation, commit]);

  const serialized = useCallback(<T,>(run: (signal: AbortSignal) => Promise<T>): Promise<T> => {
    const signal = controller.current.signal;
    const next = queue.current.catch(() => undefined).then(async () => {
      if (!signal.aborted) setRunning(count => count + 1);
      try {
        return await run(signal);
      } finally {
        if (!signal.aborted) setRunning(count => count - 1);
      }
    });
    queue.current = next;
    return next;
  }, []);

  const request = useCallback((plan: () => readonly string[] | LoadOutcome, expandId: string | null,
    replace: boolean) => serialized(async (signal): Promise<LoadOutcome> => {
    const ids = plan();
    if ("ok" in ids) return ids;
    try {
      const slice = await loadSlice(api, { node_ids: ids, expand_id: expandId, drop_missing: true }, signal);
      if (signal.aborted) return NOTHING;
      const merged = mergeSlice(dataRef.current, slice, ids, presentationRef.current, { replace });
      const previous = lookupsRef.current;
      const degrees = new Map(previous.degrees);
      for (const [id, degree] of Object.entries(slice.degrees)) degrees.set(id, degree);
      const sourceLabels = new Map(previous.sourceLabels);
      for (const [id, label] of Object.entries(slice.source_labels)) sourceLabels.set(id, label);
      lookupsRef.current = { degrees, sourceLabels, linkTypes: mergeTypes(previous.linkTypes, slice.link_types) };
      setLookups(lookupsRef.current);
      commit(merged.data);
      return { ok: true, added: merged.added, removed: merged.removed, truncated: slice.truncated };
    } catch (error: unknown) {
      if (signal.aborted) return NOTHING;
      if (isNotFound(error)) return { ok: false, message: NOT_LOADED, notFound: true };
      return { ok: false, message: await errorMessage(error), notFound: false };
    }
  }), [api, serialized, commit]);

  const expand = useCallback((id: string) => request(() => {
    const canvas = dataRef.current.nodes.map(node => node.id);
    if (canvas.includes(id)) return canvas;
    if (canvas.length >= MAX_CANVAS) return { ok: false, message: CANVAS_FULL, notFound: false };
    return [...canvas, id];
  }, id, false), [request]);

  const load = useCallback((ids: readonly string[], options?: { readonly replace?: boolean }) => {
    const distinct = [...new Set(ids)];
    const replace = options?.replace === true;
    if (distinct.length > MAX_CANVAS) {
      return Promise.resolve<LoadOutcome>({ ok: false, message: CANVAS_FULL, notFound: false });
    }
    if (distinct.length === 0 && !replace) return Promise.resolve(NOTHING);
    if (distinct.length === 0) {
      return serialized(async (): Promise<LoadOutcome> => {
        const removed = dataRef.current.nodes.map(node => node.id);
        commit(EMPTY_GRAPH);
        return { ok: true, added: [], removed, truncated: false };
      });
    }
    return request(() => distinct, null, replace);
  }, [request, serialized, commit]);

  const analyze = useCallback((from: string, to: string) =>
    analyzePath(api, from, to, controller.current.signal), [api]);

  const remove = useCallback((id: string) => {
    commit(withoutNodes(dataRef.current, new Set([id])));
  }, [commit]);

  const collapse = useCallback((id: string) => {
    commit(withoutNodes(dataRef.current, collapseTargets(dataRef.current, id)));
  }, [commit]);

  const togglePin = useCallback((id: string) => {
    commit(togglePinned(dataRef.current, id));
  }, [commit]);

  const place = useCallback((positions: readonly {
    readonly id: string; readonly x: number; readonly y: number; readonly pinned: boolean;
  }[]) => {
    const current = dataRef.current;
    const byId = new Map(current.nodes.map(node => [node.id, node]));
    let placed = false;
    for (const position of positions) {
      const node = byId.get(position.id);
      if (!node) continue;
      node.x = position.x;
      node.y = position.y;
      if (position.pinned) {
        node.fx = position.x;
        node.fy = position.y;
      } else {
        delete node.fx;
        delete node.fy;
      }
      placed = true;
    }
    if (placed) commit({ nodes: [...current.nodes], links: current.links });
  }, [commit]);

  return useMemo(() => ({
    data, degrees: lookups.degrees, sourceLabels: lookups.sourceLabels, linkTypes: lookups.linkTypes,
    loading: running > 0, expand, load, analyze, remove, collapse, togglePin, place,
  }), [data, lookups, running, expand, load, analyze, remove, collapse, togglePin, place]);
}

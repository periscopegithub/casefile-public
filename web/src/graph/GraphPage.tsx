import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Network } from "lucide-react";
import { parseAsArrayOf, parseAsString, useQueryStates } from "nuqs";
import { useLocation, useNavigate } from "react-router";
import { toast } from "sonner";
import type { EntityHit } from "../api/contracts";
import { errorMessage } from "../api/client";
import { useApi, useSession } from "../api/session";
import { usePresentation } from "../api/usePresentation";
import { useViewContext } from "../copilot/viewContext";
import { FloatingEntityCard } from "../entities/FloatingEntityCard";
import type { GraphView } from "../graphContracts";
import { ProposalDialog } from "../proposals/ProposalDialog";
import { linkDraft, retireDraft } from "../proposals/proposalDraft";
import type { ProposalDraft } from "../proposals/proposalDraft";
import { href } from "../router/routes";
import { GraphCanvas } from "./GraphCanvas";
import type { GraphMethods } from "./GraphCanvas";
import { registerGraphCommands } from "./GraphCommands";
import type { GraphCommandResult, GraphCommands } from "./GraphCommands";
import { MAX_CANVAS, isNotFound, readView } from "./graphApi";
import { SELECTION_COLOR, nodeAlpha, nodeRadius } from "./graphDraw";
import type { DrawState } from "./graphDraw";
import { graphHookEnabled } from "./graphHook";
import type { GraphHookState } from "./graphHook";
import {
  NO_HIGHLIGHTS, endId, linkTypeRows, linkVisible, nodeVisible, pathHighlight, toDraftObject, topHighlight, typeRows,
  viewState,
} from "./graphModel";
import type { GraphData, GraphLink, GraphNode, Highlights, LiveRequest } from "./graphModel";
import { GraphToolbar } from "./GraphToolbar";
import { graphViewSnapshot } from "./graphView";
import { preloadIcons } from "./iconCache";
import { LinkTooltip } from "./LinkTooltip";
import { RadialMenu } from "./RadialMenu";
import { SelectionPill } from "./SelectionPill";
import { useGraphData } from "./useGraphData";
import type { LoadOutcome } from "./useGraphData";
import { useGraphLiveUpdates } from "./useGraphLiveUpdates";

const NO_PATH = "No path within 6 hops";
const PATH_PARTIAL = "No path found; the search covered only part of the graph.";
const PATH_TOO_BIG = "The path doesn't fit on the canvas: it holds at most 100 entities.";
const SOME_LEFT_OUT = "Some connections were left out: the canvas holds at most 100 entities and 500 links.";
const NOT_LOADED = "Could not load that entity.";
const VIEW_MISSING = "That saved view could not be found.";
const NONE_ON_CANVAS = "None of those entities are on the canvas.";
const HIDES_EVERYTHING = "Filter would hide every entity on the canvas — left unchanged.";

const MAX_SEEDS = 10;
const MAX_SELECTION = 10;
const SEED_GAP_MS = 150;
const PATH_DELAY_MS = 300;
const FIT_DELAY_MS = 500;
// The fit takes 400 ms and force-graph repaints its pointer canvas at most every 800 ms.
const SETTLE_MS = 1300;
const PULSE_DELAY_MS = 300;
const PULSE_MS = 700;
const URL_PATH_TOAST_MS = 15000;
// force-graph applies its own zoom in an update debounced by 1 ms after new data.
const VIEWPORT_DELAY_MS = 20;

const urlParsers = {
  seed: parseAsArrayOf(parseAsString, ","), pathFrom: parseAsString, pathTo: parseAsString, view: parseAsString,
};

type Pulse = { readonly color: string; readonly startedAt: number; readonly durationMs: number };
type Placed = { readonly link: GraphLink; readonly x: number; readonly y: number };
type Opened = { readonly id: string; readonly name: string; readonly version: number };
type PathOrigin = "pill" | "url" | "command";

const sleep = (ms: number) => new Promise<void>(resolve => { setTimeout(resolve, ms); });

function cleanId(raw: string): string | null {
  const id = raw.trim();
  return id.length > 0 && Array.from(id).length <= 80 && !id.includes("\u0000") ? id : null;
}

function seedList(seed: readonly string[] | null, from: string | null, to: string | null): string[] {
  const ids: string[] = [];
  for (const raw of seed ?? []) {
    const id = cleanId(raw);
    if (id !== null && !ids.includes(id) && ids.length < MAX_SEEDS) ids.push(id);
  }
  for (const raw of [from, to]) {
    const id = raw === null ? null : cleanId(raw);
    if (id !== null && !ids.includes(id)) ids.push(id);
  }
  return ids;
}

function pathPair(from: string | null, to: string | null): readonly [string, string] | null {
  const source = from === null ? null : cleanId(from);
  const target = to === null ? null : cleanId(to);
  return source !== null && target !== null && source !== target ? [source, target] : null;
}

function neighbourhood(data: GraphData, id: string): string[] {
  const ids = [id];
  for (const link of data.links) {
    const source = endId(link.source), target = endId(link.target);
    const other = source === id ? target : target === id ? source : null;
    if (other !== null && !ids.includes(other)) ids.push(other);
  }
  return ids;
}

const pinnedNode = (node: GraphNode) => node.fx !== null && node.fx !== undefined;

export function GraphPage() {
  const api = useApi();
  const { config } = useSession();
  const { presentation } = usePresentation();
  const location = useLocation();
  const navigate = useNavigate();
  const [query, setQuery] = useQueryStates(urlParsers, { shallow: false });
  const graph = useGraphData();
  const { data } = graph;

  const [hiddenTypes, setHiddenTypes] = useState<ReadonlySet<string>>(() => new Set());
  const [hiddenLinkTypes, setHiddenLinkTypes] = useState<ReadonlySet<string>>(() => new Set());
  const [scaleByConnections, setScaleByConnections] = useState(false);
  const [showLinkLabels, setShowLinkLabels] = useState(true);
  const [selection, setSelection] = useState<readonly string[]>([]);
  const [highlights, setHighlights] = useState<Highlights>(NO_HIGHLIGHTS);
  const [pulses, setPulses] = useState<ReadonlyMap<string, Pulse>>(() => new Map());
  const [card, setCard] = useState<GraphNode | null>(null);
  const [radial, setRadial] = useState<{ readonly node: GraphNode; readonly at: { x: number; y: number } } | null>(null);
  const [hovered, setHovered] = useState<Placed | null>(null);
  const [pinnedLink, setPinnedLink] = useState<Placed | null>(null);
  const [proposal, setProposal] = useState<ProposalDraft | null>(null);
  const [openView, setOpenView] = useState<Opened | null>(null);
  const [pathLoading, setPathLoading] = useState(false);
  const [dimensions, setDimensions] = useState({ width: 800, height: 600 });
  const [iconsReady, setIconsReady] = useState(0);
  const [hookOn] = useState(() => graphHookEnabled(import.meta.env.MODE, location.search, config));
  const [tick, setTick] = useState(0);

  const graphMethods = useRef<GraphMethods | undefined>(undefined);
  const container = useRef<HTMLDivElement>(null);
  const mouse = useRef({ x: 0, y: 0 });
  const hoveredLink = useRef<GraphLink | null>(null);
  const dataRef = useRef(data);
  dataRef.current = data;
  const searchRef = useRef(location.search);
  searchRef.current = location.search;
  const mounted = useRef(true);
  const waiters = useRef<{ readonly tick: number; readonly resolve: () => void }[]>([]);
  const nextTick = useRef(0);
  const graphRef = useRef(graph);
  graphRef.current = graph;
  const registered = useRef<string | null>(null);
  const loaded = useRef<{ view: string | null; seeds: string; path: string }>({ view: null, seeds: "", path: "" });
  const urlRun = useRef(0);
  const busy = useRef(false);
  const unregister = useRef<(() => void) | null>(null);
  const settled = useRef(false);
  const settleRun = useRef(0);
  const pendingViewport = useRef<GraphView["state"]["viewport"] | null>(null);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    const ready = waiters.current.filter(waiter => waiter.tick <= tick);
    if (ready.length === 0) return;
    waiters.current = waiters.current.filter(waiter => waiter.tick > tick);
    for (const waiter of ready) waiter.resolve();
  });

  // Resolves after the render that holds this tick: a pending effect of an earlier commit must not resolve it.
  const committed = useCallback(() => new Promise<void>(resolve => {
    const target = ++nextTick.current;
    waiters.current.push({ tick: target, resolve });
    setTick(target);
  }), []);

  const unsettle = useCallback(() => {
    settleRun.current += 1;
    settled.current = false;
  }, []);

  useEffect(() => { unsettle(); }, [data, unsettle]);

  useEffect(() => {
    let live = true;
    const icons = Object.values(presentation?.object_types ?? {}).map(type => type.icon);
    void preloadIcons([...icons, "Circle"]).then(() => { if (live) setIconsReady(count => count + 1); });
    return () => { live = false; };
  }, [presentation]);

  useEffect(() => {
    const element = container.current;
    if (!element) return;
    const observer = new ResizeObserver(entries => {
      for (const entry of entries) {
        const width = Math.round(entry.contentRect.width), height = Math.round(entry.contentRect.height);
        if (width > 0 && height > 0) {
          setDimensions(previous => previous.width === width && previous.height === height ? previous
            : { width, height });
        }
      }
    });
    observer.observe(element);
    const onMove = (event: MouseEvent) => {
      mouse.current = { x: event.clientX, y: event.clientY };
      const link = hoveredLink.current;
      if (link) setHovered({ link, x: event.clientX, y: event.clientY });
    };
    element.addEventListener("mousemove", onMove);
    return () => {
      observer.disconnect();
      element.removeEventListener("mousemove", onMove);
    };
  }, []);

  const byId = useMemo(() => new Map(data.nodes.map(node => [node.id, node])), [data]);
  const selected = useMemo(() => selection.filter(id => byId.has(id)), [selection, byId]);
  const visibleNodeIds = useMemo(() => data.nodes.filter(node => nodeVisible(node, hiddenTypes)).map(node => node.id),
    [data, hiddenTypes]);
  const visibleLinkIds = useMemo(() => data.links.filter(link => linkVisible(link, byId, hiddenTypes, hiddenLinkTypes))
    .map(link => link.id), [data, byId, hiddenTypes, hiddenLinkTypes]);
  const top = useMemo(() => topHighlight(highlights), [highlights]);
  const draw = useMemo<DrawState>(() => ({
    highlights, selection: new Set(selected), pulses, showLinkLabels, now: Date.now(),
  }), [highlights, selected, pulses, showLinkLabels, iconsReady]);

  const snapshot = useMemo(() => graphViewSnapshot({
    nodeIds: visibleNodeIds, linkIds: visibleLinkIds, selection: selected, hiddenTypeIds: [...hiddenTypes],
    hiddenLinkTypeIds: [...hiddenLinkTypes], highlight: top, focusId: card?.id ?? null,
  }), [visibleNodeIds, visibleLinkIds, selected, hiddenTypes, hiddenLinkTypes, top, card]);
  useViewContext(snapshot);

  const schedulePulse = useCallback((id: string, color: string, durationMs: number) => {
    setPulses(current => new Map(current).set(id, { color, startedAt: Date.now(), durationMs }));
    setTimeout(() => {
      if (!mounted.current) return;
      setPulses(current => {
        if (!current.has(id)) return current;
        const next = new Map(current);
        next.delete(id);
        return next;
      });
    }, durationMs + 20);
  }, []);

  const fit = useCallback(() => { graphMethods.current?.zoomToFit(400, 120); }, []);
  const applyViewport = useCallback((viewport: GraphView["state"]["viewport"]) => {
    const methods = graphMethods.current;
    if (!methods) return;
    methods.centerAt(viewport.x, viewport.y);
    methods.zoom(viewport.zoom);
  }, []);
  const clearPath = useCallback(() => setHighlights(current => current.path.nodes.length === 0 ? current
    : { ...current, path: NO_HIGHLIGHTS.path }), []);

  const expandOne = useCallback(async (id: string, highlight: boolean): Promise<LoadOutcome> => {
    const outcome = await graph.expand(id);
    if (!outcome.ok) return outcome;
    if (outcome.truncated) toast(SOME_LEFT_OUT);
    await committed();
    if (highlight) {
      setHighlights(current => ({ ...current,
        expansion: { nodes: neighbourhood(dataRef.current, id), subject: id } }));
    }
    setTimeout(fit, FIT_DELAY_MS);
    return outcome;
  }, [graph, committed, fit]);

  const expandWithToast = useCallback((id: string) => {
    void expandOne(id, false).then(outcome => { if (!outcome.ok) toast.error(outcome.message); });
  }, [expandOne]);

  const runPath = useCallback(async (from: string, to: string, origin: PathOrigin): Promise<GraphCommandResult> => {
    const failed = (message: string): GraphCommandResult => {
      toast.error(message);
      return { ok: false, message };
    };
    setPathLoading(true);
    clearPath();
    try {
      const analysis = await graph.analyze(from, to);
      if (analysis.status !== "found") {
        return failed(analysis.status === "limit_reached" && !analysis.graph_complete ? PATH_PARTIAL : NO_PATH);
      }
      const path = pathHighlight(analysis);
      const canvas = dataRef.current.nodes.map(node => node.id);
      const missing = path.nodes.filter(id => !canvas.includes(id));
      if (missing.length > 0) {
        if (canvas.length + missing.length > MAX_CANVAS) return failed(PATH_TOO_BIG);
        const outcome = await graph.load([...canvas, ...missing]);
        if (!outcome.ok) return failed(outcome.message);
      }
      setHighlights({ ...NO_HIGHLIGHTS, path });
      if (origin !== "url") setSelection([]);
      setTimeout(fit, origin === "url" ? 600 : FIT_DELAY_MS);
      const hops = (analysis.paths[0]?.edge_ids ?? analysis.edge_ids).length;
      const count = Math.max(analysis.paths.length, 1);
      const message = origin === "url" ? `Path highlighted: ${hops} hops.`
        : count > 1 ? `${count} paths found: ${hops} hops each.` : `Path found: ${hops} hops.`;
      toast.success(message, origin === "url" ? { duration: URL_PATH_TOAST_MS } : undefined);
      return { ok: true, message };
    } catch (error: unknown) {
      return failed(isNotFound(error) ? NOT_LOADED : await errorMessage(error));
    } finally {
      if (mounted.current) setPathLoading(false);
    }
  }, [graph, clearPath, fit]);

  const openSaved = useCallback(async (view: GraphView) => {
    const outcome = await graph.load(view.state.nodes.map(node => node.id), { replace: true });
    if (!outcome.ok) {
      toast.error(outcome.message);
      return;
    }
    graph.place(view.state.nodes);
    setHiddenTypes(new Set(view.state.hidden_types));
    setHiddenLinkTypes(new Set(view.state.hidden_link_types));
    setHighlights(NO_HIGHLIGHTS);
    setSelection([]);
    setOpenView({ id: view.id, name: view.name, version: view.version });
    if (outcome.truncated) toast(SOME_LEFT_OUT);
    pendingViewport.current = view.state.viewport;
    await committed();
    await sleep(VIEWPORT_DELAY_MS);
    applyViewport(view.state.viewport);
  }, [graph, committed, applyViewport]);

  const actions = useRef({ expandOne, runPath, presentation, schedulePulse, hiddenTypes });
  actions.current = { expandOne, runPath, presentation, schedulePulse, hiddenTypes };

  const commands = useMemo<GraphCommands>(() => ({
    expand: async objectId => {
      const outcome = await actions.current.expandOne(objectId, true);
      if (!outcome.ok) return { ok: false, message: outcome.message };
      const added = outcome.added.filter(id => id !== objectId);
      setTimeout(() => {
        for (const id of added) actions.current.schedulePulse(id, SELECTION_COLOR, PULSE_MS);
      }, PULSE_DELAY_MS);
      const name = dataRef.current.nodes.find(node => node.id === objectId)?.label ?? objectId;
      if (added.length === 0) return { ok: true, message: `${name} has no new connections to add.` };
      return { ok: true,
        message: `Expanded ${name}: added ${added.length} new connection${added.length === 1 ? "" : "s"}.` };
    },
    findPath: async (fromId, toId) => {
      const canvas = dataRef.current.nodes.map(node => node.id);
      const missing = [fromId, toId].filter((id, index, all) => !canvas.includes(id) && all.indexOf(id) === index);
      if (missing.length > 0) {
        const outcome = await graphRef.current.load([...canvas, ...missing]);
        if (!outcome.ok) return { ok: false, message: outcome.message };
      }
      return actions.current.runPath(fromId, toId, "command");
    },
    filterTypes: typeIds => {
      const current = dataRef.current;
      const wanted = new Set(typeIds);
      const hidden = typeRows(current, actions.current.presentation, new Set()).map(row => row.id)
        .filter(id => !wanted.has(id));
      if (current.nodes.length > 0 && current.nodes.every(node => hidden.includes(node.typeId))) {
        return { ok: false, message: HIDES_EVERYTHING };
      }
      setHiddenTypes(new Set(hidden));
      const types = actions.current.presentation?.object_types ?? {};
      const labels = typeIds.map(id => Object.hasOwn(types, id) ? types[id]?.label ?? id : id);
      return { ok: true, message: `Showing only: ${labels.join(", ")}.` };
    },
    select: objectIds => {
      const canvas = new Set(dataRef.current.nodes.map(node => node.id));
      const present = [...new Set(objectIds)].filter(id => canvas.has(id)).slice(0, MAX_SELECTION);
      if (present.length === 0) return { ok: false, message: NONE_ON_CANVAS };
      setSelection(present);
      for (const id of present) actions.current.schedulePulse(id, SELECTION_COLOR, PULSE_MS);
      return { ok: true, message: `Selected ${present.length} entities on the canvas.` };
    },
  }), []);

  const register = useCallback((search: string) => {
    if (unregister.current && registered.current === search) return;
    unregister.current = registerGraphCommands(commands, search);
    registered.current = search;
  }, [commands]);
  const pause = useCallback(() => {
    unregister.current?.();
    unregister.current = null;
    registered.current = null;
  }, []);
  useEffect(() => () => {
    unregister.current?.();
    unregister.current = null;
  }, []);

  const seeds = useMemo(() => seedList(query.seed, query.pathFrom, query.pathTo),
    [query.seed, query.pathFrom, query.pathTo]);
  const seedKey = JSON.stringify(seeds);
  const pair = pathPair(query.pathFrom, query.pathTo);
  const pathKey = pair ? JSON.stringify(pair) : "";
  const viewId = query.view;
  const search = location.search;

  useEffect(() => {
    const ids = JSON.parse(seedKey) as string[];
    const path = pathKey ? JSON.parse(pathKey) as [string, string] : null;
    const previous = loaded.current;
    const viewChanged = viewId !== previous.view;
    const seedsChanged = seedKey !== previous.seeds && ids.length > 0;
    const pathChanged = pathKey !== previous.path && path !== null;
    loaded.current = { view: viewId, seeds: ids.length > 0 ? seedKey : "", path: path ? pathKey : "" };
    if (!(viewChanged && viewId !== null) && !seedsChanged && !pathChanged) {
      if (!busy.current) register(search);
      return;
    }
    // Started on a timer so that StrictMode's effect replay cancels the first pass before any request.
    let started = false;
    const timer = setTimeout(() => {
      started = true;
      const run = ++urlRun.current;
      const current = () => mounted.current && run === urlRun.current;
      busy.current = true;
      pause();
      unsettle();
      void (async () => {
        if (viewChanged && viewId !== null) {
          try {
            const view = await readView(api, viewId);
            if (current()) await openSaved(view);
          } catch (error: unknown) {
            if (current()) toast.error(isNotFound(error) ? VIEW_MISSING : await errorMessage(error));
          }
        }
        if (current() && seedsChanged) {
          setHighlights(highlight => ({ ...highlight, seed: [] }));
          const done: string[] = [];
          for (const id of ids) {
            if (!current()) return;
            const outcome = await actions.current.expandOne(id, ids.length === 1);
            if (outcome.ok) done.push(id);
            else toast.error(outcome.message);
            if (ids.length > 1) {
              await sleep(SEED_GAP_MS);
              unsettle();
              graphMethods.current?.d3ReheatSimulation();
            }
          }
          if (current()) setHighlights(highlight => ({ ...highlight, seed: done }));
        }
        if (current() && pathChanged && path) {
          await sleep(PATH_DELAY_MS);
          if (current()) await actions.current.runPath(path[0], path[1], "url");
        }
        if (current()) {
          busy.current = false;
          register(searchRef.current);
        }
      })();
    });
    return () => {
      clearTimeout(timer);
      if (!started) loaded.current = previous;
    };
  }, [viewId, seedKey, pathKey, search, api, openSaved, register, pause, unsettle]);

  const refresh = useCallback((request: LiveRequest) => {
    if (request.kind === "none") return;
    const ids = request.kind === "all" ? dataRef.current.nodes.map(node => node.id) : request.ids;
    void graph.load(ids);
  }, [graph]);
  useGraphLiveUpdates(data, refresh);

  const clearAll = useCallback((keepSelection: boolean) => {
    if (!keepSelection) setSelection([]);
    setHighlights(NO_HIGHLIGHTS);
    setPinnedLink(null);
    setRadial(null);
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === "Escape") clearAll(false); };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [clearAll]);

  const onEngineStop = useCallback(() => {
    const run = settleRun.current;
    const viewport = pendingViewport.current;
    pendingViewport.current = null;
    if (viewport) applyViewport(viewport);
    else fit();
    setTimeout(() => { if (run === settleRun.current) settled.current = true; }, SETTLE_MS);
  }, [fit, applyViewport]);

  const toggleSelect = useCallback((node: GraphNode) => {
    setSelection(current => current.includes(node.id) ? current.filter(id => id !== node.id)
      : current.length < MAX_SELECTION ? [...current, node.id] : current);
    clearPath();
  }, [clearPath]);

  const addHit = useCallback((hit: EntityHit) => { expandWithToast(hit.id); }, [expandWithToast]);

  const saveViewCommitted = useCallback((view: GraphView) => {
    loaded.current.view = view.id;
    setOpenView({ id: view.id, name: view.name, version: view.version });
    void setQuery({ view: view.id }, { history: "push" });
  }, [setQuery]);

  const openFromPopover = useCallback((view: GraphView) => {
    loaded.current.view = view.id;
    busy.current = true;
    pause();
    void setQuery({ view: view.id }, { history: "push" });
    void openSaved(view).finally(() => {
      if (!mounted.current) return;
      busy.current = false;
      register(searchRef.current);
    });
  }, [setQuery, openSaved, pause, register]);

  const deletedView = useCallback((view: GraphView) => {
    setOpenView(current => current?.id === view.id ? null : current);
    if (query.view === view.id) {
      loaded.current.view = null;
      void setQuery({ view: null }, { history: "push" });
    }
  }, [query.view, setQuery]);

  const currentState = useCallback(() => {
    const methods = graphMethods.current;
    const center = methods ? methods.centerAt() : { x: 0, y: 0 };
    return viewState(dataRef.current, { x: center.x, y: center.y, zoom: methods ? methods.zoom() : 1 },
      [...hiddenTypes], [...hiddenLinkTypes]);
  }, [hiddenTypes, hiddenLinkTypes]);

  const toggled = (set: ReadonlySet<string>, id: string) => {
    const next = new Set(set);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return next;
  };

  const centroid = useMemo(() => {
    const methods = graphMethods.current;
    const nodes = selected.map(id => byId.get(id)).filter((node): node is GraphNode => node !== undefined);
    if (!methods || nodes.length < 2) return { x: 0, y: 0 };
    let x = 0, y = 0;
    for (const node of nodes) {
      const point = methods.graph2ScreenCoords(node.x ?? 0, node.y ?? 0);
      x += point.x;
      y += point.y;
    }
    return { x: x / nodes.length, y: y / nodes.length };
  }, [selected, byId]);

  const shownLink = pinnedLink ?? hovered;
  const nameOf = (id: string) => byId.get(id)?.label ?? id;

  const hookRead = useRef<() => GraphHookState>(() => { throw new Error("The graph hook is not ready."); });
  hookRead.current = () => {
    const canvasRect = () => container.current?.querySelector("canvas")?.getBoundingClientRect() ?? null;
    const toScreen = (x: number, y: number) => {
      const methods = graphMethods.current, rect = canvasRect();
      if (!methods || !rect) return null;
      const point = methods.graph2ScreenCoords(x, y);
      return { x: rect.left + point.x, y: rect.top + point.y };
    };
    const ids = data.nodes.map(node => node.id);
    const degree = (id: string) => graph.degrees.get(id) ?? 0;
    const empty = dataRef.current.nodes.length === 0;
    return {
      nodeIds: ids, linkIds: data.links.map(link => link.id), visibleNodeIds, visibleLinkIds, selection: selected,
      pinnedIds: data.nodes.filter(pinnedNode).map(node => node.id), hiddenTypeIds: [...hiddenTypes],
      hiddenLinkTypeIds: [...hiddenLinkTypes], highlight: top,
      degrees: Object.fromEntries(ids.map(id => [id, degree(id)])),
      radii: Object.fromEntries(ids.map(id => [id, nodeRadius(degree(id), scaleByConnections)])),
      alphas: Object.fromEntries(ids.map(id => [id, nodeAlpha(id, draw)])),
      scaleByConnections, showLinkLabels, cardId: card?.id ?? null, loading: graph.loading,
      settled: !busy.current && !graph.loading && (empty || settled.current),
      zoom: graphMethods.current?.zoom() ?? 1,
      screen: id => {
        const node = dataRef.current.nodes.find(item => item.id === id);
        return node && typeof node.x === "number" && typeof node.y === "number" ? toScreen(node.x, node.y) : null;
      },
      linkScreen: id => {
        const link = dataRef.current.links.find(item => item.id === id);
        if (!link || typeof link.source !== "object" || typeof link.target !== "object") return null;
        const { source, target } = link;
        if (typeof source.x !== "number" || typeof source.y !== "number" || typeof target.x !== "number"
          || typeof target.y !== "number") return null;
        return toScreen((source.x + target.x) / 2, (source.y + target.y) / 2);
      },
    };
  };

  useEffect(() => {
    if (!hookOn) return;
    let live = true;
    let uninstall: (() => void) | null = null;
    void import("./testHook").then(module => {
      if (live) uninstall = module.installGraphHook(() => hookRead.current());
    });
    return () => {
      live = false;
      uninstall?.();
    };
  }, [hookOn]);

  const typeRowList = useMemo(() => typeRows(data, presentation, hiddenTypes), [data, presentation, hiddenTypes]);
  const linkRowList = useMemo(() => linkTypeRows(data, presentation, graph.linkTypes, hiddenLinkTypes),
    [data, presentation, graph.linkTypes, hiddenLinkTypes]);

  return (
    <div className="flex h-full min-h-0 flex-col gap-4">
      <h1 className="text-xl font-semibold">Graph</h1>
      <div ref={container} data-graph-container
        className="relative min-h-0 flex-1 overflow-hidden rounded-lg border border-border bg-[#0f0f11]">
        <GraphToolbar typeRows={typeRowList} linkRows={linkRowList}
          onToggleType={id => setHiddenTypes(current => toggled(current, id))} onSetTypes={setHiddenTypes}
          onToggleLinkType={id => setHiddenLinkTypes(current => toggled(current, id))} onSetLinkTypes={setHiddenLinkTypes}
          scaleByConnections={scaleByConnections} onToggleScale={() => setScaleByConnections(current => !current)}
          showLinkLabels={showLinkLabels} onToggleLinkLabels={() => setShowLinkLabels(current => !current)}
          onZoom={factor => {
            const methods = graphMethods.current;
            if (methods) methods.zoom(methods.zoom() * factor, 300);
          }}
          onFit={() => { graphMethods.current?.zoomToFit(400, 40); }}
          onAdd={addHit}
          views={{ openView, canSave: data.nodes.length > 0, currentState, onOpen: openFromPopover,
            onSaved: saveViewCommitted, onDeleted: deletedView }} />
        {data.nodes.length === 0 ? (
          graph.loading ? (
            <div className="flex h-full items-center justify-center">
              <p role="status" className="text-sm text-muted-foreground">Loading connections…</p>
            </div>
          ) : (
            <div className="flex h-full items-center justify-center">
              <div className="flex max-w-sm flex-col items-center text-center">
                <Network className="mb-3 size-12 text-muted-foreground" />
                <h3 className="text-base font-semibold">Use the search above to add entities to the canvas</h3>
              </div>
            </div>
          )
        ) : (
          <GraphCanvas data={data} width={dimensions.width} height={dimensions.height} degrees={graph.degrees}
            scaleByConnections={scaleByConnections} draw={draw} hiddenTypes={hiddenTypes}
            hiddenLinkTypes={hiddenLinkTypes} graphRef={graphMethods}
            onOpenCard={node => setCard(node)}
            onExpand={node => expandWithToast(node.id)}
            onToggleSelect={toggleSelect}
            onRadial={(node, at) => setRadial({ node, at })}
            onBackground={event => clearAll(event.shiftKey)}
            onLinkHover={link => {
              hoveredLink.current = link;
              setHovered(link ? { link, x: mouse.current.x, y: mouse.current.y } : null);
            }}
            onLinkClick={(link, at) => {
              setRadial(null);
              setPinnedLink({ link, ...at });
            }}
            onEngineStop={onEngineStop} />
        )}
        <RadialMenu node={radial?.node ?? null} position={radial?.at ?? null}
          onExpand={node => { setRadial(null); expandWithToast(node.id); }}
          onCollapse={node => { setRadial(null); graph.collapse(node.id); }}
          onView={node => { setRadial(null); setCard(node); }}
          onPin={node => { setRadial(null); graph.togglePin(node.id); }}
          onRemove={node => { setRadial(null); graph.remove(node.id); }}
          onClose={() => setRadial(null)} />
        <FloatingEntityCard typeId={card?.typeId ?? null} objectId={card?.id ?? null} onClose={() => setCard(null)}
          showGraphAction={false} />
        <SelectionPill count={selected.length} position={centroid} pathLoading={pathLoading}
          onFindPath={() => {
            const [from, to] = selected;
            if (from !== undefined && to !== undefined) void runPath(from, to, "pill");
          }}
          onCompare={() => { void navigate(href("compare", { ids: selected })); }}
          onProposeLink={() => {
            const [first, second] = selected.map(id => byId.get(id));
            if (first && second) setProposal(linkDraft(toDraftObject(first), toDraftObject(second)));
          }} />
        {shownLink && (
          <LinkTooltip link={shownLink.link} x={shownLink.x} y={shownLink.y} pinned={shownLink === pinnedLink}
            sourceLabel={graph.sourceLabels.get(shownLink.link.dataSourceId) ?? null}
            sourceName={nameOf(shownLink.link.sourceId)} targetName={nameOf(shownLink.link.targetId)}
            onClose={() => setPinnedLink(null)}
            onPropose={() => {
              const { link } = shownLink;
              setPinnedLink(null);
              setProposal(retireDraft({ id: link.id, label: link.label, sourceName: byId.get(link.sourceId)?.label,
                targetName: byId.get(link.targetId)?.label }));
            }} />
        )}
      </div>
      {proposal && <ProposalDialog draft={proposal} onClose={() => setProposal(null)} />}
    </div>
  );
}

import type { Presentation } from "../api/contracts";
import type { FeedEntry } from "../changeContracts";
import type { GraphState } from "../graphContracts";
import type { DraftObject } from "../proposals/proposalDraft";
import type { GraphAnalysisData, GraphLinkData, GraphLinkType, GraphObject, GraphSliceData } from "./graphApi";

export type GraphNode = {
  id: string; typeId: string; label: string; color: string; icon: string;
  x?: number; y?: number; vx?: number; vy?: number; fx?: number; fy?: number;
};
export type GraphLink = {
  id: string; typeId: string; label: string; directional: boolean;
  source: string | GraphNode; target: string | GraphNode;
  sourceId: string; targetId: string; dataSourceId: string; sourceDate: string | null;
  securityLevel: number | null; reference: string | null;
};
export type GraphData = { readonly nodes: GraphNode[]; readonly links: GraphLink[] };

export const EMPTY_GRAPH: GraphData = { nodes: [], links: [] };
export const DEFAULT_COLOR = "#6b7280";
export const DEFAULT_ICON = "Circle";

const own = <T,>(record: Readonly<Record<string, T>> | undefined, key: string): T | undefined =>
  record && Object.hasOwn(record, key) ? record[key] : undefined;

export function endId(end: string | GraphNode): string {
  return typeof end === "string" ? end : end.id;
}

function latestType(typeId: string, types: readonly GraphLinkType[]): GraphLinkType | undefined {
  let latest: GraphLinkType | undefined;
  for (const type of types) {
    if (type.id === typeId && (!latest || type.version > latest.version)) latest = type;
  }
  return latest;
}

export function linkLabel(typeId: string, presentation: Presentation | null,
  types: readonly GraphLinkType[]): string {
  return own(presentation?.link_types, typeId)?.label ?? latestType(typeId, types)?.label ?? typeId;
}

export function toNode(object: GraphObject, presentation: Presentation | null): GraphNode {
  const shown = own(presentation?.object_types, object.type_id);
  return { id: object.id, typeId: object.type_id, label: object.name, color: shown?.color ?? DEFAULT_COLOR,
    icon: shown?.icon ?? DEFAULT_ICON };
}

export function toLink(link: GraphLinkData, presentation: Presentation | null,
  types: readonly GraphLinkType[]): GraphLink {
  const versioned = types.find(type => type.id === link.type_id && type.version === link.type_version)
    ?? latestType(link.type_id, types);
  const { sourceDate, securityLevel, reference } = link.metadata;
  return {
    id: link.id, typeId: link.type_id, label: linkLabel(link.type_id, presentation, types),
    directional: versioned?.directional ?? false, source: link.source_id, target: link.target_id,
    sourceId: link.source_id, targetId: link.target_id, dataSourceId: link.data_source_id,
    sourceDate: typeof sourceDate === "string" && /^\d{4}-\d{2}-\d{2}$/.test(sourceDate) ? sourceDate : null,
    securityLevel: typeof securityLevel === "number" && Number.isInteger(securityLevel) ? securityLevel : null,
    reference: typeof reference === "string" && reference !== "" ? reference : null,
  };
}

export type MergeResult = {
  readonly data: GraphData; readonly added: readonly string[]; readonly removed: readonly string[];
  readonly changed: boolean;
};

const LINK_FIELDS = ["typeId", "label", "directional", "sourceId", "targetId", "dataSourceId", "sourceDate",
  "securityLevel", "reference"] as const;
const sameLink = (a: GraphLink, b: GraphLink) => LINK_FIELDS.every(field => a[field] === b[field]);

function updateNode(node: GraphNode, next: GraphNode): boolean {
  if (node.label === next.label && node.typeId === next.typeId && node.color === next.color
    && node.icon === next.icon) return false;
  node.label = next.label;
  node.typeId = next.typeId;
  node.color = next.color;
  node.icon = next.icon;
  return true;
}

export function mergeSlice(current: GraphData, slice: GraphSliceData, requested: readonly string[],
  presentation: Presentation | null, options?: { readonly replace?: boolean }): MergeResult {
  const replace = options?.replace === true;
  const byId = new Map(current.nodes.map(node => [node.id, node]));
  const sliceIds = new Set(slice.objects.map(object => object.id));
  let changed = false;
  const added: string[] = [];
  const updated = new Map<string, GraphNode>();
  for (const object of slice.objects) {
    const next = toNode(object, presentation);
    const existing = byId.get(object.id);
    if (existing) {
      if (updateNode(existing, next)) changed = true;
      updated.set(object.id, existing);
    } else if (!updated.has(object.id)) {
      updated.set(object.id, next);
      added.push(object.id);
    }
  }
  const requestedIds = new Set(requested);
  const removed = current.nodes.filter(node => !sliceIds.has(node.id) && (replace || requestedIds.has(node.id)))
    .map(node => node.id);
  const removedIds = new Set(removed);
  const nodes = replace
    ? [...updated.values()]
    : [...current.nodes.filter(node => !removedIds.has(node.id)),
      ...added.flatMap(id => { const node = updated.get(id); return node ? [node] : []; })];
  if (added.length > 0 || removed.length > 0) changed = true;
  if (replace && !changed && nodes.some((node, index) => current.nodes[index] !== node)) changed = true;

  const incoming = new Map<string, GraphLink>();
  for (const link of slice.links) incoming.set(link.id, toLink(link, presentation, slice.link_types));
  const covered = new Set([...requested, ...sliceIds]);
  const links: GraphLink[] = [];
  const kept = new Set<string>();
  for (const link of current.links) {
    const next = incoming.get(link.id);
    if (next) {
      kept.add(link.id);
      if (sameLink(link, next)) links.push(link);
      else { links.push(next); changed = true; }
      continue;
    }
    const gone = replace || removedIds.has(link.sourceId) || removedIds.has(link.targetId)
      || (!slice.truncated && covered.has(link.sourceId) && covered.has(link.targetId));
    if (gone) changed = true;
    else links.push(link);
  }
  for (const [id, link] of incoming) {
    if (kept.has(id)) continue;
    links.push(link);
    changed = true;
  }
  if (replace) {
    const order = new Map(slice.links.map((link, index) => [link.id, index]));
    links.sort((a, b) => (order.get(a.id) ?? 0) - (order.get(b.id) ?? 0));
    if (!changed && links.some((link, index) => current.links[index] !== link)) changed = true;
  }
  if (!changed) return { data: current, added, removed, changed };
  return { data: { nodes, links }, added, removed, changed };
}

export type CountRow = {
  readonly id: string; readonly label: string; readonly count: number; readonly hidden: boolean;
  readonly color?: string; readonly icon?: string;
};

function counts<T>(items: readonly T[], key: (item: T) => string): Map<string, number> {
  const found = new Map<string, number>();
  for (const item of items) found.set(key(item), (found.get(key(item)) ?? 0) + 1);
  return found;
}

export function typeRows(data: GraphData, presentation: Presentation | null,
  hidden: ReadonlySet<string>): CountRow[] {
  const present = counts(data.nodes, node => node.typeId);
  const known = Object.keys(presentation?.object_types ?? {}).filter(id => present.has(id));
  const order = [...known, ...[...present.keys()].filter(id => !known.includes(id))];
  return order.map(id => {
    const shown = own(presentation?.object_types, id);
    return { id, label: shown?.label ?? id, count: present.get(id) ?? 0, hidden: hidden.has(id),
      color: shown?.color ?? DEFAULT_COLOR, icon: shown?.icon ?? DEFAULT_ICON };
  });
}

export function linkTypeRows(data: GraphData, presentation: Presentation | null, types: readonly GraphLinkType[],
  hidden: ReadonlySet<string>): CountRow[] {
  const present = counts(data.links, link => link.typeId);
  const known = Object.keys(presentation?.link_types ?? {});
  const order = [...known, ...[...present.keys()].filter(id => !known.includes(id))];
  return order.map(id => ({ id, label: linkLabel(id, presentation, types), count: present.get(id) ?? 0,
    hidden: hidden.has(id) }));
}

export function shownCount(rows: readonly CountRow[]): { readonly shown: number; readonly total: number } {
  return { shown: rows.filter(row => !row.hidden).length, total: rows.length };
}

export function nodeVisible(node: GraphNode, hiddenTypes: ReadonlySet<string>): boolean {
  return !hiddenTypes.has(node.typeId);
}

export function linkVisible(link: GraphLink, byId: ReadonlyMap<string, GraphNode>, hiddenTypes: ReadonlySet<string>,
  hiddenLinkTypes: ReadonlySet<string>): boolean {
  if (hiddenLinkTypes.has(link.typeId)) return false;
  const source = byId.get(endId(link.source));
  const target = byId.get(endId(link.target));
  return source !== undefined && target !== undefined && nodeVisible(source, hiddenTypes)
    && nodeVisible(target, hiddenTypes);
}

export function canvasDegree(data: GraphData): Map<string, number> {
  const degree = new Map<string, number>();
  for (const link of data.links) {
    const source = endId(link.source), target = endId(link.target);
    degree.set(source, (degree.get(source) ?? 0) + 1);
    degree.set(target, (degree.get(target) ?? 0) + 1);
  }
  return degree;
}

const pinned = (node: GraphNode) => node.fx !== null && node.fx !== undefined;

export function collapseTargets(data: GraphData, id: string): Set<string> {
  const degree = canvasDegree(data);
  const neighbours = new Set<string>();
  for (const link of data.links) {
    const source = endId(link.source), target = endId(link.target);
    if (source === id) neighbours.add(target);
    if (target === id) neighbours.add(source);
  }
  const targets = new Set<string>();
  for (const neighbour of neighbours) {
    const node = data.nodes.find(item => item.id === neighbour);
    if (node && !pinned(node) && (degree.get(neighbour) ?? 0) <= 1) targets.add(neighbour);
  }
  return targets;
}

export function withoutNodes(data: GraphData, ids: ReadonlySet<string>): GraphData {
  if (ids.size === 0) return data;
  return {
    nodes: data.nodes.filter(node => !ids.has(node.id)),
    links: data.links.filter(link => !ids.has(endId(link.source)) && !ids.has(endId(link.target))),
  };
}

export function toDraftObject(node: GraphNode): DraftObject {
  return { id: node.id, name: node.label, type_id: node.typeId };
}

export function togglePinned(data: GraphData, id: string): GraphData {
  const node = data.nodes.find(item => item.id === id);
  if (!node) return data;
  if (pinned(node)) {
    delete node.fx;
    delete node.fy;
  } else {
    node.fx = node.x ?? 0;
    node.fy = node.y ?? 0;
  }
  return { nodes: [...data.nodes], links: data.links };
}

export type Highlights = {
  readonly path: { readonly nodes: readonly string[]; readonly links: readonly string[] };
  readonly expansion: { readonly nodes: readonly string[]; readonly subject: string | null };
  readonly seed: readonly string[];
};

export const NO_HIGHLIGHTS: Highlights = { path: { nodes: [], links: [] }, expansion: { nodes: [], subject: null },
  seed: [] };

export function pathHighlight(analysis: GraphAnalysisData): Highlights["path"] {
  const paths = analysis.paths.length > 0 ? analysis.paths
    : [{ path_ids: analysis.path_ids, edge_ids: analysis.edge_ids }];
  const nodes = new Set<string>(), links = new Set<string>();
  for (const path of paths) {
    for (const id of path.path_ids) nodes.add(id);
    for (const id of path.edge_ids) links.add(id);
  }
  return { nodes: [...nodes], links: [...links] };
}

export type TopHighlight = {
  readonly kind: "path" | "expansion" | "seed"; readonly nodeIds: readonly string[];
  readonly linkIds: readonly string[];
} | null;

export function topHighlight(h: Highlights): TopHighlight {
  if (h.path.nodes.length > 0) return { kind: "path", nodeIds: h.path.nodes, linkIds: h.path.links };
  if (h.expansion.nodes.length > 0) return { kind: "expansion", nodeIds: h.expansion.nodes, linkIds: [] };
  if (h.seed.length > 0) return { kind: "seed", nodeIds: h.seed, linkIds: [] };
  return null;
}

const COORDINATE_LIMIT = 100000;
const HIDDEN_LIMIT = 50;
const coordinate = (value: number | undefined) => {
  const finite = typeof value === "number" && Number.isFinite(value) ? value : 0;
  const rounded = Math.round(Math.min(Math.max(finite, -COORDINATE_LIMIT), COORDINATE_LIMIT) * 100) / 100;
  return Object.is(rounded, -0) ? 0 : rounded;
};

export function viewState(data: GraphData, viewport: { readonly x: number; readonly y: number; readonly zoom: number },
  hiddenTypes: readonly string[], hiddenLinkTypes: readonly string[]): GraphState {
  const zoom = Number.isFinite(viewport.zoom) ? Math.min(Math.max(viewport.zoom, 0.1), 4) : 1;
  return {
    nodes: data.nodes.slice(0, 100).map(node => ({ id: node.id, x: coordinate(node.x), y: coordinate(node.y),
      pinned: pinned(node) })),
    viewport: { x: coordinate(viewport.x), y: coordinate(viewport.y), zoom },
    hidden_types: hiddenTypes.slice(0, HIDDEN_LIMIT), hidden_link_types: hiddenLinkTypes.slice(0, HIDDEN_LIMIT),
    hidden_ids: [],
  };
}

export type LiveRequest = { readonly kind: "none" } | { readonly kind: "some"; readonly ids: readonly string[] }
  | { readonly kind: "all" };

export function liveRequest(entries: readonly FeedEntry[], data: GraphData): LiveRequest {
  if (data.nodes.length === 0) return { kind: "none" };
  const onCanvas = new Set(data.nodes.map(node => node.id));
  const links = new Map(data.links.map(link => [link.id, link]));
  const touched = new Set<string>();
  for (const entry of entries) {
    if (!entry.topics.includes("records")) continue;
    if (entry.more_records) return { kind: "all" };
    for (const record of entry.records) {
      if (record.kind === "assertion") return { kind: "all" };
      if (record.kind === "object") {
        if (onCanvas.has(record.id)) touched.add(record.id);
        continue;
      }
      const link = links.get(record.id);
      if (link) {
        for (const end of [link.sourceId, link.targetId]) if (onCanvas.has(end)) touched.add(end);
      } else if (record.operation === "created" || record.operation === "restored") {
        return { kind: "all" };
      }
    }
  }
  return touched.size > 0 ? { kind: "some", ids: [...touched].sort() } : { kind: "none" };
}

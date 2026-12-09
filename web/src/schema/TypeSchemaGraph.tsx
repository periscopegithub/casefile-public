import { cn } from "../lib/utils";
import type { TypeDefinition, TypeKind, TypeRegistry, TypeStatus } from "../typeContracts";

type State = "same" | "added" | "changed";
export type SchemaNode = { readonly id: string; readonly label: string; readonly state: State; readonly deprecated: boolean };
export type SchemaEdge = {
  readonly id: string; readonly label: string; readonly source: string; readonly target: string;
  readonly state: State; readonly deprecated: boolean; readonly directional: boolean;
};
export type SchemaEdit = {
  readonly kind: TypeKind; readonly id: string; readonly definition: TypeDefinition | null;
  readonly base: TypeDefinition | null; readonly status?: TypeStatus | undefined;
};
const GRID_ABOVE = 50;
const same = (left: unknown, right: unknown) => JSON.stringify(left) === JSON.stringify(right);

export function schemaOf(registry: TypeRegistry | null, edit: SchemaEdit | null = null): {
  readonly nodes: readonly SchemaNode[]; readonly edges: readonly SchemaEdge[];
} {
  const nodes = new Map<string, SchemaNode>();
  for (const entry of registry?.object_types ?? []) {
    nodes.set(entry.id, { id: entry.id, label: entry.label, state: "same", deprecated: entry.status === "deprecated" });
  }
  const edges: SchemaEdge[] = [];
  for (const entry of registry?.link_types ?? []) {
    if (entry.kind !== "link" || (edit?.kind === "link" && edit.id === entry.id)) continue;
    entry.definition.allowed_pairs.forEach((pair, index) => edges.push({ id: `${entry.id}:${index}`, label: entry.label,
      source: pair.source, target: pair.target, state: "same", deprecated: entry.status === "deprecated",
      directional: entry.definition.directional }));
  }
  if (edit?.kind === "object") {
    const current = nodes.get(edit.id);
    const label = edit.definition && "label" in edit.definition ? edit.definition.label : current?.label ?? edit.id;
    nodes.set(edit.id, { id: edit.id, label, deprecated: edit.status ? edit.status === "deprecated" : current?.deprecated ?? false,
      state: !edit.base ? "added" : edit.status || !same(edit.definition, edit.base) ? "changed" : "same" });
  }
  if (edit?.kind === "link") {
    const definition = edit.definition && "allowed_pairs" in edit.definition ? edit.definition : null;
    const base = edit.base && "allowed_pairs" in edit.base ? edit.base : null;
    const original = registry?.link_types.find(entry => entry.id === edit.id);
    const shown = definition ?? base;
    const changed = Boolean(edit.status) || !same(definition, base);
    shown?.allowed_pairs.forEach((pair, index) => edges.push({ id: `${edit.id}:${index}`, label: shown.label,
      source: pair.source, target: pair.target, directional: shown.directional,
      deprecated: edit.status ? edit.status === "deprecated" : original?.status === "deprecated",
      state: !base || !base.allowed_pairs.some(item => same(item, pair)) ? "added" : changed ? "changed" : "same" }));
  }
  return { nodes: [...nodes.values()], edges: edges.filter(edge => nodes.has(edge.source) && nodes.has(edge.target)) };
}

function layout(nodes: readonly SchemaNode[]) {
  if (nodes.length > GRID_ABOVE) {
    const columns = Math.ceil(Math.sqrt(nodes.length));
    const width = columns * 120, height = Math.ceil(nodes.length / columns) * 48;
    return { width, height, places: new Map(nodes.map((node, index) =>
      [node.id, { x: (index % columns) * 120 + 60, y: Math.floor(index / columns) * 48 + 24 }])) };
  }
  const size = nodes.length > 8 ? 440 : 340, radius = nodes.length > 1 ? size / 2 - 64 : 0;
  return { width: size, height: size, places: new Map(nodes.map((node, index) => {
    const angle = (index / Math.max(nodes.length, 1)) * 2 * Math.PI - Math.PI / 2;
    return [node.id, { x: size / 2 + radius * Math.cos(angle), y: size / 2 + radius * Math.sin(angle) }];
  })) };
}

const short = (text: string, max: number) => text.length > max ? `${text.slice(0, max - 1)}…` : text;
const LABEL_MAX = 18, LINE = 13, BOW_STEP = 14, LOOP_STEP = 12;
const labelWidth = (label: string) => short(label, LABEL_MAX).length * 6 + 6;
type Point = { readonly x: number; readonly y: number };
type Shape = { readonly path: string; readonly label: Point; readonly loop: boolean };

/** Links joining the same pair fan out gently; their labels stack at the pair's midpoint in the order of their curves. */
function edgeShapes(edges: readonly SchemaEdge[], places: ReadonlyMap<string, Point>): Map<string, Shape> {
  const groups = new Map<string, SchemaEdge[]>();
  for (const edge of edges) {
    const key = [edge.source, edge.target].sort().join("\u0000");
    groups.set(key, [...groups.get(key) ?? [], edge]);
  }
  const shapes = new Map<string, Shape>();
  for (const group of groups.values()) {
    const [a = "", b = ""] = [group[0]?.source ?? "", group[0]?.target ?? ""].sort();
    const from = places.get(a), to = places.get(b);
    if (!from || !to) continue;
    if (a === b) {
      group.forEach((edge, index) => {
        const lift = index * LOOP_STEP, top = from.y - 60 - LOOP_STEP * (group.length - 1);
        shapes.set(edge.id, { loop: true, label: { x: from.x, y: top - 4 - (group.length - 1 - index) * LINE },
          path: `M${from.x - 12} ${from.y - 14} C${from.x - 40 - lift} ${from.y - 60 - lift} ${from.x + 40 + lift} ${from.y - 60 - lift} ${from.x + 12} ${from.y - 14}` });
      });
      continue;
    }
    const length = Math.hypot(to.x - from.x, to.y - from.y) || 1;
    const normal = { x: -(to.y - from.y) / length, y: (to.x - from.x) / length };
    const centre = { x: (from.x + to.x) / 2, y: (from.y + to.y) / 2 };
    const bows = group.map((edge, index) => ({ edge, bow: (index - (group.length - 1) / 2) * BOW_STEP }));
    [...bows].sort((left, right) => left.bow * normal.y - right.bow * normal.y).forEach(({ edge, bow }, slot) => {
      const [start, end] = edge.source === a ? [from, to] : [to, from];
      const path = bow === 0 ? `M${start.x} ${start.y} L${end.x} ${end.y}`
        : `M${start.x} ${start.y} Q${centre.x + 2 * bow * normal.x} ${centre.y + 2 * bow * normal.y} ${end.x} ${end.y}`;
      const y = group.length === 1 ? centre.y - 4 : centre.y + (slot - (group.length - 1) / 2) * LINE + 3.5;
      shapes.set(edge.id, { loop: false, path, label: { x: centre.x, y } });
    });
  }
  return shapes;
}

function bounds(width: number, height: number, places: ReadonlyMap<string, Point>, labels: readonly { readonly at: Point; readonly text: string }[]) {
  const boxes = [{ left: 0, top: 0, right: width, bottom: height },
    ...[...places.values()].map(place => ({ left: place.x - 52, top: place.y - 15, right: place.x + 52, bottom: place.y + 15 })),
    ...labels.map(({ at, text }) => ({ left: at.x - labelWidth(text) / 2, top: at.y - 11, right: at.x + labelWidth(text) / 2, bottom: at.y + 4 }))];
  const left = Math.min(...boxes.map(box => box.left)) - 4, top = Math.min(...boxes.map(box => box.top)) - 4;
  return { left, top, width: Math.max(...boxes.map(box => box.right)) + 4 - left, height: Math.max(...boxes.map(box => box.bottom)) + 4 - top };
}

const STROKE: Readonly<Record<State, string>> = {
  same: "stroke-[#475569] [stroke-width:1.5]",
  added: "stroke-[#0080ff] [stroke-width:3]",
  changed: "stroke-[#0080ff] [stroke-width:3] [stroke-dasharray:6_3]",
};
const RETIRED = "opacity-70 [stroke-dasharray:2_3]";

export function TypeSchemaGraph({ nodes, edges }: { readonly nodes: readonly SchemaNode[]; readonly edges: readonly SchemaEdge[] }) {
  const { width, height, places } = layout(nodes);
  const grid = nodes.length > GRID_ABOVE;
  const shapes = edgeShapes(edges, places);
  const box = grid ? { left: 0, top: 0, width, height }
    : bounds(width, height, places, edges.flatMap(edge => { const shape = shapes.get(edge.id); return shape ? [{ at: shape.label, text: edge.label }] : []; }));
  return (
    <figure className="my-2 flex min-w-0 flex-col gap-2">
      <svg viewBox={`${box.left} ${box.top} ${box.width} ${box.height}`} role="img"
        className="block h-auto max-h-[480px] w-full max-w-[480px] rounded-md bg-[#0f0f11]"
        aria-label={`Schema: ${nodes.length} object ${nodes.length === 1 ? "type" : "types"}, ${edges.length} allowed ${edges.length === 1 ? "link" : "links"}`}>
        <defs><marker id="type-graph-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M0 0L10 5L0 10z" fill="#475569" /></marker></defs>
        {edges.map(edge => {
          const shape = shapes.get(edge.id);
          if (!shape) return null;
          const { path, label: middle, loop } = shape;
          return <g key={edge.id} data-state={edge.state}>
            <title>{`${edge.label}: ${edge.source} → ${edge.target}${edge.deprecated ? " (deprecated)" : ""}`}</title>
            <path d={path} fill="none" className={cn(STROKE[edge.state], edge.deprecated && RETIRED)}
              markerEnd={edge.directional && !loop ? "url(#type-graph-arrow)" : undefined} />
            {!grid && <text x={middle.x} y={middle.y} textAnchor="middle"
              className={cn("fill-[#94a3b8] stroke-[#0f0f11] text-[10px] [paint-order:stroke] [stroke-linejoin:round] [stroke-width:4px]",
                edge.deprecated && "line-through")}>{short(edge.label, LABEL_MAX)}</text>}
          </g>;
        })}
        {nodes.map(node => {
          const place = places.get(node.id);
          if (!place) return null;
          return <g key={node.id} data-state={node.state}>
            <title>{`${node.label}${node.state === "same" ? "" : ` (${node.state})`}${node.deprecated ? " (deprecated)" : ""}`}</title>
            <rect x={place.x - 52} y={place.y - 15} width={104} height={30} rx={6}
              className={cn("fill-card", STROKE[node.state], node.deprecated && RETIRED)} />
            <text x={place.x} y={place.y + 5} textAnchor="middle"
              className={cn("fill-foreground text-xs", node.deprecated && "line-through")}>{short(node.label, 14)}</text>
          </g>;
        })}
      </svg>
      <figcaption className="flex flex-wrap gap-x-2 gap-y-1 text-xs text-muted-foreground">
        Object types and the links allowed between them.
        <span className="border-b-[3px] border-[#0080ff]">Added</span>
        <span className="border-b-[3px] border-dashed border-[#0080ff]">Changed</span>
        <span className="border-b-[3px] border-dotted border-[#475569] line-through">Deprecated</span>
      </figcaption>
    </figure>
  );
}

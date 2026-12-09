import { endId } from "./graphModel";
import type { GraphLink, GraphNode, Highlights } from "./graphModel";

export const CANVAS_BACKGROUND = "#0f0f11";
export const LABEL_COLOR = "#94a3b8";
export const EDGE_COLOR = "#475569";
export const SELECTION_COLOR = "#0080ff";
export const PATH_COLOR = "#f59e0b";
export const EXPANSION_COLOR = "#22c55e";
export const SEED_COLOR = "#22d3ee";
export const PULSE_DESTRUCTIVE = "#ef4444";
export const PATH_DIM = 0.2;
export const OTHER_DIM = 0.35;
export const BASE_RADIUS = 6;
export const FORCE = {
  charge: -300, distanceMax: 500, linkDistance: 120, cooldownTicks: 300, alphaDecay: 0.02,
  velocityDecay: 0.3, minZoom: 0.1, maxZoom: 10, fitMs: 400, fitPadding: 120, arrowLength: 6, arrowRelPos: 0.85,
} as const;

export type DrawContext = Pick<CanvasRenderingContext2D, "save" | "restore" | "beginPath" | "arc" | "fill" | "stroke"
  | "moveTo" | "lineTo" | "fillText" | "drawImage"> & {
  globalAlpha: number; fillStyle: string | CanvasGradient | CanvasPattern;
  strokeStyle: string | CanvasGradient | CanvasPattern; lineWidth: number; font: string; textAlign: CanvasTextAlign;
  textBaseline: CanvasTextBaseline;
};

export type DrawState = {
  readonly highlights: Highlights; readonly selection: ReadonlySet<string>;
  readonly pulses: ReadonlyMap<string, { readonly color: string; readonly startedAt: number; readonly durationMs: number }>;
  readonly showLinkLabels: boolean; readonly now: number;
};

type Placed = GraphNode & { x: number; y: number };

export function nodeRadius(degree: number, scale: boolean): number {
  return scale ? BASE_RADIUS + Math.min(degree * 1.5, 18) : BASE_RADIUS;
}

const fontFor = (globalScale: number) => `${Math.max(10 / globalScale, 2)}px sans-serif`;

export function nodeAlpha(id: string, state: DrawState): number {
  const { path, expansion, seed } = state.highlights;
  if (path.nodes.length > 0 && !path.nodes.includes(id)) return PATH_DIM;
  if (expansion.nodes.length > 0 && !expansion.nodes.includes(id)) return OTHER_DIM;
  if (seed.length > 0 && !seed.includes(id)) return OTHER_DIM;
  return 1;
}

export function linkAlpha(link: GraphLink, state: DrawState): number {
  const { path, seed } = state.highlights;
  if (path.nodes.length > 0 && !path.links.includes(link.id)) return PATH_DIM;
  if (seed.length > 0 && !seed.includes(endId(link.source)) && !seed.includes(endId(link.target))) return OTHER_DIM;
  return 1;
}

function ring(ctx: DrawContext, node: Placed, radius: number, color: string, width: number): void {
  ctx.beginPath();
  ctx.arc(node.x, node.y, radius, 0, 2 * Math.PI);
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.stroke();
}

export function drawNode(ctx: DrawContext, node: Placed, globalScale: number, radius: number,
  icon: HTMLImageElement | null, state: DrawState): void {
  const { path, expansion, seed } = state.highlights;
  const onPath = path.nodes.includes(node.id);
  ctx.save();
  const alpha = nodeAlpha(node.id, state);
  if (alpha !== 1) ctx.globalAlpha = alpha;

  ctx.beginPath();
  ctx.arc(node.x, node.y, radius, 0, 2 * Math.PI);
  ctx.fillStyle = node.color;
  ctx.fill();

  const iconSize = radius * 1.3;
  if (icon?.complete) ctx.drawImage(icon, node.x - iconSize / 2, node.y - iconSize / 2, iconSize, iconSize);

  if (path.nodes.length > 0 && onPath) ring(ctx, node, radius + 2, PATH_COLOR, 2.5);
  else if (expansion.nodes.includes(node.id)) {
    ring(ctx, node, radius + 2, EXPANSION_COLOR, expansion.subject === node.id ? 3 : 2);
  } else if (state.selection.has(node.id)) ring(ctx, node, radius + 2, SELECTION_COLOR, 2);

  if (seed.includes(node.id)) ring(ctx, node, radius + 3, SEED_COLOR, 2.5);

  const pulse = state.pulses.get(node.id);
  if (pulse) {
    const elapsed = state.now - pulse.startedAt;
    if (elapsed < pulse.durationMs) {
      ctx.beginPath();
      ctx.arc(node.x, node.y, radius + 4, 0, 2 * Math.PI);
      ctx.strokeStyle = pulse.color;
      ctx.globalAlpha = 1 - elapsed / pulse.durationMs;
      ctx.lineWidth = 2;
      ctx.stroke();
      ctx.globalAlpha = 1;
    }
  }

  ctx.font = fontFor(globalScale);
  ctx.fillStyle = LABEL_COLOR;
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  ctx.fillText(node.label, node.x, node.y + radius + 1);
  ctx.restore();
}

export function paintPointerArea(ctx: DrawContext, node: Placed, radius: number, color: string): void {
  ctx.beginPath();
  ctx.arc(node.x, node.y, radius, 0, 2 * Math.PI);
  ctx.fillStyle = color;
  ctx.fill();
}

export function drawLink(ctx: DrawContext, link: GraphLink & { source: Placed; target: Placed },
  globalScale: number, state: DrawState): void {
  const onPath = state.highlights.path.links.includes(link.id);
  const { source, target } = link;
  ctx.save();
  const alpha = linkAlpha(link, state);
  if (alpha !== 1) ctx.globalAlpha = alpha;

  ctx.beginPath();
  ctx.moveTo(source.x, source.y);
  ctx.lineTo(target.x, target.y);
  ctx.strokeStyle = onPath ? PATH_COLOR : EDGE_COLOR;
  ctx.lineWidth = onPath ? 3 : 1.5;
  ctx.stroke();

  if (state.showLinkLabels || onPath) {
    ctx.font = fontFor(globalScale);
    ctx.fillStyle = onPath ? PATH_COLOR : LABEL_COLOR;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(link.label, (source.x + target.x) / 2, (source.y + target.y) / 2);
  }
  ctx.restore();
}

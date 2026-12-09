import { useCallback, useEffect, useMemo, useRef } from "react";
import type { MutableRefObject } from "react";
import ForceGraph2D from "react-force-graph-2d";
import type { ForceGraphMethods, LinkObject, NodeObject } from "react-force-graph-2d";
import { getIconImage } from "./iconCache";
import { CANVAS_BACKGROUND, EDGE_COLOR, FORCE, LABEL_COLOR, drawLink, drawNode, nodeRadius, paintPointerArea }
  from "./graphDraw";
import type { DrawState } from "./graphDraw";
import { linkVisible, nodeVisible } from "./graphModel";
import type { GraphData, GraphLink, GraphNode } from "./graphModel";

export type GraphMethods = ForceGraphMethods<NodeObject<GraphNode>, LinkObject<GraphNode, GraphLink>>;

type Placed = GraphNode & { x: number; y: number };
type PlacedLink = GraphLink & { source: Placed; target: Placed };

const DOUBLE_CLICK_MS = 300;

const placed = (node: GraphNode): node is Placed => typeof node.x === "number" && typeof node.y === "number";
const placedLink = (link: GraphLink): link is PlacedLink => typeof link.source === "object"
  && typeof link.target === "object" && placed(link.source) && placed(link.target);

export function GraphCanvas(props: {
  readonly data: GraphData; readonly width: number; readonly height: number;
  readonly degrees: ReadonlyMap<string, number>; readonly scaleByConnections: boolean; readonly draw: DrawState;
  readonly hiddenTypes: ReadonlySet<string>; readonly hiddenLinkTypes: ReadonlySet<string>;
  readonly graphRef: MutableRefObject<GraphMethods | undefined>;
  readonly onOpenCard: (node: GraphNode) => void; readonly onExpand: (node: GraphNode) => void;
  readonly onToggleSelect: (node: GraphNode) => void;
  readonly onRadial: (node: GraphNode, at: { x: number; y: number }) => void;
  readonly onBackground: (event: MouseEvent) => void; readonly onLinkHover: (link: GraphLink | null) => void;
  readonly onLinkClick: (link: GraphLink, at: { x: number; y: number }) => void; readonly onEngineStop: () => void;
}) {
  const { data, degrees, scaleByConnections, draw, hiddenTypes, hiddenLinkTypes, graphRef } = props;
  const wrapper = useRef<HTMLDivElement>(null);
  const lastClick = useRef<{ readonly id: string; readonly time: number } | null>(null);
  const handlers = useRef(props);
  useEffect(() => { handlers.current = props; });

  useEffect(() => {
    const graph = graphRef.current;
    if (!graph) return;
    graph.d3Force("charge")?.strength(FORCE.charge)?.distanceMax(FORCE.distanceMax);
    graph.d3Force("link")?.distance(FORCE.linkDistance);
  }, [data, graphRef]);

  useEffect(() => {
    for (const canvas of wrapper.current?.querySelectorAll("canvas") ?? []) canvas.setAttribute("aria-label", "Graph canvas");
  });

  const byId = useMemo(() => new Map(data.nodes.map(node => [node.id, node])), [data]);
  const pathActive = draw.highlights.path.nodes.length > 0;
  const customLinks = draw.showLinkLabels || pathActive;

  const radiusOf = useCallback((id: string) => nodeRadius(degrees.get(id) ?? 0, scaleByConnections),
    [degrees, scaleByConnections]);

  const nodeCanvasObject = useCallback((node: NodeObject<GraphNode>, ctx: CanvasRenderingContext2D, scale: number) => {
    if (!placed(node)) return;
    const icon = getIconImage(node.icon);
    drawNode(ctx, node, scale, radiusOf(node.id), icon.complete ? icon : null, draw);
  }, [radiusOf, draw]);

  const nodePointerAreaPaint = useCallback((node: NodeObject<GraphNode>, color: string,
    ctx: CanvasRenderingContext2D) => {
    if (placed(node)) paintPointerArea(ctx, node, radiusOf(node.id), color);
  }, [radiusOf]);

  const linkCanvasObject = useCallback((link: LinkObject<GraphNode, GraphLink>, ctx: CanvasRenderingContext2D,
    scale: number) => {
    if (placedLink(link)) drawLink(ctx, link, scale, draw);
  }, [draw]);

  // force-graph resolves a click to the object hovered at the next frame, so clicks closer together than one frame
  // all land on the last one; the node under each click's own coordinates is found here instead.
  const nodeAt = useCallback((event: MouseEvent): GraphNode | null => {
    const graph = graphRef.current;
    const rect = wrapper.current?.querySelector("canvas")?.getBoundingClientRect();
    if (!graph || !rect) return null;
    const point = graph.screen2GraphCoords(event.clientX - rect.left, event.clientY - rect.top);
    for (let index = data.nodes.length - 1; index >= 0; index -= 1) {
      const node = data.nodes[index];
      if (!node || !placed(node) || !nodeVisible(node, hiddenTypes)) continue;
      if (Math.hypot(node.x - point.x, node.y - point.y) <= radiusOf(node.id)) return node;
    }
    return null;
  }, [data, graphRef, hiddenTypes, radiusOf]);

  const nodeClick = useCallback((node: GraphNode, event: MouseEvent) => {
    if (event.shiftKey) {
      handlers.current.onToggleSelect(node);
      return;
    }
    const now = Date.now();
    const last = lastClick.current;
    if (last && last.id === node.id && now - last.time < DOUBLE_CLICK_MS) {
      lastClick.current = null;
      handlers.current.onExpand(node);
      return;
    }
    lastClick.current = { id: node.id, time: now };
    setTimeout(() => {
      if (lastClick.current?.id === node.id && lastClick.current.time === now) handlers.current.onOpenCard(node);
    }, DOUBLE_CLICK_MS);
  }, []);

  const click = useCallback((event: MouseEvent, link: GraphLink | null) => {
    const node = nodeAt(event);
    if (node) nodeClick(node, event);
    else if (link) handlers.current.onLinkClick(link, { x: event.clientX, y: event.clientY });
    else handlers.current.onBackground(event);
  }, [nodeAt, nodeClick]);

  const rightClick = useCallback((event: MouseEvent) => {
    event.preventDefault();
    const node = nodeAt(event);
    if (node) handlers.current.onRadial(node, { x: event.clientX, y: event.clientY });
  }, [nodeAt]);

  return (
    <div ref={wrapper}>
      <ForceGraph2D<GraphNode, GraphLink>
        ref={graphRef}
        graphData={data}
        backgroundColor={CANVAS_BACKGROUND}
        width={props.width}
        height={props.height}
        nodeVisibility={node => nodeVisible(node, hiddenTypes)}
        linkVisibility={link => linkVisible(link, byId, hiddenTypes, hiddenLinkTypes)}
        nodeCanvasObject={nodeCanvasObject}
        nodeCanvasObjectMode={() => "replace"}
        nodePointerAreaPaint={nodePointerAreaPaint}
        linkColor={() => EDGE_COLOR}
        linkWidth={1.5}
        linkCanvasObject={linkCanvasObject}
        linkCanvasObjectMode={() => customLinks ? "replace" : "default"}
        linkDirectionalArrowLength={link => link.directional ? FORCE.arrowLength : 0}
        linkDirectionalArrowRelPos={FORCE.arrowRelPos}
        linkDirectionalArrowColor={() => LABEL_COLOR}
        cooldownTicks={FORCE.cooldownTicks}
        d3AlphaDecay={FORCE.alphaDecay}
        d3VelocityDecay={FORCE.velocityDecay}
        minZoom={FORCE.minZoom}
        maxZoom={FORCE.maxZoom}
        onEngineStop={() => handlers.current.onEngineStop()}
        onNodeClick={(_, event) => click(event, null)}
        onNodeRightClick={(_, event) => rightClick(event)}
        onBackgroundClick={event => click(event, null)}
        onBackgroundRightClick={rightClick}
        onLinkHover={link => handlers.current.onLinkHover(link ?? null)}
        onLinkClick={(link, event) => click(event, link)}
        onLinkRightClick={(_, event) => rightClick(event)}
      />
    </div>
  );
}

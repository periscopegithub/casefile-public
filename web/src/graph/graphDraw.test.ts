import {describe, expect, it} from "vitest";
import {
  BASE_RADIUS, CANVAS_BACKGROUND, EDGE_COLOR, EXPANSION_COLOR, FORCE, LABEL_COLOR, OTHER_DIM, PATH_COLOR, PATH_DIM,
  PULSE_DESTRUCTIVE, SEED_COLOR, SELECTION_COLOR, drawLink, drawNode, linkAlpha, nodeAlpha, nodeRadius, paintPointerArea,
} from "./graphDraw";
import type {DrawContext, DrawState} from "./graphDraw";
import {NO_HIGHLIGHTS} from "./graphModel";
import type {GraphLink, GraphNode, Highlights} from "./graphModel";

type Style = {readonly globalAlpha: number; readonly fillStyle: unknown; readonly strokeStyle: unknown;
  readonly lineWidth: number; readonly font: string; readonly textAlign: string; readonly textBaseline: string};
type Call = {readonly name: string; readonly args: readonly unknown[]; readonly style: Style};

function recorder(): {readonly ctx: DrawContext; readonly calls: Call[]} {
  const calls: Call[] = [];
  const state = {globalAlpha: 1, fillStyle: "#000000", strokeStyle: "#000000", lineWidth: 1, font: "10px sans-serif",
    textAlign: "start", textBaseline: "alphabetic"};
  const methods = ["save", "restore", "beginPath", "arc", "fill", "stroke", "moveTo", "lineTo", "fillText", "drawImage"];
  const ctx = state as Record<string, unknown>;
  for (const name of methods) {
    ctx[name] = (...args: unknown[]) => { calls.push({name, args, style: {...state}}); };
  }
  return {ctx: ctx as unknown as DrawContext, calls};
}

type Ring = {readonly radius: unknown; readonly color: unknown; readonly width: number; readonly alpha: number};
function rings(calls: readonly Call[]): Ring[] {
  const found: Ring[] = [];
  calls.forEach((call, index) => {
    if (call.name !== "stroke") return;
    const arc = calls.slice(0, index).reverse().find(item => item.name === "arc");
    if (arc) found.push({radius: arc.args[2], color: call.style.strokeStyle, width: call.style.lineWidth,
      alpha: call.style.globalAlpha});
  });
  return found;
}

const state = (highlights: Partial<Highlights> = {}, extra: Partial<DrawState> = {}): DrawState => ({
  highlights: {...NO_HIGHLIGHTS, ...highlights}, selection: new Set(), pulses: new Map(), showLinkLabels: true,
  now: 1000, ...extra});
const at = (id: string, x = 0, y = 0): GraphNode & {x: number; y: number} =>
  ({id, typeId: "person", label: `Label ${id}`, color: "#3b82f6", icon: "User", x, y});
const line = (id: string, source: GraphNode & {x: number; y: number}, target: GraphNode & {x: number; y: number}) =>
  ({id, typeId: "uses", label: "USES", directional: false, source, target, sourceId: source.id, targetId: target.id,
    dataSourceId: "seed-spf", sourceDate: null, securityLevel: null, reference: null});
const plain = (id: string, source: string, target: string): GraphLink => ({id, typeId: "uses", label: "USES",
  directional: false, source, target, sourceId: source, targetId: target, dataSourceId: "", sourceDate: null,
  securityLevel: null, reference: null});

describe("the graph drawing", () => {
  it("keeps Ontograph's canvas colours and force settings", () => {
    // Then every constant is Ontograph's.
    expect([CANVAS_BACKGROUND, LABEL_COLOR, EDGE_COLOR, SELECTION_COLOR, PATH_COLOR, EXPANSION_COLOR, SEED_COLOR,
      PULSE_DESTRUCTIVE]).toEqual(["#0f0f11", "#94a3b8", "#475569", "#0080ff", "#f59e0b", "#22c55e", "#22d3ee", "#ef4444"]);
    expect([PATH_DIM, OTHER_DIM, BASE_RADIUS]).toEqual([0.2, 0.35, 6]);
    expect(FORCE).toEqual({charge: -300, distanceMax: 500, linkDistance: 120, cooldownTicks: 300, alphaDecay: 0.02,
      velocityDecay: 0.3, minZoom: 0.1, maxZoom: 10, fitMs: 400, fitPadding: 120, arrowLength: 6, arrowRelPos: 0.85});
  });

  it("sizes nodes by degree only when scaling is on", () => {
    // Then the radius is 6 plus 1.5 per readable link, up to 24, and 6 with scaling off.
    expect(nodeRadius(0, false)).toBe(6);
    expect(nodeRadius(7, false)).toBe(6);
    expect(nodeRadius(0, true)).toBe(6);
    expect(nodeRadius(7, true)).toBe(16.5);
    expect(nodeRadius(20, true)).toBe(24);
  });

  it("dims non-path nodes to 20% and others to 35%", () => {
    // Given a path, an expansion and a seed highlight.
    const path = {path: {nodes: ["a", "b"], links: ["ab"]}};
    const expansion = {expansion: {nodes: ["a", "c"], subject: "a"}};
    const seed = {seed: ["a"]};
    // Then a path dims everything off it to 20%, whatever else is active.
    expect(nodeAlpha("a", state({...path, ...expansion, ...seed}))).toBe(1);
    expect(nodeAlpha("c", state({...path, ...expansion, ...seed}))).toBe(0.2);
    // And an expansion, then a seed, dims the rest to 35%.
    expect(nodeAlpha("c", state(expansion))).toBe(1);
    expect(nodeAlpha("b", state(expansion))).toBe(0.35);
    expect(nodeAlpha("a", state({...expansion, ...seed}))).toBe(1);
    expect(nodeAlpha("c", state({...expansion, ...seed}))).toBe(0.35);
    expect(nodeAlpha("a", state(seed))).toBe(1);
    expect(nodeAlpha("b", state(seed))).toBe(0.35);
    expect(nodeAlpha("b", state())).toBe(1);
    // And links dim off the path, or when neither end is seeded.
    expect(linkAlpha(plain("ab", "a", "b"), state({...path, ...seed}))).toBe(1);
    expect(linkAlpha(plain("cd", "c", "d"), state({...path, ...seed}))).toBe(0.2);
    expect(linkAlpha(plain("ab", "b", "a"), state(seed))).toBe(1);
    expect(linkAlpha(plain("cd", "c", "d"), state({...expansion, ...seed}))).toBe(0.35);
    expect(linkAlpha(plain("cd", "c", "d"), state(expansion))).toBe(1);
    expect(linkAlpha(plain("cd", "c", "d"), state())).toBe(1);
  });

  it("draws rings in Ontograph's precedence and the label below the node", () => {
    // Given a node of radius 10 at the origin drawn at zoom 2.
    const draw = (id: string, drawState: DrawState, scale = 2, icon: HTMLImageElement | null = null) => {
      const {ctx, calls} = recorder();
      drawNode(ctx, at(id), scale, 10, icon, drawState);
      return calls;
    };
    // Then the node is a filled circle in its colour, saved and restored around the drawing.
    const quiet = draw("a", state());
    expect(quiet[0]?.name).toBe("save");
    expect(quiet.at(-1)?.name).toBe("restore");
    const fill = quiet.find(call => call.name === "fill");
    expect(fill?.style.fillStyle).toBe("#3b82f6");
    expect(quiet.find(call => call.name === "arc")?.args).toEqual([0, 0, 10, 0, 2 * Math.PI]);
    expect(rings(quiet)).toEqual([]);
    // And the label is centred below it, in a zoom-compensated font of at least 2 px.
    const label = quiet.find(call => call.name === "fillText");
    expect(label?.args).toEqual(["Label a", 0, 11]);
    expect(label?.style).toMatchObject({font: "5px sans-serif", fillStyle: "#94a3b8", textAlign: "center",
      textBaseline: "top"});
    expect(draw("a", state(), 10).find(call => call.name === "fillText")?.style.font).toBe("2px sans-serif");
    // And a path ring wins over the expansion ring, which wins over selection.
    const selected = {selection: new Set(["a", "b"])};
    expect(rings(draw("a", state({path: {nodes: ["a"], links: []}, expansion: {nodes: ["a"], subject: "a"}},
      selected)))).toEqual([{radius: 12, color: "#f59e0b", width: 2.5, alpha: 1}]);
    expect(rings(draw("a", state({expansion: {nodes: ["a", "b"], subject: "a"}}, selected))))
      .toEqual([{radius: 12, color: "#22c55e", width: 3, alpha: 1}]);
    expect(rings(draw("b", state({expansion: {nodes: ["a", "b"], subject: "a"}}, selected))))
      .toEqual([{radius: 12, color: "#22c55e", width: 2, alpha: 1}]);
    expect(rings(draw("a", state({}, selected)))).toEqual([{radius: 12, color: "#0080ff", width: 2, alpha: 1}]);
    // And a seeded node adds a cyan ring outside the others.
    expect(rings(draw("a", state({seed: ["a"]}, selected)))).toEqual([
      {radius: 12, color: "#0080ff", width: 2, alpha: 1}, {radius: 13, color: "#22d3ee", width: 2.5, alpha: 1}]);
    // And a pulse fades from full opacity over its duration, 4 px outside the node.
    const pulse = rings(draw("a", state({}, {pulses: new Map([["a", {color: "#ef4444", startedAt: 1000,
      durationMs: 1000}]]), now: 1500})));
    expect(pulse).toHaveLength(1);
    expect(pulse[0]).toMatchObject({radius: 14, color: "#ef4444", width: 2});
    expect(pulse[0]?.alpha).toBeCloseTo(0.5);
    // And a dimmed node fills at its alpha.
    expect(draw("c", state({path: {nodes: ["a"], links: []}})).find(call => call.name === "fill")?.style.globalAlpha)
      .toBe(0.2);
    // And a loaded icon is drawn centred at 1.3 times the radius.
    const icon = {complete: true} as HTMLImageElement;
    expect(draw("a", state(), 2, icon).find(call => call.name === "drawImage")?.args).toEqual([icon, -6.5, -6.5, 13, 13]);
    expect(draw("a", state(), 2, {complete: false} as HTMLImageElement).some(call => call.name === "drawImage"))
      .toBe(false);
  });

  it("draws link labels only when labels are on or the link is on the path", () => {
    // Given a link from the origin to (10, 20) drawn at zoom 1.
    const draw = (drawState: DrawState) => {
      const {ctx, calls} = recorder();
      drawLink(ctx, line("ab", at("a"), at("b", 10, 20)), 1, drawState);
      return calls;
    };
    // Then a plain link is a slate line with its label at the midpoint.
    const plainLine = draw(state());
    expect(plainLine[0]?.name).toBe("save");
    expect(plainLine.at(-1)?.name).toBe("restore");
    expect(plainLine.find(call => call.name === "moveTo")?.args).toEqual([0, 0]);
    expect(plainLine.find(call => call.name === "lineTo")?.args).toEqual([10, 20]);
    expect(plainLine.find(call => call.name === "stroke")?.style).toMatchObject({strokeStyle: "#475569", lineWidth: 1.5});
    const label = plainLine.find(call => call.name === "fillText");
    expect(label?.args).toEqual(["USES", 5, 10]);
    expect(label?.style).toMatchObject({font: "10px sans-serif", fillStyle: "#94a3b8", textAlign: "center",
      textBaseline: "middle"});
    // And with labels off it has no label.
    expect(draw(state({}, {showLinkLabels: false})).some(call => call.name === "fillText")).toBe(false);
    // And a path link is amber and 3 px wide with an amber label even with labels off.
    const onPath = draw(state({path: {nodes: ["a", "b"], links: ["ab"]}}, {showLinkLabels: false}));
    expect(onPath.find(call => call.name === "stroke")?.style).toMatchObject({strokeStyle: "#f59e0b", lineWidth: 3});
    expect(onPath.find(call => call.name === "fillText")?.style.fillStyle).toBe("#f59e0b");
    // And a link off an active path is drawn at 20%.
    expect(draw(state({path: {nodes: ["a", "c"], links: ["ac"]}})).find(call => call.name === "stroke")?.style.globalAlpha)
      .toBe(0.2);
  });

  it("paints the pointer area as a circle of the node's radius in the given colour", () => {
    // Given a node, when its pointer area is painted, then it is a filled circle in the hit colour.
    const {ctx, calls} = recorder();
    paintPointerArea(ctx, at("a", 3, 4), 9, "#010203");
    expect(calls.find(call => call.name === "arc")?.args).toEqual([3, 4, 9, 0, 2 * Math.PI]);
    expect(calls.find(call => call.name === "fill")?.style.fillStyle).toBe("#010203");
  });
});

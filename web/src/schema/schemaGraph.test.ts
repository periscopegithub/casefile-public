import {createElement} from "react";
import {renderToStaticMarkup} from "react-dom/server";
import {describe, expect, it} from "vitest";
import {TypeSchemaGraph} from "./TypeSchemaGraph";
import type {SchemaEdge, SchemaNode} from "./TypeSchemaGraph";

const node = (id: string): SchemaNode => ({id, label: id, state: "same", deprecated: false});
const edge = (id: string, source: string, target: string): SchemaEdge =>
  ({id, label: id, source, target, state: "same", deprecated: false, directional: true});
const nodes = [node("person"), node("organization"), node("vessel")];
const crowded = [edge("employed", "person", "organization"), edge("director_of", "person", "organization"),
  edge("co_mention", "organization", "person"), edge("owns", "organization", "vessel"),
  edge("knows", "person", "person"), edge("related", "person", "person")];

// Each edge renders as <g …><title>…</title><path d="…"></path><text x="…" y="…">; node groups hold a rect, not a path.
function labels(markup: string) {
  return [...markup.matchAll(/<g\b[^>]*><title>[^<]*<\/title><path d="([^"]+)"[^>]*><\/path><text x="([\d.-]+)" y="([\d.-]+)"/g)]
    .map(match => ({path: match[1] ?? "", x: Number(match[2]), y: Number(match[3])}));
}

const graph = (edges: readonly SchemaEdge[]) => renderToStaticMarkup(createElement(TypeSchemaGraph, {nodes, edges}));

describe("type schema graph", () => {
  it("spreads the labels of links that join the same pair of types", () => {
    // Given six links, several joining the same pair of types.
    const found = labels(graph(crowded));
    // Then every link has a label and no two labels sit within 12 units of each other.
    expect(found).toHaveLength(crowded.length);
    for (const [index, left] of found.entries()) {
      for (const right of found.slice(index + 1)) {
        expect(Math.hypot(left.x - right.x, left.y - right.y)).toBeGreaterThanOrEqual(12);
      }
    }
  });

  it("keeps a lone link straight", () => {
    // Given one link between two types.
    const [only] = labels(graph([edge("owns", "organization", "vessel")]));
    // Then it is drawn as a straight line.
    expect(only?.path).toMatch(/^M[\d.-]+ [\d.-]+ L/);
  });
});

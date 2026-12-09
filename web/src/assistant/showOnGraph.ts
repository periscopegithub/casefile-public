import { z } from "zod";
import type { StepInput } from "../copilot/uiActions";
import { graphViewLabel } from "./graphSuggestions";

const objectId = z.string().min(1).max(80);

/** A graph view suggested to the user; the graph applies it only after the user clicks it. */
export const showOnGraphSchema = z.discriminatedUnion("kind", [
  z.strictObject({kind: z.literal("objects"), ids: z.array(objectId).min(1).max(10)})
    .refine(view => new Set(view.ids).size === view.ids.length, "Objects must be distinct."),
  z.strictObject({kind: z.literal("path"), source: objectId, target: objectId, maxHops: z.int().min(1).max(6), followDirection: z.boolean()})
    .refine(view => view.source !== view.target, "A path needs two objects."),
  z.strictObject({kind: z.literal("compare"), left: objectId, right: objectId})
    .refine(view => view.left !== view.right, "A comparison needs two objects."),
]);
export type ShowOnGraph = z.infer<typeof showOnGraphSchema>;

// The co-pilot's path step carries only the two ends; hops and direction stay with the graph's own defaults.
export function showOnGraphStep(view: ShowOnGraph): StepInput {
  const label = graphViewLabel(view);
  switch (view.kind) {
    case "objects": return {label, action: "open_graph", params: {object_ids: view.ids}};
    case "path": return {label, action: "graph_find_path", params: {from_id: view.source, to_id: view.target}};
    case "compare": return {label, action: "open_compare", params: {object_ids: [view.left, view.right]}};
    default: {const exhaustive: never = view; return exhaustive;}
  }
}

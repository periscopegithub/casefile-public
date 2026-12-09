import { z } from "zod";
import { objectSchema, objectDetailSchema } from "./objectContracts";
import { typeStatusSchema } from "./typeContracts";

export const graphSliceSchema = z.object({
  objects: z.array(objectSchema), links: objectDetailSchema.shape.links,
  link_types: objectDetailSchema.shape.link_types, truncated: z.boolean(),
  link_violations: objectDetailSchema.shape.link_violations, statuses: z.record(z.string(), typeStatusSchema).default({}),
});
export const graphStateSchema = z.object({
  nodes: z.array(z.object({id: z.string(), x: z.number(), y: z.number(), pinned: z.boolean()})).max(100),
  viewport: z.object({x: z.number(), y: z.number(), zoom: z.number()}),
  hidden_types: z.array(z.string()), hidden_link_types: z.array(z.string()),
  hidden_ids: z.array(z.string()).max(100).default([]),
});
export const graphViewSchema = z.object({
  id: z.string(), name: z.string(), version: z.number().int(), state: graphStateSchema,
});
export const analysisSchema = z.object({
  status: z.enum(["found", "no_path", "limit_reached"]),
  path_ids: z.array(z.string()), edge_ids: z.array(z.string()), common_ids: z.array(z.string()),
  common_truncated: z.boolean(), max_hops: z.number(), visited: z.number(), graph_complete: z.boolean(),
});
type ParsedSlice = z.infer<typeof graphSliceSchema>;
export type GraphSlice = Omit<ParsedSlice, "link_violations" | "statuses">
  & Partial<Pick<ParsedSlice, "link_violations" | "statuses">>;
export type GraphState = z.infer<typeof graphStateSchema>;
export type GraphView = z.infer<typeof graphViewSchema>;
export type GraphAnalysis = z.infer<typeof analysisSchema>;
export type GraphNode = GraphState["nodes"][number];
export const emptyGraphState: GraphState = {
  nodes: [], viewport: {x: 0, y: 0, zoom: 1}, hidden_types: [], hidden_link_types: [], hidden_ids: [],
};

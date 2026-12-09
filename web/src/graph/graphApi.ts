import type { KyInstance } from "ky";
import { z } from "zod";
import { graphViewSchema } from "../graphContracts";
import type { GraphState, GraphView } from "../graphContracts";

const json = z.json();

export const graphObjectSchema = z.object({ id: z.string(), type_id: z.string(), name: z.string() });
export const graphLinkSchema = z.object({
  id: z.string(), type_id: z.string(), type_version: z.number().int().default(1),
  source_id: z.string(), target_id: z.string(), metadata: z.record(z.string(), json).default({}),
  data_source_id: z.string().default(""),
});
export const graphLinkTypeSchema = z.object({
  id: z.string(), version: z.number().int().default(1), label: z.string(),
  directional: z.boolean().default(false),
});
export const graphSliceSchema = z.object({
  objects: z.array(graphObjectSchema), links: z.array(graphLinkSchema),
  link_types: z.array(graphLinkTypeSchema), truncated: z.boolean().default(false),
  degrees: z.record(z.string(), z.number().int().min(0)).default({}),
  source_labels: z.record(z.string(), z.string()).default({}),
});
export const graphPathSchema = z.object({ path_ids: z.array(z.string()), edge_ids: z.array(z.string()) });
export const graphAnalysisSchema = z.object({
  status: z.enum(["found", "no_path", "limit_reached"]),
  path_ids: z.array(z.string()).default([]), edge_ids: z.array(z.string()).default([]),
  paths: z.array(graphPathSchema).default([]), paths_truncated: z.boolean().default(false),
  max_hops: z.number().int(), visited: z.number().int(), graph_complete: z.boolean(),
});

export type GraphObject = z.infer<typeof graphObjectSchema>;
export type GraphLinkData = z.infer<typeof graphLinkSchema>;
export type GraphLinkType = z.infer<typeof graphLinkTypeSchema>;
export type GraphSliceData = z.infer<typeof graphSliceSchema>;
export type GraphPathData = z.infer<typeof graphPathSchema>;
export type GraphAnalysisData = z.infer<typeof graphAnalysisSchema>;

export const MAX_CANVAS = 100;
export const MAX_HOPS = 6;

export type SliceBody = {
  readonly node_ids: readonly string[];
  readonly expand_id: string | null;
  readonly drop_missing: true;
};

export async function loadSlice(api: KyInstance, body: SliceBody, signal?: AbortSignal): Promise<GraphSliceData> {
  return graphSliceSchema.parse(await api.post("graph", { json: body, signal: signal ?? null }).json());
}

export async function analyzePath(api: KyInstance, from: string, to: string,
  signal?: AbortSignal): Promise<GraphAnalysisData> {
  const body = { source_id: from, target_id: to, max_hops: MAX_HOPS, follow_direction: false };
  return graphAnalysisSchema.parse(await api.post("graph/analyze", { json: body, signal: signal ?? null }).json());
}

export async function listViews(api: KyInstance, signal?: AbortSignal): Promise<GraphView[]> {
  return z.array(graphViewSchema).parse(await api.get("graph/views", { signal: signal ?? null }).json());
}

export async function readView(api: KyInstance, id: string, signal?: AbortSignal): Promise<GraphView> {
  const raw = await api.get(`graph/views/${encodeURIComponent(id)}`, { signal: signal ?? null }).json();
  return graphViewSchema.parse(raw);
}

export async function saveView(api: KyInstance, id: string, body: {
  readonly name: string; readonly expected_version: number; readonly state: GraphState;
}): Promise<GraphView> {
  return graphViewSchema.parse(await api.put(`graph/views/${encodeURIComponent(id)}`, { json: body }).json());
}

export async function deleteView(api: KyInstance, id: string, version: number): Promise<GraphView> {
  return graphViewSchema.parse(await api.delete(`graph/views/${encodeURIComponent(id)}`,
    { searchParams: { expected_version: version } }).json());
}

export function isNotFound(error: unknown): boolean {
  return typeof error === "object" && error !== null && "response" in error
    && error.response instanceof Response && error.response.status === 404;
}

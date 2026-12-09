import { z } from "zod";
import { sourceDocumentSchema } from "../proposals/proposalContracts";

export { sourcePageSchema } from "../proposals/proposalContracts";
export type { SourceItem, SourcePage } from "../proposals/proposalContracts";

export const sourceDetailSchema = sourceDocumentSchema.extend({
  sha256: z.string().default(""),
  file_sha256: z.string().default(""),
  entity_ids: z.array(z.string()).default([]),
  data_source_id: z.string().default(""),
});
export type SourceDetail = z.infer<typeof sourceDetailSchema>;

export const SOURCES_PAGE_SIZE = 25;
export const SEED_EXPORT_SOURCE = "seed-ontograph-seed";
export const SEED_EXPORT_SENTENCE = "The whole export: readable only with every seed source.";
export const KIND_LABELS = { text: "Text", csv: "CSV", pdf: "PDF" } as const;

const EXTENSIONS = { text: "txt", csv: "csv", pdf: "pdf" } as const;

export function dateText(occurredAt: string): string {
  return /^\d{4}-\d{2}-\d{2}/.test(occurredAt) ? occurredAt.slice(0, 10) : occurredAt;
}

export function downloadName(document: SourceDetail): string {
  return `${document.id}.${EXTENSIONS[document.kind]}`;
}

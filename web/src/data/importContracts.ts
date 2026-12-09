import { z } from "zod";

export const importBatchSchema = z.object({
  id: z.string(),
  status: z.enum(["ready", "approved", "blocked", "rolled_back"]),
  source_sha256: z.string(), mapping_version: z.string().default("ontograph-seed-v1"), expected_version: z.number().int(),
  counts: z.record(z.string(), z.number()),
  mappings: z.array(z.object({ table: z.string(), object_type: z.string().nullable(), columns: z.array(z.string()) })),
  warnings: z.array(z.string()), errors: z.array(z.string()), changes: z.array(z.string()),
  created_at: z.string(), reviewed_by: z.string().nullable().default(null), reviewed_at: z.string().nullable().default(null),
  created_by: z.string().nullable().default(null),
});
export const importBatchesSchema = z.array(importBatchSchema);
export const importStateSchema = z.object({ graph_empty: z.boolean(), can_preview: z.boolean(), reason: z.string().nullable() });
export type Batch = z.infer<typeof importBatchSchema>;
export type ImportState = z.infer<typeof importStateSchema>;
export type ImportAction = "approve" | "rollback";
export type ImportDownload = "source" | "canonical";

export const IMPORT_DOWNLOADS: Readonly<Record<ImportDownload, string>> = {
  source: "ontograph-seed-source.sql", canonical: "ontograph-seed-canonical.json",
};

export const importStatus = {
  ready: { label: "Ready for review", action: "approve", button: "Approve import", acknowledgement: "I reviewed the mappings, changes and limitations and approve this import." },
  approved: { label: "Approved", action: "rollback", button: "Roll back import", acknowledgement: "I understand rollback removes this batch’s imported records and confirm rollback." },
  blocked: { label: "Blocked", action: null, button: "", acknowledgement: "" },
  rolled_back: { label: "Rolled back", action: null, button: "", acknowledgement: "" },
} as const;

export const IMPORT_COUNT_LABELS: Readonly<Record<string, string>> = {
  objects: "Objects", links: "Links", assertions: "Candidate values", values: "Values", link_types: "Link types",
  text_artifacts: "Text artifacts", source_rows: "Source rows", evidence_artifacts: "Evidence items",
  accounted_fields: "Accounted fields", sources: "Data sources",
};

export function countLabel(key: string): string {
  const label = IMPORT_COUNT_LABELS[key];
  if (label) return label;
  const words = key.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

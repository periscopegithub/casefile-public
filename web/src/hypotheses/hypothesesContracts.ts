import { z } from "zod";

export const HYPOTHESIS_STATUSES = ["unreviewed", "under_review", "supported", "rejected"] as const;

export const STATUS_LABELS: Readonly<Record<(typeof HYPOTHESIS_STATUSES)[number], string>> = {
  unreviewed: "Unreviewed", under_review: "Under review", supported: "Supported", rejected: "Rejected",
};

const hypothesisSchema = z.object({
  id: z.string(), title: z.string(), statement: z.string(), supporting: z.array(z.string()),
  contradicting: z.array(z.string()), status: z.enum(HYPOTHESIS_STATUSES).default("unreviewed"),
});

export const hypothesesWorkspaceSchema = z.object({
  hypotheses: z.array(hypothesisSchema).default([]),
  evidence: z.array(z.object({ id: z.string(), title: z.string() })).default([]),
});

export type Hypothesis = z.infer<typeof hypothesisSchema>;
export type HypothesesWorkspace = z.infer<typeof hypothesesWorkspaceSchema>;
export type HypothesisFilter = { readonly q: string; readonly status: "all" | Hypothesis["status"] };

export function filterHypotheses(items: readonly Hypothesis[], filter: HypothesisFilter): Hypothesis[] {
  const q = filter.q.trim().toLowerCase();
  return items.filter(item => (filter.status === "all" || item.status === filter.status)
    && (!q || item.title.toLowerCase().includes(q) || item.statement.toLowerCase().includes(q)));
}

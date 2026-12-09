import { z } from "zod";
import type { Api } from "../proposals/useProposalData";
import { summaryRunSchema, summarySchema, summaryVersionSchema } from "./summaryContracts";
import type { Summary, SummaryCitation, SummaryRun, SummaryVersion } from "./summaryContracts";

const summariesSchema = z.array(summarySchema);
const versionsSchema = z.array(summaryVersionSchema);
const runsSchema = z.array(summaryRunSchema);

export function summaryPath(summaryId?: string): string {
  return summaryId ? `summaries/${encodeURIComponent(summaryId)}` : "summaries";
}

export function summarySourcePath(source: SummaryCitation): string {
  return `datasets/${encodeURIComponent(source.dataset_id)}/uploads/${encodeURIComponent(source.upload_id)}/source`;
}

export const summaryApprovalPath = (summaryId: string, runId: string) =>
  `summaries/${encodeURIComponent(summaryId)}/runs/${encodeURIComponent(runId)}/approval`;

export async function loadSummaries(api: Api, signal: AbortSignal): Promise<Summary[]> {
  return summariesSchema.parse(await api.get(summaryPath(), { signal }).json());
}

export async function loadSummary(api: Api, summaryId: string, signal: AbortSignal):
  Promise<{ readonly versions: SummaryVersion[]; readonly runs: SummaryRun[] }> {
  const path = summaryPath(summaryId);
  const [versions, runs] = await Promise.all([
    api.get(`${path}/versions`, { signal }).json(), api.get(`${path}/runs`, { signal }).json(),
  ]);
  const detail = { versions: versionsSchema.parse(versions), runs: runsSchema.parse(runs) };
  if ([...detail.versions, ...detail.runs].some(item => item.summary_id !== summaryId)) {
    throw new TypeError("Summary response does not match this definition.");
  }
  return detail;
}

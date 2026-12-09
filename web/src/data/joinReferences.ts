import { z } from "zod";
import type { Api } from "../proposals/useProposalData";
import { revisionSchema } from "./datasetContracts";
import type { DataRequests } from "./dataRequests";
import { referenceSummarySchema } from "./joinContracts";
import type { JoinReference, ReferenceManifest, ReferenceSummary } from "./joinContracts";

const referenceListSchema = z.array(referenceSummarySchema);

export async function readJoinReferences(api: Api, signal: AbortSignal,
  reference: JoinReference | null): Promise<ReferenceSummary[]> {
  const list = referenceListSchema.parse(await api.get("join-references", { signal }).json());
  if (reference?.dataset_id && reference.revision_id && !list.some(item =>
    item.manifest.dataset_id === reference.dataset_id && item.manifest.revision_id === reference.revision_id)) {
    const path = `join-references/${encodeURIComponent(reference.dataset_id)}/${encodeURIComponent(reference.revision_id)}`;
    const detail = referenceSummarySchema.parse(await api.get(path, { signal }).json());
    if (detail.manifest.dataset_id !== reference.dataset_id || detail.manifest.revision_id !== reference.revision_id) {
      throw new TypeError("Reference response does not match the pinned dataset revision.");
    }
    list.push(detail);
  }
  return list;
}

export async function downloadJoinReferenceSource(client: DataRequests,
  reference: ReferenceManifest): Promise<{ readonly blob: Blob; readonly filename: string } | null> {
  const base = `datasets/${encodeURIComponent(reference.dataset_id)}`;
  const revision = await client.get(`${base}/revisions/${encodeURIComponent(reference.revision_id)}`, revisionSchema);
  if (!revision) return null;
  const file = await client.download(`${base}/uploads/${encodeURIComponent(revision.upload_id)}/source`);
  return file ? { blob: file.blob, filename: `${reference.dataset_id}-revision-${revision.number}-source` } : null;
}

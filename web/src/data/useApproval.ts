import { approvalSchema } from "./approvalContracts";
import { useLoad } from "./useLoad";

export const APPROVAL_FAILED = "Unable to check who can approve this. Check your connection and try again.";

export type Eligibility = {
  readonly status: "idle" | "loading" | "ready" | "error";
  readonly can_approve: boolean;
  readonly reason: string | null;
  readonly error: string;
  readonly reload: () => void;
};

export const NO_ELIGIBILITY: Eligibility = { status: "idle", can_approve: false, reason: null, error: "", reload: () => {} };

export function useApproval(path: string | null): Eligibility {
  const { status, value, error, reload } = useLoad(path, approvalSchema, APPROVAL_FAILED);
  return { status, can_approve: value?.can_approve ?? false, reason: value?.reason ?? null, error, reload };
}

export const revisionApprovalPath = (datasetId: string, revisionId: string) =>
  `datasets/${encodeURIComponent(datasetId)}/revisions/${encodeURIComponent(revisionId)}/approval`;
export const policyApprovalPath = (datasetId: string, version: number) =>
  `datasets/${encodeURIComponent(datasetId)}/quality-policies/${version}/approval`;
export const importApprovalPath = (batchId: string) => `imports/${encodeURIComponent(batchId)}/approval`;

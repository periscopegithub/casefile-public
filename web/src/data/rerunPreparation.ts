import type { DatasetRevision } from "./datasetContracts";

export type RerunPreparation = { readonly revision: DatasetRevision | null; readonly uploadId: string };
export type RerunAction = { readonly type: "prepare"; readonly revision: DatasetRevision }
  | { readonly type: "upload"; readonly uploadId: string }
  | { readonly type: "cancel" };
export const emptyRerun: RerunPreparation = { revision: null, uploadId: "" };
export function rerunReducer(state: RerunPreparation, action: RerunAction): RerunPreparation {
  switch (action.type) {
    case "prepare": return { revision: action.revision, uploadId: action.revision.upload_id };
    case "upload": return { ...state, uploadId: action.uploadId };
    case "cancel": return emptyRerun;
    default: return action satisfies never;
  }
}

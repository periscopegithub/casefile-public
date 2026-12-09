import { useState } from "react";
import { toast } from "sonner";
import { filenameFrom, saveBlob } from "../dashboard/download";
import { Button } from "../ui/button";
import { GatedButton } from "./GatedButton";
import { ImportBatchReview } from "./ImportBatchReview";
import { IMPORT_DOWNLOADS, importBatchSchema, importBatchesSchema, importStateSchema, importStatus } from "./importContracts";
import type { Batch, ImportAction, ImportDownload } from "./importContracts";
import { importApprovalPath, NO_ELIGIBILITY, useApproval } from "./useApproval";
import type { CurrentVersion } from "./useCurrentVersion";
import { useDataRequest } from "./useDataRequest";
import { useLoad } from "./useLoad";

const STATE_FAILED = "Unable to load the import state. Check your connection and try again.";
const NOTICE = "The graph already holds data; imports need an empty graph.";
const GRANT = "Grant the 15 seed sources to the approving Team to review this import.";
const DONE: Readonly<Record<ImportAction, string>> = { approve: "Import approved", rollback: "Import rolled back" };
const LIMITATIONS = [
  "No originals: the export holds no original documents or media.",
  "Synthetic: this is demonstration data, not verified real-world evidence.",
  "Export only: citations point to exported rows; downloads can't recover missing originals.",
  "Data sources: each value keeps one of the 15 seed sources; Teams read values only through the sources an admin grants them.",
] as const;

type CardActions = {
  readonly busy: boolean;
  readonly acknowledged: string;
  readonly onAcknowledge: (batchId: string, checked: boolean) => void;
  readonly onAction: (batch: Batch, action: ImportAction, after: () => void) => void;
  readonly onDownload: (batch: Batch, kind: ImportDownload) => void;
};

export function ImportsTab({ current }: { readonly current: CurrentVersion }) {
  const state = useLoad("imports/state", importStateSchema, STATE_FAILED);
  const list = useLoad("imports", importBatchesSchema, STATE_FAILED);
  const { run, busy, error } = useDataRequest();
  const [unlisted, setUnlisted] = useState<Batch | null>(null);
  const [acknowledged, setAcknowledged] = useState("");

  const reloadAll = () => { state.reload(); list.reload(); current.reload(); };

  const preview = () => {
    void run(async client => {
      setAcknowledged("");
      const batch = await client.send("imports/preview", null, importBatchSchema);
      if (!batch) return;
      const batches = await client.get("imports", importBatchesSchema);
      if (!batches) return;
      setUnlisted(batches.some(item => item.id === batch.id) ? null : batch);
      reloadAll();
    });
  };

  const actions: CardActions = {
    busy,
    acknowledged,
    onAcknowledge: (batchId, checked) => setAcknowledged(checked ? batchId : ""),
    onAction: (batch, action, after) => {
      if (importStatus[batch.status].action !== action || batch.errors.length > 0) return;
      void run(async client => {
        setAcknowledged("");
        const updated = await client.send(`imports/${encodeURIComponent(batch.id)}/${action}`,
          { source_sha256: batch.source_sha256, expected_version: batch.expected_version, acknowledged: true },
          importBatchSchema);
        if (!updated) return;
        toast.success(DONE[action]);
        reloadAll();
        after();
      });
    },
    onDownload: (batch, kind) => {
      void run(async client => {
        const file = await client.download(`imports/${encodeURIComponent(batch.id)}/${kind}`);
        if (file) saveBlob(file.blob, filenameFrom(file.disposition, IMPORT_DOWNLOADS[kind]));
      });
    },
  };

  const failure = state.status === "error" ? state.error : list.status === "error" ? list.error : "";
  if (failure) {
    return (
      <div role="alert" className="flex items-center gap-3 text-sm text-destructive">
        <p>{failure}</p>
        <Button type="button" variant="outline" onClick={() => { state.reload(); list.reload(); }}>Retry</Button>
      </div>
    );
  }
  if (state.value === null || list.value === null) return <p role="status">Checking the graph…</p>;

  const imports = state.value;
  const batches = list.value;
  const shownUnlisted = unlisted !== null && !batches.some(item => item.id === unlisted.id) ? unlisted : null;
  const failed = error && <div role="alert" className="text-sm text-destructive"><p>{error}</p></div>;

  if (!imports.graph_empty) {
    return (
      <div className="flex flex-col gap-4">
        <p role="status" className="text-sm text-muted-foreground">{NOTICE}</p>
        {failed}
        {batches.length > 0 && (
          <>
            <h3 className="text-base font-semibold">Earlier imports</h3>
            {batches.map(batch => (
              <BatchCard key={batch.id} batch={batch} actionable={batch.status === "approved"} actions={actions} />
            ))}
          </>
        )}
      </div>
    );
  }

  return (
    <section aria-label="Seed import" className="flex flex-col gap-4">
      <div className="flex items-start justify-between gap-4">
        <div className="flex flex-col gap-1">
          <h2 className="text-lg font-semibold">Ontograph seed import</h2>
          <p className="text-sm text-muted-foreground">
            Preview the bundled seed export, then review its mappings and changes. A preview approves nothing.
          </p>
        </div>
        {imports.can_preview
          ? <Button type="button" disabled={busy} onClick={preview}>{busy ? "Previewing…" : "Preview the seed import"}</Button>
          : <GatedButton label="Preview the seed import" reason={imports.reason ?? ""} />}
      </div>
      <ul className="list-disc pl-5 text-sm text-muted-foreground">
        {LIMITATIONS.map(item => <li key={item}>{item}</li>)}
      </ul>
      {failed}
      {shownUnlisted && (
        <>
          <p role="status" className="text-sm">{GRANT}</p>
          <ImportBatchReview batch={shownUnlisted} eligibility={NO_ELIGIBILITY} busy={busy} acknowledged={false}
            onAcknowledge={() => {}} onAction={null} onDownload={null} />
        </>
      )}
      {batches.length === 0 && !shownUnlisted && (
        <p className="text-sm text-muted-foreground">No imports yet. Preview the bundled seed export to begin.</p>
      )}
      {batches.map(batch => (
        <BatchCard key={batch.id} batch={batch} actionable={importStatus[batch.status].action !== null} actions={actions} />
      ))}
    </section>
  );
}

function BatchCard({ batch, actionable, actions }: {
  readonly batch: Batch;
  readonly actionable: boolean;
  readonly actions: CardActions;
}) {
  const eligibility = useApproval(actionable ? importApprovalPath(batch.id) : null);
  return (
    <ImportBatchReview batch={batch} eligibility={eligibility} busy={actions.busy}
      acknowledged={actions.acknowledged === batch.id}
      onAcknowledge={checked => actions.onAcknowledge(batch.id, checked)}
      onAction={actionable ? action => actions.onAction(batch, action, eligibility.reload) : null}
      onDownload={kind => actions.onDownload(batch, kind)} />
  );
}

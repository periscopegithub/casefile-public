import { href } from "../router/routes";
import { Button } from "../ui/button";
import { whenText } from "./dataFormat";
import { GatedButton } from "./GatedButton";
import { countLabel, importStatus } from "./importContracts";
import type { Batch, ImportAction, ImportDownload } from "./importContracts";
import type { Eligibility } from "./useApproval";

const LINK_CLASS = "text-primary underline-offset-4 hover:underline";

export function ImportBatchReview({ batch, eligibility, busy, acknowledged, onAcknowledge, onAction, onDownload }: {
  readonly batch: Batch;
  readonly eligibility: Eligibility;
  readonly busy: boolean;
  readonly acknowledged: boolean;
  readonly onAcknowledge: (checked: boolean) => void;
  readonly onAction: ((action: ImportAction) => void) | null;
  readonly onDownload: ((kind: ImportDownload) => void) | null;
}) {
  const status = importStatus[batch.status];
  const reviewed = whenText(batch.reviewed_at);
  return (
    <article aria-label={`Import ${batch.id}`}
      className="flex flex-col gap-3 rounded-xl border border-border bg-card p-4 text-sm text-card-foreground">
      <h3 className="text-base font-semibold">
        {status.label} <span className="font-mono text-xs font-normal text-muted-foreground">{batch.id}</span>
      </h3>
      <p className="text-muted-foreground">
        Created {whenText(batch.created_at)} · Mapping {batch.mapping_version} · Expected workspace version{" "}
        {batch.expected_version}
      </p>
      {batch.created_by && <p className="text-muted-foreground">Proposed by {batch.created_by}</p>}
      <p className="break-all font-mono text-xs text-muted-foreground">Source SHA-256 {batch.source_sha256}</p>
      <dl aria-label="Import counts" className="grid grid-cols-5 gap-2">
        {Object.entries(batch.counts).map(([key, count]) => (
          <div key={key} className="flex flex-col rounded-lg border border-border px-3 py-2">
            <dt className="text-xs text-muted-foreground">{countLabel(key)}</dt>
            <dd className="font-semibold tabular-nums">{count}</dd>
          </div>
        ))}
      </dl>
      <details>
        <summary className="cursor-pointer font-medium">Table mappings ({batch.mappings.length})</summary>
        <table aria-label="Import table mappings" className="mt-2 w-full text-left text-sm">
          <thead className="text-muted-foreground">
            <tr><th scope="col" className="py-1 pr-4 font-medium">Source table</th>
              <th scope="col" className="py-1 pr-4 font-medium">Target type</th>
              <th scope="col" className="py-1 font-medium">Columns</th></tr>
          </thead>
          <tbody>
            {batch.mappings.map((mapping, index) => (
              <tr key={`${mapping.table}-${index}`} className="border-t border-border">
                <td className="py-1 pr-4 font-mono text-xs">{mapping.table}</td>
                <td className="py-1 pr-4">{mapping.object_type ?? "Link, value or schema record"}</td>
                <td className="py-1 font-mono text-xs">{mapping.columns.join(", ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
      <details>
        <summary className="cursor-pointer font-medium">Proposed changes ({batch.changes.length})</summary>
        {batch.changes.length > 0
          ? <ul className="mt-2 list-disc pl-5">{batch.changes.map((change, index) => <li key={index}>{change}</li>)}</ul>
          : <p className="mt-2 text-muted-foreground">For a first import the counts above are the changes.</p>}
      </details>
      {batch.warnings.length > 0 && (
        <div className="flex flex-col gap-1">
          <h4 className="font-medium">Warnings</h4>
          <ul className="list-disc pl-5">{batch.warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul>
        </div>
      )}
      {batch.errors.length > 0 && (
        <div role="alert" className="flex flex-col gap-1 text-destructive">
          <h4 className="font-medium">Import errors</h4>
          <ul className="list-disc pl-5">{batch.errors.map((message, index) => <li key={index}>{message}</li>)}</ul>
        </div>
      )}
      {batch.status === "blocked" && (
        <p>Approval is blocked. Review the errors and preview again after the source or mapping is corrected.</p>
      )}
      {batch.status === "approved" && (
        <p>
          Import approved. Open <a className={LINK_CLASS} href={href("entities")}>Entities</a> to inspect the imported
          records, or <a className={LINK_CLASS} href={href("graph")}>Graph</a> to explore their links.
        </p>
      )}
      {batch.status === "rolled_back" && <p>This import was rolled back. Preview again to prepare a new review.</p>}
      {batch.reviewed_by && (
        <p className="text-muted-foreground">Reviewed by {batch.reviewed_by}{reviewed ? ` · ${reviewed}` : ""}</p>
      )}
      {onDownload && (
        <div className="flex gap-2">
          <Button type="button" variant="outline" disabled={busy} onClick={() => onDownload("source")}>
            Download source SQL
          </Button>
          <Button type="button" variant="outline" disabled={busy} onClick={() => onDownload("canonical")}>
            Download canonical JSON
          </Button>
        </div>
      )}
      {onAction && status.action && (
        <Decision batch={batch} eligibility={eligibility} busy={busy} acknowledged={acknowledged}
          onAcknowledge={onAcknowledge} onAction={onAction} />
      )}
    </article>
  );
}

function Decision({ batch, eligibility, busy, acknowledged, onAcknowledge, onAction }: {
  readonly batch: Batch;
  readonly eligibility: Eligibility;
  readonly busy: boolean;
  readonly acknowledged: boolean;
  readonly onAcknowledge: (checked: boolean) => void;
  readonly onAction: (action: ImportAction) => void;
}) {
  const status = importStatus[batch.status];
  const action = status.action;
  if (action === null || eligibility.status === "idle") return null;
  if (eligibility.status === "loading") return <p role="status">Checking who can approve…</p>;
  if (eligibility.status === "error") {
    return (
      <div className="flex items-center gap-2">
        <p role="alert" className="text-destructive">{eligibility.error}</p>
        <Button type="button" variant="outline" onClick={eligibility.reload}>Retry</Button>
      </div>
    );
  }
  if (!eligibility.can_approve) return <div><GatedButton label={status.button} reason={eligibility.reason ?? ""} /></div>;
  return (
    <div className="flex flex-col gap-2 border-t border-border pt-3">
      <label className="flex items-start gap-2">
        <input type="checkbox" className="size-4 accent-primary" checked={acknowledged} disabled={busy}
          onChange={event => onAcknowledge(event.target.checked)} />
        <span>{status.acknowledgement}</span>
      </label>
      <div>
        <Button type="button" disabled={busy || !acknowledged || batch.errors.length > 0} onClick={() => onAction(action)}>
          {status.button}
        </Button>
      </div>
    </div>
  );
}

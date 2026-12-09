import { href } from "../router/routes";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import { REVISION_STATUS, whenText } from "./dataFormat";
import type { DatasetRevision, DatasetUpload } from "./datasetContracts";
import { GatedButton } from "./GatedButton";
import { JoinReferenceDetails } from "./JoinReferenceDetails";
import type { ReferenceManifest } from "./joinContracts";
import { revisionTargetId } from "./operationsSummary";
import { PipelineRevisionPreview } from "./PipelineRevisionPreview";
import { blocksApproval, requiredWarningIds } from "./qualityContracts";
import type { Eligibility } from "./useApproval";
import { ValueText } from "./ValueText";

export type RevisionAction = "approve" | "reject";

export const STALE_PREVIEW = "Stale preview: the workspace version has changed. Refresh and prepare a new preview before approval.";

const NO_PIPELINE = "None · no pipeline";
const CHECKBOX = "size-4 accent-primary";
const DETAILS = "rounded-md border border-border p-3";
const SUMMARY = "cursor-pointer font-medium";

type Props = {
  readonly revision: DatasetRevision; readonly source: DatasetUpload | null; readonly version: number | null;
  readonly busy: boolean; readonly acknowledged: boolean; readonly warningAcks: readonly string[];
  readonly eligibility: Eligibility;
  readonly onWarningAck: (id: string, checked: boolean) => void; readonly onAcknowledge: (value: boolean) => void;
  readonly onReview: (action: RevisionAction) => void; readonly onCancel: () => void; readonly onDownload: () => void;
  readonly onPrepareRerun: () => void; readonly onReferenceDownload: ((reference: ReferenceManifest) => void) | null;
};

function Bindings({ revision, version, active }: { readonly revision: DatasetRevision; readonly version: number | null;
  readonly active: boolean }) {
  const rows: readonly (readonly [string, string, boolean])[] = [
    ["Source SHA-256", revision.source_sha256, true],
    ["Mapping version", String(revision.mapping_version), false],
    ["Pipeline version", revision.pipeline ? `${revision.pipeline.pipeline_id} · v${revision.pipeline.version}` : "None · original rows", false],
    ["Transformation engine", revision.engine_version ?? NO_PIPELINE, false],
    ["Output SHA-256", revision.output_sha256 ?? NO_PIPELINE, true],
    ["Preview digest", revision.preview_digest || "Pending validation", true],
    ["Expected workspace version", `${revision.expected_version} · current ${version ?? "…"}`, false],
    ["Quality policy", revision.quality_policy_version ? `Version ${revision.quality_policy_version}` : "None", false],
    ["Quality report digest", revision.quality_report?.digest ?? (active ? "Pending evaluation" : "Not evaluated"), true],
  ];
  return (
    <dl aria-label="Review bindings" className="grid grid-cols-[220px_1fr] gap-x-4 gap-y-1.5 text-sm">
      {rows.map(([term, value, code]) => (
        <div key={term} className="contents">
          <dt className="text-muted-foreground">{term}</dt>
          <dd className="min-w-0 break-all">{code ? <code className="font-mono text-xs">{value}</code> : value}</dd>
        </div>
      ))}
    </dl>
  );
}

function QualityReportSection({ revision }: { readonly revision: DatasetRevision }) {
  const report = revision.quality_report;
  if (!report) return null;
  return (
    <section aria-label={`Revision ${revision.number} quality report`} className="flex flex-col gap-2 text-sm">
      <h4 className="font-semibold">Quality report · policy v{report.policy_version} · evaluator {report.evaluator_version}</h4>
      {report.results.length === 0 && <p className="text-muted-foreground">No checks in this policy.</p>}
      {report.results.map(result => (
        <details key={result.check_id} className={DETAILS}>
          <summary className={SUMMARY}>{result.name} · {result.severity} · {result.status.replaceAll("_", " ")}</summary>
          <div className="mt-2 flex flex-col gap-1">
            <p>{result.message}</p>
            <p>Expected: <code className="font-mono text-xs">{JSON.stringify(result.expected)}</code></p>
            <p>Observed: <code className="font-mono text-xs">{JSON.stringify(result.observed)}</code></p>
            {!!result.affected_rows.length && (
              <ul className="flex flex-col gap-1">
                {result.affected_rows.map(row => (
                  <li key={`${row.row_number}-${row.locator}`}>
                    Row {row.row_number} · {row.locator} · source ID {row.source_id ?? "Not recorded"}
                    {row.present !== null && <> · {row.present ? `Value ${JSON.stringify(row.value)}` : "Value not recorded"}</>}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </details>
      ))}
    </section>
  );
}

function Changes({ revision }: { readonly revision: DatasetRevision }) {
  return (
    <details className={`${DETAILS} text-sm`}>
      <summary className={SUMMARY}>Record differences ({revision.changes.length})</summary>
      <p className="mt-2 text-muted-foreground">Same-dataset changes are revised statements, not independent corroboration.
        Rows missing from this file stay in the graph.</p>
      {!revision.changes.length && <p className="mt-2 text-muted-foreground">No record differences to show.</p>}
      {revision.changes.map(change => (
        <section key={change.source_id} className="mt-3 flex flex-col gap-2 border-t border-border pt-3">
          <h4 className="font-medium">{change.source_id} · {change.status}</h4>
          {change.record_id && <a className="w-fit text-primary underline-offset-4 hover:underline"
            href={href("graph", { seed: [change.record_id] })}>Open record</a>}
          {change.status === "missing" && <p className="text-muted-foreground">Absent from this file. The existing record and
            earlier values are not deleted.</p>}
          {change.fields.map(field => (
            <div key={field.field} className="flex flex-col gap-1">
              <strong className="font-mono text-xs">{field.field}</strong>
              <div className="grid grid-cols-2 gap-3">
                <div className="flex flex-col gap-1">
                  <p className="text-muted-foreground">Earlier statement</p>
                  <ValueText value={field.before_present ? field.before : undefined} />
                </div>
                <div className="flex flex-col gap-1">
                  <p className="text-muted-foreground">This statement</p>
                  <ValueText value={field.after_present ? field.after : undefined} />
                </div>
              </div>
            </div>
          ))}
        </section>
      ))}
    </details>
  );
}

function Decision({ revision, version, busy, acknowledged, warningAcks, eligibility, onWarningAck, onAcknowledge, onReview }:
  Pick<Props, "revision" | "version" | "busy" | "acknowledged" | "warningAcks" | "eligibility" | "onWarningAck"
    | "onAcknowledge" | "onReview">) {
  const warnings = requiredWarningIds(revision.quality_report);
  const blocking = blocksApproval(revision.quality_report);
  const fresh = version !== null && revision.expected_version === version;
  const approvable = !busy && acknowledged && fresh && revision.status === "ready" && revision.errors.length === 0
    && !blocking && warnings.every(id => warningAcks.includes(id));
  return (
    <div className="flex flex-col gap-3 rounded-md border border-border bg-muted/30 p-4 text-sm">
      <p>Approval adds source values, not verified findings. It binds to this source hash, mapping, pipeline version, engine,
        output hash, preview digest and workspace version{revision.reference_manifest
        ? ", including the exact approved reference revision and its snapshot hash" : ""}.</p>
      {eligibility.status === "loading" && <p role="status" className="text-muted-foreground">Checking who can approve…</p>}
      {eligibility.status === "error" && (
        <div role="alert" className="flex items-center gap-3 text-destructive">
          <p>{eligibility.error}</p>
          <Button type="button" variant="outline" size="sm" onClick={eligibility.reload}>Retry</Button>
        </div>
      )}
      {eligibility.status === "ready" && !eligibility.can_approve && (
        <div><GatedButton label="Approve revision" reason={eligibility.reason ?? ""} /></div>
      )}
      {eligibility.status === "ready" && eligibility.can_approve && <>
        {warnings.map(id => {
          const result = revision.quality_report?.results.find(item => item.check_id === id);
          return (
            <label key={id} className="flex items-center gap-2">
              <input type="checkbox" className={CHECKBOX} checked={warningAcks.includes(id)} disabled={busy}
                onChange={event => onWarningAck(id, event.target.checked)} />
              {`Acknowledge warning (${result?.status.replaceAll("_", " ") ?? "unknown"}): ${result?.name ?? id}`}
            </label>
          );
        })}
        {blocking && <p role="alert" className="text-destructive">Blocking quality checks must pass before approval.</p>}
        <label className="flex items-center gap-2">
          <input type="checkbox" className={CHECKBOX} checked={acknowledged} disabled={busy}
            onChange={event => onAcknowledge(event.target.checked)} />
          I have inspected this revision and its exact review bindings.
        </label>
        <div className="flex gap-2">
          <Button type="button" disabled={!approvable} onClick={() => { if (approvable) onReview("approve"); }}>Approve revision</Button>
          <Button type="button" variant="outline" disabled={busy || !acknowledged || revision.preview_digest === ""}
            onClick={() => onReview("reject")}>Reject revision</Button>
        </div>
      </>}
    </div>
  );
}

export function DatasetRevisionReview(props: Props) {
  const { revision, source, version, busy, onCancel, onDownload, onPrepareRerun, onReferenceDownload } = props;
  const active = revision.status === "queued" || revision.status === "running";
  const reviewable = revision.status === "ready" || revision.status === "blocked";
  const stale = version !== null && revision.expected_version !== version;
  return (
    <article id={revisionTargetId(revision.id)} tabIndex={-1} aria-label={`Revision ${revision.number}`}
      className="flex flex-col gap-4 rounded-lg border border-border bg-card p-4 outline-none focus-visible:ring-2 focus-visible:ring-ring">
      <div className="flex items-center gap-3">
        <h3 className="text-base font-semibold">{`Revision ${revision.number} · ${REVISION_STATUS[revision.status]}`}</h3>
        <Badge variant="outline">{revision.status}</Badge>
      </div>
      <p className="text-sm text-muted-foreground">Prepared by {revision.created_by} · {whenText(revision.created_at)}</p>
      <Bindings revision={revision} version={version} active={active} />
      {revision.reference_manifest && <JoinReferenceDetails reference={revision.reference_manifest} />}
      <dl aria-label="Revision counts" className="grid grid-cols-[220px_1fr] gap-x-4 gap-y-1 text-sm">
        {Object.entries(revision.counts).map(([name, count]) => (
          <div key={name} className="contents">
            <dt className="text-muted-foreground">{name}</dt>
            <dd>{count}</dd>
          </div>
        ))}
      </dl>
      <PipelineRevisionPreview revision={revision} source={source} busy={busy} onDownload={onDownload}
        onReferenceDownload={onReferenceDownload} />
      <QualityReportSection revision={revision} />
      {active && <p role="status" className="text-sm text-muted-foreground">The worker is preparing this preview. You can leave
        and return; nothing is approved yet.</p>}
      {revision.errors.length > 0 && (
        <div role="alert" className="flex flex-col gap-2 rounded-md border border-destructive/40 p-3 text-sm text-destructive">
          <h4 className="font-semibold">Validation errors</h4>
          <ul className="flex flex-col gap-1">
            {revision.errors.map((issue, index) => (
              <li key={`${index}-${issue.message}`}>{issue.row !== null && `Row ${issue.row} · `}{issue.field && `${issue.field}: `}{issue.message}</li>
            ))}
          </ul>
          <p>No rows will be imported. Correct the source or save a corrected mapping, then request a new preview.</p>
        </div>
      )}
      {reviewable && stale && <p role="alert" className="text-sm text-destructive">{STALE_PREVIEW}</p>}
      {revision.status === "failed" && <p role="alert" className="text-sm text-destructive">Preview failed. Review any errors,
        refresh, then prepare another preview.</p>}
      {revision.status === "cancelled" && <p className="text-sm text-muted-foreground">This preview was cancelled. It added no
        evidence; you can prepare another preview.</p>}
      {revision.status === "rejected" && <p className="text-sm text-muted-foreground">This revision was rejected. Correct it
        through a new preview; its original source is kept.</p>}
      <Changes revision={revision} />
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" disabled={busy} onClick={onDownload}>Download original source</Button>
        <Button type="button" variant="outline" disabled={busy} onClick={onPrepareRerun}>Prepare rerun from this revision</Button>
        {active && <Button type="button" variant="outline" disabled={busy} onClick={onCancel}>Cancel preview</Button>}
      </div>
      {revision.status === "approved" && <p className="text-sm">Source values are now in the graph. Earlier values and
        citations are kept; displayed values are not replaced automatically.</p>}
      {revision.reviewed_by && <p className="text-sm text-muted-foreground">Decision by {revision.reviewed_by}
        {revision.reviewed_at ? ` · ${whenText(revision.reviewed_at)}` : ""}
        {revision.applied_version !== null ? ` · applied workspace version ${revision.applied_version}` : ""}</p>}
      {reviewable && <Decision {...props} />}
    </article>
  );
}
